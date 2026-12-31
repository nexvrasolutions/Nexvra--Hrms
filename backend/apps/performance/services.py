"""Who may see whose performance, monthly reports, and the figures behind the dashboard."""

import datetime
import logging
from collections import defaultdict

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit import services as audit
from apps.core import intervals
from apps.core.exceptions import Conflict
from apps.employees.models import Employee
from apps.organization.models import CompanySettings

from . import badges, metrics
from .models import BadgeAward, BadgeCategory, MonthlyReport

logger = logging.getLogger(__name__)
BACKFILL_MONTHS = 12
GENERATION_LOCK = 7_301_944  # pg advisory lock: one generator at a time
SUMMED = (
    "present_days", "half_days", "leave_days", "missing_check_outs", "worked_minutes", "overtime_sessions",
    "overtime_minutes", "tasks_assigned", "tasks_completed", "tasks_pending", "tasks_overdue", "tasks_reviewed",
    "tasks_approved", "tasks_needing_improvement", "tasks_completed_late", "tasks_timed", "task_minutes",
    "tasks_counted", "tasks_awaiting_validation",
)
SUMMED_IF_KNOWN = ("scheduled_days", "absent_days", "late_arrivals", "early_departures")
AVERAGED = ("score", "completion_rate", "on_time_rate", "quality_rate", "attendance_rate", "punctuality_rate")
COMPARED = (
    "score", "present_days", "absent_days", "late_arrivals", "early_departures", "worked_minutes",
    "overtime_minutes", "tasks_completed", "tasks_overdue", "completion_rate", "on_time_rate", "quality_rate",
    "attendance_rate", "punctuality_rate", "avg_task_seconds",
)


def visible_employees(user):
    """Everyone (performance.view_all); direct reports and the people of departments the user
    heads (performance.view_team); always oneself."""
    qs = Employee.objects.select_related("user", "department", "designation")
    if user.has_permission("performance.view_all"):
        return qs
    allowed = Q(user=user)
    if user.has_permission("performance.view_team"):
        allowed |= Q(manager__user=user) | Q(department__head__user=user)
    return qs.filter(allowed)


def employed_in(qs, start, end):
    return qs.filter(joining_date__lte=end).filter(Q(exit_date__isnull=True) | Q(exit_date__gte=start))


def ref(emp):
    return {
        "id": emp.pk,
        "employee_code": emp.employee_code,
        "full_name": emp.user.full_name,
        "department": {"id": emp.department_id, "name": emp.department.name} if emp.department_id else None,
        "designation": {"id": emp.designation_id, "name": emp.designation.name} if emp.designation_id else None,
    }


def combine(items):
    """Totals of several people: counts are added, rates averaged over those who have one."""
    out = {k: sum(f[k] for f in items) for k in SUMMED}
    for k in SUMMED_IF_KNOWN:
        known = [f[k] for f in items if f[k] is not None]
        out[k] = sum(known) if known else None
    for k in AVERAGED:
        known = [f[k] for f in items if f[k] is not None]
        out[k] = round(sum(known) / len(known), 1) if known else None
    for k, weight in (("avg_task_seconds", "tasks_timed"), ("avg_turnaround_seconds", "tasks_completed")):
        known = [(f[k], f[weight]) for f in items if f[k] is not None]
        out[k] = round(sum(v * w for v, w in known) / sum(w for _, w in known)) if known else None
    return out


# --- monthly reports -------------------------------------------------------------------


def is_finished(year, month, cs):
    return metrics.month_bounds(year, month)[1] < cs.today()


def _scores(employees, year, month, cs):
    """{employee_id: score} for a month: the stored report when there is one."""
    stored = dict(
        MonthlyReport.objects.filter(employee__in=employees, year=year, month=month).values_list(
            "employee_id", "score"
        )
    )
    missing = [e for e in employees if e.pk not in stored]
    live = metrics.collect(missing, *metrics.month_bounds(year, month), cs) if missing else {}
    return {e.pk: (float(stored[e.pk]) if stored.get(e.pk) is not None else None) if e.pk in stored
            else live[e.pk]["figures"]["score"] for e in employees}


