"""Recorded working time on tasks.

The employee starts, pauses, resumes and completes a task; each running stretch is a
`TaskTimeEntry`. Attendance stays the source of truth for working time:

* a timer only runs while the employee is on the clock (checked in, or overtime running), and
  check-out / the end of overtime stops it;
* when a duration is calculated, every stretch is limited to the recorded attendance and
  overtime of that time, without breaks, meetings and non-working periods. A later attendance
  correction therefore corrects the task time too.

Nothing is estimated. A task without time entries is UNAVAILABLE; a task already in progress
before timing existed, or with time on a day that still lacks its check-out, is PARTIAL.
"""

import datetime
from collections import defaultdict

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.attendance.models import (
    AttendanceRecord,
    BreakSession,
    MeetingPause,
    NonWorkingPeriod,
    OvertimeSession,
    OvertimeStatus,
)
from apps.audit import services as audit
from apps.core import intervals
from apps.organization.models import CompanySettings

from .models import Task, TaskTimeEntry

RECORDED, PARTIAL, UNAVAILABLE = "RECORDED", "PARTIAL", "UNAVAILABLE"
DAY_END = datetime.time(23, 59)


def with_timer(queryset):
    """Adds what Task.is_paused needs, so a list does not ask per task."""
    mine = TaskTimeEntry.objects.filter(task=OuterRef("pk"), employee=OuterRef("assigned_to"))
    return queryset.annotate(timer_used=Exists(mine), timer_running=Exists(mine.filter(ended_at__isnull=True)))


def on_the_clock(employee):
    today = CompanySettings.get_solo().today()
    return (
        AttendanceRecord.objects.filter(
            employee=employee, date=today, check_in__isnull=False, check_out__isnull=True
        ).exists()
        or OvertimeSession.objects.filter(employee=employee, status=OvertimeStatus.ACTIVE).exists()
    )


def open_entry(task, at):
    """Start a running stretch unless one is already running. True when it started."""
    _, created = TaskTimeEntry.objects.get_or_create(
        task=task, ended_at=None, defaults={"employee_id": task.assigned_to_id, "started_at": at}
    )
    return created


def close_task(task, at, reason):
    entry = TaskTimeEntry.objects.select_for_update().filter(task=task, ended_at__isnull=True).first()
    if entry is None:
        return False
    _close(entry, at, reason)
    return True


def _close(entry, at, reason):
    entry.ended_at = max(at, entry.started_at)
    entry.end_reason = reason
    entry.save(update_fields=["ended_at", "end_reason"])


def _auto_pause(entry, at, reason):
    """Stop a timer nobody pressed Pause for, and say so in the task's history."""
    _close(entry, at, reason)
    audit.record(
        None,
        "TASK_AUTO_PAUSED",
        obj=entry.task,
        metadata={"employee": entry.employee_id, "reason": reason, "stopped_at": entry.ended_at},
    )


@transaction.atomic
def close_all(employee, at, reason, started_by=None):
    """Stop every running task timer of one employee (check-out, end of overtime). `started_by`
    limits it to timers started until then (HR correcting an earlier day)."""
    entries = (
        TaskTimeEntry.objects.select_for_update(of=("self",)).select_related("task")
        .filter(employee=employee, ended_at__isnull=True)
    )
    if started_by is not None:
        entries = entries.filter(started_at__lte=started_by)
    for entry in entries:
        _auto_pause(entry, at, reason)


@transaction.atomic
def close_stale(now=None):
    """Timers left running past the end of their day (forgotten check-out) stop at 23:59 company
    time of the day they started. Idempotent."""
    cs = CompanySettings.get_solo()
    today = timezone.localtime(now or timezone.now(), cs.tz).date()
    closed = 0
    # Locked by another run = being closed there, so nothing is recorded twice.
    entries = TaskTimeEntry.objects.select_for_update(of=("self",), skip_locked=True).select_related("task")
    for entry in entries.filter(ended_at__isnull=True):
        day = timezone.localtime(entry.started_at, cs.tz).date()
        if day < today:
            _auto_pause(entry, datetime.datetime.combine(day, DAY_END, tzinfo=cs.tz), TaskTimeEntry.EndReason.DAY_END)
            closed += 1
    return closed


def work_windows(employee_ids, start, end, now=None):
    """{employee_id: (worked intervals, days without a check-out)} from attendance and overtime
    whose company date is in [start, end]. Breaks, meetings and non-working time are removed."""
    cs = CompanySettings.get_solo()
    now = now or timezone.now()
    today = timezone.localtime(now, cs.tz).date()
    present, away, unfinished = defaultdict(list), defaultdict(list), defaultdict(set)
    records = AttendanceRecord.objects.filter(
        employee_id__in=employee_ids, date__range=(start, end), check_in__isnull=False
    )
    for r in records.only("employee_id", "date", "check_in", "check_out"):
        if r.check_out is None and r.date < today:
            unfinished[r.employee_id].add(r.date)
        else:
            present[r.employee_id].append((r.check_in, r.check_out or now))
    for model in (BreakSession, MeetingPause, NonWorkingPeriod):
        rows = model.objects.filter(attendance__employee_id__in=employee_ids, attendance__date__range=(start, end))
        for employee_id, s, e in rows.values_list("employee_id", "started_at", "ended_at"):
            away[employee_id].append((s, e or now))
    windows = {pk: intervals.subtract(items, away[pk]) for pk, items in present.items()}
    overtime = OvertimeSession.objects.filter(
        employee_id__in=employee_ids, date__range=(start, end), started_at__isnull=False
    )
    for employee_id, s, e in overtime.values_list("employee_id", "started_at", "ended_at"):
        windows[employee_id] = intervals.union([*windows.get(employee_id, []), (s, e or now)])
    return {pk: (windows.get(pk, []), unfinished[pk]) for pk in employee_ids}


