"""Performance figures, calculated from attendance, overtime, leave and task records.

Definitions (one place, used by every screen, report and export):

* Scheduled day: a configured working day on which the person was employed and that is not a
  company holiday. Without configured working days, scheduled and absent days are unknown (None).
* Attended day: a record with status PRESENT or HALF_DAY. Absent: a past scheduled day without
  attendance or approved leave. Days before the company's first attendance record are never
  absences: the system was not in use yet.
* Approved leave, holidays and weekly offs are never counted against anyone. A late arrival is
  not counted with approved leave for the first half of the day, nor an early departure with
  leave for the second half.
* Hours come from the attendance record (check-in to check-out without breaks, meetings and
  non-working time). A day without its check-out has no hours. Signing out of the website is not
  a check-out and is never used. Overtime overlapping the attendance of the day counts once.
* Task rates are weighted by complexity (low 1, medium or not set 2, high 3).
* A task from a colleague (Task.needs_validation) changes no rate, score or badge until HR or the
  manager reviewed it. Approved: it counts like any other task. Needs improvement: it counts only
  against quality. Open or late ones never count against the assignee either.
* A figure without data is None ("not available"), never zero.
"""

import calendar
import datetime
import statistics
from collections import defaultdict
from decimal import Decimal

from django.db.models import Min, Q
from django.utils import timezone

from apps.attendance import services as attendance
from apps.attendance.models import AttendanceRecord, OvertimeSession
from apps.core import intervals
from apps.leaves.models import LeaveRequest
from apps.organization.models import Holiday
from apps.tasks import timing
from apps.tasks.models import Task

ATTENDED = (AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.HALF_DAY)
PENDING = "PENDING"  # today, or a coming scheduled day
WEIGHTS = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "": 2}
MILESTONES = (7, 15, 30, 60, 100)
# How much each rate counts in the overall score. Hours and task counts are deliberately absent.
SCORE_WEIGHTS = {
    "completion_rate": 25,
    "on_time_rate": 25,
    "quality_rate": 25,
    "attendance_rate": 15,
    "punctuality_rate": 10,
}
TASK_RATES = ("completion_rate", "on_time_rate", "quality_rate")
SPEED_WINDOW = datetime.timedelta(days=180)
SPEED_MIN_SAMPLES = 5


def month_bounds(year, month):
    return datetime.date(year, month, 1), datetime.date(year, month, calendar.monthrange(year, month)[1])


def previous_month(year, month):
    return (year - 1, 12) if month == 1 else (year, month - 1)


def tracking_start():
    """The company's first attendance record: before it, a missing record means nothing."""
    return AttendanceRecord.objects.aggregate(first=Min("date"))["first"]


def _dates(start, end):
    for offset in range((end - start).days + 1):
        yield start + datetime.timedelta(days=offset)


def instants(start, end, cs):
    """[start of the first day, start of the day after the last) in company time."""
    midnight = datetime.time.min
    return (
        datetime.datetime.combine(start, midnight, tzinfo=cs.tz),
        datetime.datetime.combine(end + datetime.timedelta(days=1), midnight, tzinfo=cs.tz),
    )


def _rate(part, whole):
    return round(100 * part / whole, 1) if whole else None


def _leave_days(employee_ids, start, end):
    """{(employee_id, date): "FULL" | "FIRST" | "SECOND"} for approved leave."""
    out = {}
    for leave in LeaveRequest.objects.filter(
        employee_id__in=employee_ids, status=LeaveRequest.Status.APPROVED, start_date__lte=end, end_date__gte=start
    ):
        kind = (leave.half_day_period or "FIRST") if leave.is_half_day else "FULL"
        for day in _dates(max(leave.start_date, start), min(leave.end_date, end)):
            key = (leave.employee_id, day)
            # Two approved half days make a full day.
            out[key] = "FULL" if key in out and out[key] != kind else kind
    return out