def build_month(employees, year, month, cs=None):
    """The complete monthly report of each employee, calculated from the current records."""
    cs = cs or CompanySettings.get_solo()
    employees = list(employees)
    start, end = metrics.month_bounds(year, month)
    until = min(end, cs.today())
    collected = metrics.collect(employees, start, end, cs)
    streaks = metrics.streaks(employees, cs, until)
    speed = metrics.speed_figures(collected, until, cs)
    categories = list(BadgeCategory.objects.filter(is_active=True))
    first = metrics.tracking_start()

    prev_year, prev_month = metrics.previous_month(year, month)
    prev_start, prev_end = metrics.month_bounds(prev_year, prev_month)
    before = metrics.collect(employees, prev_start, prev_end, cs)
    history = [{pk: item["figures"]["score"] for pk, item in collected.items()}]
    history.append(_scores(employees, prev_year, prev_month, cs))
    y, m = prev_year, prev_month
    while len(history) < badges.months_needed(categories):
        y, m = metrics.previous_month(y, m)
        history.append(_scores(employees, y, m, cs))

    out = {}
    for emp in employees:
        figures = {**collected[emp.pk]["figures"], **speed[emp.pk]}
        prior = history[1][emp.pk]
        figures["improvement"] = (
            round(figures["score"] - prior, 1) if figures["score"] is not None and prior is not None else None
        )
        run = 0
        for scores in history:
            if scores[emp.pk] is None or scores[emp.pk] < badges.CONSISTENT_SCORE:
                break
            run += 1
        figures["consistent_months"] = run
        earned = []
        for category in categories:
            ok, evidence = badges.evaluate(category.criteria, figures)
            if ok:
                earned.append({"category": category.pk, "code": category.code, "name": category.name,
                               "description": category.description, "evidence": evidence})
        streak = streaks[emp.pk]
        # No comparison with a month before the person joined or before the system was in use.
        comparable = first is not None and first <= prev_end and emp.joining_date <= prev_end
        old = before[emp.pk]["figures"]
        out[emp.pk] = {
            "employee": ref(emp),
            "year": year,
            "month": month,
            "figures": figures,
            "streak": {
                "current": streak["current"],
                "longest": streak["longest"],
                "milestones": [i["days"] for i in streak["milestones"]
                               if i["achieved_on"] and start <= i["achieved_on"] <= end],
            },
            "badges": earned,
            "previous": (
                {
                    "year": prev_year,
                    "month": prev_month,
                    "figures": {k: old[k] for k in COMPARED},
                    "changes": {
                        k: round(figures[k] - old[k], 1) if figures[k] is not None and old[k] is not None else None
                        for k in COMPARED
                    },
                }
                if comparable
                else None
            ),
            "rules": {
                "working_days": bool(cs.working_days),
                "late": cs.work_start_time is not None and cs.late_grace_minutes is not None,
                "early": cs.work_end_time is not None,
            },
        }
    return out


@transaction.atomic
def generate(year, month, employees, *, by=None, cs=None):
    """Store (or replace) the reports of a finished month and bring its badges in line."""
    cs = cs or CompanySettings.get_solo()
    if not is_finished(year, month, cs):
        raise Conflict("This month is not finished yet.")
    employees = list(employees)
    now = timezone.now()
    built = build_month(employees, year, month, cs)
    awards = defaultdict(dict)
    for award in BadgeAward.objects.select_for_update().filter(employee__in=employees, year=year, month=month):
        awards[award.employee_id][award.category_id] = award
    for emp in employees:
        data = built[emp.pk]
        MonthlyReport.objects.update_or_create(
            employee=emp, year=year, month=month,
            defaults={"data": data, "score": data["figures"]["score"], "department_id": emp.department_id,
                      "designation_id": emp.designation_id, "generated_at": now, "generated_by": by},
        )
        earned = {b["category"]: b["evidence"] for b in data["badges"]}
        for category_id, evidence in earned.items():
            award = awards[emp.pk].get(category_id)
            if award is None:
                BadgeAward.objects.create(employee=emp, category_id=category_id, year=year, month=month,
                                          evidence=evidence, awarded_at=now)
            elif award.revoked_at is not None or award.evidence != evidence:
                award.awarded_at = now if award.revoked_at is not None else award.awarded_at
                award.revoked_at = None
                award.evidence = evidence
                award.save(update_fields=["awarded_at", "revoked_at", "evidence"])
        for category_id, award in awards[emp.pk].items():
            if category_id not in earned and award.revoked_at is None:
                award.revoked_at = now
                award.save(update_fields=["revoked_at"])
    return len(employees)