def clip(entries, now=None):
    """{entry.pk: (worked intervals, uncertain)}: each entry limited to the working time of the
    person who recorded it. Uncertain = that day still lacks its check-out."""
    entries = list(entries)
    if not entries:
        return {}
    now = now or timezone.now()
    cs = CompanySettings.get_solo()
    day = lambda at: timezone.localtime(at, cs.tz).date()  # noqa: E731
    windows = work_windows(
        {e.employee_id for e in entries},
        min(day(e.started_at) for e in entries),
        max(day(e.ended_at or now) for e in entries),
        now,
    )
    return {
        e.pk: (
            intervals.intersect([(e.started_at, e.ended_at or now)], windows[e.employee_id][0]),
            day(e.started_at) in windows[e.employee_id][1],
        )
        for e in entries
    }


def measure(tasks, now=None):
    """{task_id: {"status", "seconds", "started_at", "running", "intervals"}} for `tasks`: the time
    of the current assignee. What earlier assignees recorded is never added to it."""
    tasks = list(tasks)
    now = now or timezone.now()
    assignee = {t.pk: t.assigned_to_id for t in tasks}
    entries = defaultdict(list)
    for entry in TaskTimeEntry.objects.filter(task_id__in=assignee).order_by("started_at"):
        if entry.employee_id == assignee[entry.task_id]:
            entries[entry.task_id].append(entry)
    clipped_entries = clip([e for items in entries.values() for e in items], now)
    out = {}
    for task in tasks:
        rows = entries[task.pk]
        if not rows:
            out[task.pk] = {"status": UNAVAILABLE, "seconds": None, "started_at": None, "running": False,
                            "intervals": []}
            continue
        clipped = intervals.union([span for e in rows for span in clipped_entries[e.pk][0]])
        uncertain = any(clipped_entries[e.pk][1] for e in rows)
        out[task.pk] = {
            "status": PARTIAL if uncertain or not task.time_tracked else RECORDED,
            "seconds": intervals.seconds(clipped),
            "started_at": rows[0].started_at if task.time_tracked else None,
            "running": rows[-1].ended_at is None,
            "intervals": clipped,
        }
    return out


def earlier_assignee_spans(employee_ids, since, until, now=None, category=None):
    """{employee_id: intervals} worked on tasks that now belong to somebody else."""
    entries = [e for e in history(employee_ids, since, until).select_related("task")
               if e.task.assigned_to_id != e.employee_id and category in (None, e.task.category_id)]
    clipped = clip(entries, now)
    out = defaultdict(list)
    for e in entries:
        out[e.employee_id].extend(clipped[e.pk][0])
    return out


def work_periods(viewer, task, now=None):
    """Every recorded stretch of work with who, when, why it ended and the counted time. `seconds`
    is None while the day lacks its check-out: the time cannot be known yet."""
    entries = [e for e in task.time_entries.select_related("employee__user", "employee__manager").order_by("started_at")
               if sees_person(viewer, e.employee)]
    clipped = clip(entries, now)
    return [
        {
            "id": e.pk,
            "employee": {"id": e.employee_id, "full_name": e.employee.user.full_name,
                         "employee_code": e.employee.employee_code},
            "started_at": e.started_at,
            "ended_at": e.ended_at,
            "end_reason": e.end_reason,
            "seconds": None if clipped[e.pk][1] else intervals.seconds(clipped[e.pk][0]),
        }
        for e in entries
    ]


def reviewable_by(user, task):
    """Who may record a quality review: task managers, or the assignee's own manager. Never the
    assignee, nor the person who assigned a task that needs independent validation."""
    if task.status != Task.Status.COMPLETED or task.assigned_to.user_id == user.pk:
        return False
    if task.needs_validation and (
        task.assigned_by_id == user.pk
        or task.reassignments.filter(reassigned_by=user, official=False).exists()
    ):
        return False
    if user.has_permission("tasks.manage"):
        return True
    manager = task.assigned_to.manager
    return user.has_permission("tasks.approve_team") and manager is not None and manager.user_id == user.pk


def sees_work_details(user, task):
    """Recorded time and quality reviews: the assignee, their own manager, and HR."""
    return sees_person(user, task.assigned_to)


def sees_person(user, employee):
    if employee.user_id == user.pk or user.has_permission("tasks.view_all"):
        return True
    manager = employee.manager
    return user.has_permission("tasks.view_team") and manager is not None and manager.user_id == user.pk


def history(employee_ids, start, end):
    """Time entries touching [start, end) instants, for one or more employees."""
    return TaskTimeEntry.objects.filter(employee_id__in=employee_ids, started_at__lt=end).filter(
        Q(ended_at__isnull=True) | Q(ended_at__gt=start)
    )