def day_table(employees, start, end, cs):
    """{employee_id: [day, ...]}: every employed day in the range, in order. `status` is the
    shared attendance classification; `scheduled` tells whether work was expected."""
    ids = [e.pk for e in employees]
    records = {
        (r.employee_id, r.date): r
        for r in AttendanceRecord.objects.filter(employee_id__in=ids, date__range=(start, end))
    }
    leave = _leave_days(ids, start, end)
    holidays = {}
    for h in Holiday.objects.filter(date__range=(start, end), is_optional=False).order_by("id"):
        holidays.setdefault(h.date, h.name)
    overtime = defaultdict(list)
    for s in OvertimeSession.objects.filter(
        employee_id__in=ids, date__range=(start, end), ended_at__isnull=False
    ).order_by("started_at"):
        overtime[(s.employee_id, s.date)].append(s)
    today, first = cs.today(), tracking_start()
    table = {}
    for emp in employees:
        rows = table[emp.pk] = []
        for day in _dates(start, end):
            if not attendance.employed_on(emp, day):
                continue
            key = (emp.pk, day)
            record, on_leave = records.get(key), leave.get(key)
            status = attendance.classify(day, record, on_leave is not None, day in holidays, cs, today)
            if status == attendance.ABSENT and record is None and (first is None or day < first):
                status = attendance.NOT_MARKED
            if status == attendance.ABSENT and on_leave is not None:
                status = attendance.ON_LEAVE  # a short visit during approved leave is not an absence
            scheduled = bool(cs.working_days) and cs.is_working_day(day) and day not in holidays
            if status == attendance.NOT_MARKED and scheduled and day >= today:
                status = PENDING
            rows.append(_day(day, status, scheduled, record, on_leave, holidays.get(day), overtime[key], cs, today))
    return table