def recalculate(request, year, month, employee=None):
    """Super Admin: rebuild finished reports from the current records (after corrections)."""
    cs = CompanySettings.get_solo()
    people = employed_in(visible_employees(request.user), *metrics.month_bounds(year, month))
    if employee is not None:
        people = people.filter(pk=employee.pk)
    count = generate(year, month, people, by=request.user, cs=cs)
    audit.record(request, "PERFORMANCE_REPORTS_RECALCULATED", obj=employee,
                 metadata={"year": year, "month": month, "employees": count})
    return count


def generate_due():
    """Create the missing reports of finished months since attendance began (at most the last
    12). Runs from the scheduled job: after the month ends, and again after downtime. Existing
    reports are never touched."""
    cs = CompanySettings.get_solo()
    first = metrics.tracking_start()
    if first is None:
        return 0
    today = cs.today()
    year, month = metrics.previous_month(today.year, today.month)
    due = []
    for _ in range(BACKFILL_MONTHS):
        start, end = metrics.month_bounds(year, month)
        if end < first:
            break
        due.append((year, month, start, end))
        year, month = metrics.previous_month(year, month)
    created = 0
    for year, month, start, end in reversed(due):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [GENERATION_LOCK])
                if not cursor.fetchone()[0]:
                    return created  # another run is doing it
            missing = employed_in(Employee.objects.select_related("user", "department", "designation"), start, end)
            missing = list(missing.exclude(
                pk__in=MonthlyReport.objects.filter(year=year, month=month).values("employee_id")))
            if missing:
                created += generate(year, month, missing, cs=cs)
    return created


def month_reports(user, year, month, *, department=None, designation=None, employee=None):
    """[{report..., "status": "FINAL" | "PROVISIONAL", "generated_at"}] in employee order.
    A finished month comes from its stored reports; a month without them is calculated live."""
    cs = CompanySettings.get_solo()
    start, end = metrics.month_bounds(year, month)
    if start > cs.today():
        return []
    people = employed_in(visible_employees(user), start, end).order_by("employee_code")
    if employee is not None:
        people = people.filter(pk=employee)
    stored = {
        r.employee_id: r
        for r in MonthlyReport.objects.filter(employee__in=people, year=year, month=month)
    }
    rows, live = [], []
    for emp in people:
        report = stored.get(emp.pk)
        # A stored report belongs to the department and designation of that month.
        dept = report.department_id if report else emp.department_id
        desig = report.designation_id if report else emp.designation_id
        if (department and dept != department) or (designation and desig != designation):
            continue
        rows.append((emp, report))
        if report is None:
            live.append(emp)
    built = build_month(live, year, month, cs) if live else {}
    return [
        {**(report.data if report else built[emp.pk]),
         "status": "FINAL" if report else "PROVISIONAL",
         "generated_at": report.generated_at if report else None}
        for emp, report in rows
    ]


def department_summary(reports):
    groups = defaultdict(list)
    for r in reports:
        dept = r["employee"]["department"]
        groups[(dept["name"], dept["id"]) if dept else (None, None)].append(r["figures"])
    return [
        {"department": {"id": pk, "name": name} if pk else None, "employees": len(items), **combine(items)}
        for (name, pk), items in sorted(groups.items(), key=lambda g: (g[0][0] is None, g[0][0] or ""))
    ]


# --- dashboard -------------------------------------------------------------------------


def _bucket(day, granularity):
    if granularity == "week":
        return day - datetime.timedelta(days=day.weekday())
    return day.replace(day=1) if granularity == "month" else day


def attendance_series(day_lists, granularity, today):
    rows = {}
    for days in day_lists:
        for d in days:
            if d["date"] > today:
                continue
            key = _bucket(d["date"], granularity)
            row = rows.setdefault(key, {"start": key, "present": 0, "absent": 0, "on_leave": 0, "late": 0,
                                        "early": 0, "worked_minutes": 0, "overtime_minutes": 0})
            row["present"] += d["attended"]
            row["absent"] += d["scheduled"] and d["status"] == "ABSENT"
            row["on_leave"] += d["status"] == "ON_LEAVE"
            row["late"] += d["late"]
            row["early"] += bool(d["early_minutes"])
            row["worked_minutes"] += d["worked_minutes"] or 0
            row["overtime_minutes"] += d["overtime_seconds"] // 60
    return [rows[k] for k in sorted(rows)]


def overview(employees, start, end, *, category=None, granularity="day"):
    cs = CompanySettings.get_solo()
    now = timezone.now()
    employees = list(employed_in(employees, start, end).order_by("employee_code"))
    collected = metrics.collect(employees, start, end, cs, category)
    awards = defaultdict(list)
    for a in BadgeAward.objects.filter(
        employee__in=employees, revoked_at__isnull=True, year__gte=start.year, year__lte=end.year
    ).select_related("category"):
        if (start.year, start.month) <= (a.year, a.month) <= (end.year, end.month):
            awards[a.employee_id].append(a.category.name)
    rows = [
        {"employee": ref(e), "figures": collected[e.pk]["figures"], "badges": sorted(set(awards[e.pk]))}
        for e in employees
    ]
    since, until = metrics.instants(start, end, cs)
    by_category = defaultdict(list)
    measured = {}
    for item in collected.values():
        measured = item["measured"]  # shared by all employees
        for t in item["tasks"]:
            by_category[(t.category_id, t.category.name if t.category_id else None)].append(t)
    keys = ("tasks_assigned", "tasks_completed", "tasks_pending", "tasks_overdue", "tasks_timed", "avg_task_seconds",
            "avg_turnaround_seconds", "completion_rate", "on_time_rate", "quality_rate")
    categories = []
    for (pk, name), tasks in sorted(by_category.items(), key=lambda g: (g[0][1] is None, g[0][1] or "")):
        figures = metrics.task_metrics(tasks, measured, since, until, now)
        categories.append({"category": {"id": pk, "name": name} if pk else None, **{k: figures[k] for k in keys}})
    return {
        "date_from": start,
        "date_to": end,
        "employees": len(employees),
        "totals": combine([r["figures"] for r in rows]),
        "departments": department_summary(rows),
        "categories": categories,
        "attendance": attendance_series([i["days"] for i in collected.values()], granularity, cs.today()),
        "results": rows,
        "rules": {
            "working_days": bool(cs.working_days),
            "late": cs.work_start_time is not None and cs.late_grace_minutes is not None,
            "early": cs.work_end_time is not None,
        },
    }


def trends(employees, year, month, months):
    """Month-by-month averages ending with the given month, from the current records."""
    cs = CompanySettings.get_solo()
    first = metrics.tracking_start()
    out = []
    for _ in range(months):
        start, end = metrics.month_bounds(year, month)
        if first is not None and end >= first and start <= cs.today():
            people = list(employed_in(employees, start, end))
            figures = [i["figures"] for i in metrics.collect(people, start, end, cs).values()]
            out.append({"year": year, "month": month, "employees": len(people), **combine(figures)})
        year, month = metrics.previous_month(year, month)
    return out[::-1]


# --- individual sheet ------------------------------------------------------------------


def task_rows(tasks, measured, since, until, now):
    out = []
    for t in sorted(tasks, key=lambda t: t.assigned_at, reverse=True):
        m = measured[t.pk]
        state = metrics.task_state(t, since, until, now)
        out.append({
            "id": t.pk,
            "title": t.title,
            "category": t.category.name if t.category_id else None,
            "complexity": t.complexity,
            "priority": t.priority,
            "status": ("COMPLETED" if state["completed"] else "CANCELLED" if state["cancelled"]
                       else "OVERDUE" if state["overdue"] else t.status if t.is_open else "PENDING"),
            "assigned_at": t.assigned_at,
            "assigned_by": t.assigned_by.full_name if t.assigned_by_id else None,
            "due_date": t.due_date,
            "started_at": m["started_at"],
            "completed_at": t.completed_at,
            "time_status": m["status"],
            "recorded_seconds": m["seconds"],
            "completed_late": state["late"],
            "review_status": t.review_status,
            "awaits_validation": state["completed"] and t.awaits_validation,
        })
    return out