def _day(day, status, scheduled, record, on_leave, holiday, sessions, cs, today):
    check_in = record.check_in if record else None
    check_out = record.check_out if record else None
    # A late mark on a day off is not an offence, nor is one covered by approved leave.
    expected = scheduled or not cs.working_days
    late = bool(record and record.is_late and expected and on_leave not in ("FULL", "FIRST"))
    early = None
    if check_out is not None and cs.work_end_time is not None and expected:
        end = datetime.datetime.combine(day, cs.work_end_time, tzinfo=cs.tz)
        minutes = int((end - check_out).total_seconds() // 60)
        early = minutes if minutes > 0 and on_leave not in ("FULL", "SECOND") else 0
    present = [(check_in, check_out)] if check_in and check_out else []
    spans = intervals.subtract([(s.started_at, s.ended_at) for s in sessions], present)
    return {
        "date": day,
        "status": status,
        "scheduled": scheduled,
        "attended": status in ATTENDED,
        "check_in": check_in,
        "check_out": check_out,
        "checkout_reason": record.checkout_reason if record else "",
        "mode": record.mode if record and check_in else None,
        "missing_check_out": bool(check_in and not check_out and day < today),
        "worked_minutes": record.worked_minutes if record else None,
        "late": late,
        "early_minutes": early,
        "leave": on_leave,
        "holiday": holiday,
        "overtime_sessions": len(sessions),
        "overtime_seconds": intervals.seconds(spans),
    }


def attendance_metrics(days, cs):
    known = bool(cs.working_days)
    scheduled = [d for d in days if d["scheduled"]]
    attended = [d for d in days if d["attended"]]
    on_time_base = [d for d in attended if d["check_in"] and (d["scheduled"] or not known)]
    leave_days = sum((Decimal("1") if d["leave"] == "FULL" else Decimal("0.5"))
                     for d in days if d["leave"] and (d["scheduled"] or not known)
                     and not (d["leave"] == "FULL" and d["attended"]))
    absent = [d for d in scheduled if d["status"] == attendance.ABSENT]
    came = [d for d in scheduled if d["attended"]]
    late = sum(d["late"] for d in days)
    rules_late = cs.work_start_time is not None and cs.late_grace_minutes is not None
    return {
        "scheduled_days": len(scheduled) if known else None,
        "present_days": len(attended),
        "half_days": sum(d["status"] == AttendanceRecord.Status.HALF_DAY for d in attended),
        "extra_days": len(attended) - len(came) if known else None,
        "absent_days": len(absent) if known else None,
        "leave_days": float(leave_days),
        "holidays": sum(d["holiday"] is not None for d in days),
        "late_arrivals": late if rules_late else None,
        "early_departures": (
            sum(bool(d["early_minutes"]) for d in days) if cs.work_end_time is not None else None
        ),
        "missing_check_outs": sum(d["missing_check_out"] for d in days),
        "worked_minutes": sum(d["worked_minutes"] or 0 for d in days),
        "overtime_sessions": sum(d["overtime_sessions"] for d in days),
        "overtime_minutes": sum(d["overtime_seconds"] for d in days) // 60,
        "attendance_rate": _rate(len(came), len(came) + len(absent)) if known else None,
        "punctuality_rate": _rate(len(on_time_base) - late, len(on_time_base)) if rules_late else None,
    }


def tasks_in_period(employee_ids, start, end, cs, category=None):
    """Tasks that existed for the employees during the period and were not already closed."""
    since, until = instants(start, end, cs)
    qs = Task.objects.filter(assigned_to_id__in=employee_ids).filter(
        # A reassigned task belongs to its new assignee from that moment on, never earlier.
        Q(reassigned_at__isnull=True, created_at__lt=until) | Q(reassigned_at__lt=until)
    ).filter(
        Q(completed_at__isnull=True) | Q(completed_at__gte=since)
    ).filter(Q(cancelled_at__isnull=True) | Q(cancelled_at__gte=since))
    if category is not None:
        qs = qs.filter(category_id=category)
    return qs.select_related("category", "assigned_by")


def task_state(task, since, until, now):
    """How a task stood at the end of the period (or now, when the period is still running)."""
    at = min(until, now)
    completed = task.completed_at is not None and task.completed_at < until
    cancelled = task.cancelled_at is not None and task.cancelled_at < until
    pending = not completed and not cancelled
    return {
        "assigned": since <= task.assigned_at < until,
        "completed": completed and task.completed_at >= since,
        "cancelled": cancelled,
        "pending": pending,
        "overdue": pending and task.due_date is not None and task.due_date < at,
        "late": completed and task.due_date is not None and task.completed_at > task.due_date,
    }


def task_metrics(tasks, measured, since, until, now):
    rows = [(t, task_state(t, since, until, now)) for t in tasks]
    done = [t for t, s in rows if s["completed"]]
    weight = lambda items: sum(WEIGHTS[t.complexity] for t in items)  # noqa: E731
    overdue = [t for t, s in rows if s["overdue"]]
    credited = [t for t in done if t.earns_credit]
    missed = [t for t in overdue if not t.needs_validation]
    dated = [t for t in done if t.due_date is not None]
    in_time = [t for t in dated if t.completed_at <= t.due_date]
    rated = [t for t in dated if t.earns_credit]
    reviewed = [t for t in done if t.review_status]
    approved = [t for t in reviewed if t.review_status == Task.Review.APPROVED]
    timed = [measured[t.pk]["seconds"] for t in done if measured[t.pk]["status"] == timing.RECORDED]
    by_category = defaultdict(int)
    for t in credited:
        by_category[t.category.name if t.category_id else None] += 1
    named = {k: v for k, v in by_category.items() if k is not None}
    best = max(named, key=lambda k: (named[k], k)) if named else None
    return {
        "tasks_assigned": sum(s["assigned"] and not s["cancelled"] for _, s in rows),
        "tasks_completed": len(done),
        "tasks_pending": sum(s["pending"] for _, s in rows),
        "tasks_overdue": len(overdue),
        "tasks_cancelled": sum(s["cancelled"] for _, s in rows),
        "tasks_completed_late": len(dated) - len(in_time),
        "tasks_counted": len(credited),
        "tasks_awaiting_validation": sum(t.awaits_validation for t in done),
        "tasks_reviewed": len(reviewed),
        "tasks_approved": len(approved),
        "tasks_needing_improvement": len(reviewed) - len(approved),
        "tasks_timed": len(timed),
        "avg_task_seconds": round(sum(timed) / len(timed)) if timed else None,
        "avg_turnaround_seconds": (
            round(sum((t.completed_at - t.assigned_at).total_seconds() for t in done) / len(done)) if done else None
        ),
        "completion_rate": _rate(weight(credited), weight(credited) + weight(missed)),
        "on_time_rate": _rate(
            weight(t for t in in_time if t.earns_credit), weight(rated) + weight(missed)
        ),
        "quality_rate": _rate(weight(approved), weight(reviewed)),
        "complex_tasks_completed": sum(t.complexity == Task.Complexity.HIGH for t in credited),
        "specialist_category": best,
        "specialist_tasks": named.get(best) if best else None,
    }


def score(figures):
    """0-100: the weighted average of the rates that have data. None without attendance-only or
    task-only evidence: both a task rate and the attendance rate are needed."""
    if figures["attendance_rate"] is None or all(figures[k] is None for k in TASK_RATES):
        return None
    parts = [(figures[k], w) for k, w in SCORE_WEIGHTS.items() if figures[k] is not None]
    return round(sum(v * w for v, w in parts) / sum(w for _, w in parts), 1)


def collect(employees, start, end, cs, category=None):
    """Everything about a period, in a fixed number of queries.
    {employee_id: {"figures", "days", "tasks", "measured"}}"""
    employees = list(employees)
    ids = [e.pk for e in employees]
    now = timezone.now()
    since, until = instants(start, end, cs)
    days = day_table(employees, start, end, cs)
    tasks = defaultdict(list)
    for t in tasks_in_period(ids, start, end, cs, category).order_by("created_at", "id"):
        tasks[t.assigned_to_id].append(t)
    measured = timing.measure([t for items in tasks.values() for t in items], now)
    given_away = timing.earlier_assignee_spans(ids, since, until, now, category)
    out = {}
    for emp in employees:
        mine = tasks[emp.pk]
        # Work on several tasks at the same moment is counted once.
        spans = [s for t in mine for s in measured[t.pk]["intervals"]]
        spans += given_away.get(emp.pk, [])  # their work on tasks that somebody else has now
        figures = {
            **attendance_metrics(days[emp.pk], cs),
            **task_metrics(mine, measured, since, until, now),
            "task_minutes": intervals.seconds(intervals.intersect(spans, [(since, until)])) // 60,
        }
        figures["score"] = score(figures)
        out[emp.pk] = {"figures": figures, "days": days[emp.pk], "tasks": mine, "measured": measured}
    return out


def speed_figures(collected, end, cs):
    """How much faster (in %) each employee finishes tasks than is typical for the same category
    and complexity, over the last 180 days. Needs enough timed tasks from at least two people."""
    until = instants(end, end, cs)[1]
    sample = [t for t in Task.objects.filter(completed_at__gte=until - SPEED_WINDOW, completed_at__lt=until,
                                             category__isnull=False, time_tracked=True) if t.earns_credit]
    measured = timing.measure(sample)
    groups = defaultdict(list)
    for t in sample:
        if measured[t.pk]["status"] == timing.RECORDED and measured[t.pk]["seconds"]:
            groups[(t.category_id, t.complexity)].append((t.assigned_to_id, measured[t.pk]["seconds"]))
    typical = {
        key: statistics.median(s for _, s in rows)
        for key, rows in groups.items()
        if len(rows) >= SPEED_MIN_SAMPLES and len({who for who, _ in rows}) > 1
    }
    out = {}
    for pk, item in collected.items():
        ratios = []
        for t in item["tasks"]:
            m = item["measured"][t.pk]
            if (t.completed_at and t.completed_at < until and t.earns_credit
                    and m["status"] == timing.RECORDED and m["seconds"] and (t.category_id, t.complexity) in typical):
                ratios.append(m["seconds"] / typical[(t.category_id, t.complexity)])
        out[pk] = {
            "speed_tasks": len(ratios),
            "speed_gain": round(100 * (1 - sum(ratios) / len(ratios)), 1) if ratios else None,
        }
    return out


# --- attendance streak -----------------------------------------------------------------


def streak_from(days):
    """Current and longest streak from an ordered list of days.

    An attended scheduled day adds one; an absence resets it; leave, holidays, weekly offs,
    unknown days and a still-open today change nothing. There is one record per employee and
    day in the database, so a day can never count twice."""
    current = longest = 0
    started = None
    reached = {}
    for d in days:
        if d["scheduled"] and d["attended"]:
            current += 1
            started = started or d["date"]
            longest = max(longest, current)
            if current in MILESTONES and current not in reached:
                reached[current] = d["date"]
        elif d["scheduled"] and d["status"] == attendance.ABSENT:
            current, started = 0, None
    return {
        "current": current,
        "longest": longest,
        "current_since": started,
        "milestones": [{"days": m, "achieved_on": reached.get(m)} for m in MILESTONES],
        "next_milestone": next((m for m in MILESTONES if m > current), None),
    }


def streaks(employees, cs, until=None):
    """{employee_id: streak} over the whole recorded history up to `until` (default today)."""
    employees = list(employees)
    today = cs.today()
    until = min(until or today, today)
    first = tracking_start()
    if first is None or first > until or not employees:
        return {e.pk: streak_from([]) for e in employees}
    table = day_table(employees, first, until, cs)
    return {e.pk: streak_from(table[e.pk]) for e in employees}