def award_rows(employee):
    return [
        {"id": a.pk, "category": a.category.name, "code": a.category.code, "description": a.category.description,
         "year": a.year, "month": a.month, "awarded_at": a.awarded_at, "revoked_at": a.revoked_at,
         "evidence": a.evidence}
        for a in BadgeAward.objects.filter(employee=employee).select_related("category")
    ]


def streak_payload(employee, year, month, cs=None):
    cs = cs or CompanySettings.get_solo()
    start, end = metrics.month_bounds(year, month)
    days = metrics.day_table([employee], start, end, cs)[employee.pk]
    return {
        **metrics.streaks([employee], cs)[employee.pk],
        "working_days_configured": bool(cs.working_days),
        "year": year,
        "month": month,
        "today": cs.today(),
        "calendar": [
            {k: d[k] for k in ("date", "status", "scheduled", "attended", "late", "leave", "holiday")} for d in days
        ],
    }


def sheet(user, employee, year, month):
    cs = CompanySettings.get_solo()
    start, end = metrics.month_bounds(year, month)
    since, until = metrics.instants(start, end, cs)
    item = metrics.collect([employee], start, end, cs)[employee.pk]
    report = month_reports(user, year, month, employee=employee.pk)
    sessions = employee.overtime_sessions.filter(date__range=(start, end), started_at__isnull=False)
    return {
        "employee": {**ref(employee), "joining_date": employee.joining_date, "has_photo": bool(employee.photo),
                     "photo_version": employee.photo_version},
        "year": year,
        "month": month,
        "today": cs.today(),
        "tracking_since": metrics.tracking_start(),
        # The live figures belong to the days and tasks listed here; `report` is the stored month.
        "figures": item["figures"],
        "report": report[0] if report else None,
        "days": item["days"],
        "tasks": task_rows(item["tasks"], item["measured"], since, until, timezone.now()),
        "overtime": [
            {"id": s.pk, "date": s.date, "started_at": s.started_at, "ended_at": s.ended_at,
             "duration_seconds": s.duration_seconds, "status": s.status, "end_reason": s.end_reason}
            for s in sessions.order_by("started_at")
        ],
        "streak": metrics.streaks([employee], cs)[employee.pk],
        "badges": award_rows(employee),
    }


def day_detail(employee, day):
    """One day in order: check-in, breaks, meetings, tasks worked on, overtime, check-out."""
    from apps.attendance.models import BreakSession, MeetingPause, NonWorkingPeriod
    from apps.tasks import timing

    cs = CompanySettings.get_solo()
    since, until = metrics.instants(day, day, cs)
    rows = metrics.day_table([employee], day, day, cs)[employee.pk]
    events = []
    for kind, model in (("BREAK", BreakSession), ("MEETING", MeetingPause), ("NON_WORKING", NonWorkingPeriod)):
        for s, e in model.objects.filter(
            attendance__employee=employee, attendance__date=day
        ).values_list("started_at", "ended_at"):
            events.append({"kind": kind, "started_at": s, "ended_at": e, "label": ""})
    for s in employee.overtime_sessions.filter(date=day, started_at__isnull=False):
        events.append({"kind": "OVERTIME", "started_at": s.started_at, "ended_at": s.ended_at, "label": ""})
    entries = list(timing.history([employee.pk], since, until).select_related("task"))
    clipped = timing.clip(entries)
    for entry in entries:
        for s, e in intervals.intersect(clipped[entry.pk][0], [(since, until)]):
            events.append({"kind": "TASK", "started_at": s, "ended_at": e, "label": entry.task.title,
                           "task": entry.task_id})
    return {
        "date": day,
        "day": rows[0] if rows else None,
        "events": sorted(events, key=lambda e: e["started_at"]),
    }
