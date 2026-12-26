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

from django.db.models import Q
from django.utils import timezone

from apps.attendance.models import (
    AttendanceRecord,
    BreakSession,
    MeetingPause,
    NonWorkingPeriod,
    OvertimeSession,
    OvertimeStatus,
)
from apps.core import intervals
from apps.organization.models import CompanySettings

from .models import Task, TaskTimeEntry

RECORDED, PARTIAL, UNAVAILABLE = "RECORDED", "PARTIAL", "UNAVAILABLE"
DAY_END = datetime.time(23, 59)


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


def close_all(employee, at, reason, started_by=None):
    """Stop every running task timer of one employee (check-out, end of overtime). `started_by`
    limits it to timers started until then (HR correcting an earlier day)."""
    entries = TaskTimeEntry.objects.select_for_update().filter(employee=employee, ended_at__isnull=True)
    if started_by is not None:
        entries = entries.filter(started_at__lte=started_by)
    for entry in entries:
        _close(entry, at, reason)


def close_stale(now=None):
    """Timers left running past the end of their day (forgotten check-out) stop at 23:59 company
    time of the day they started. Idempotent."""
    cs = CompanySettings.get_solo()
    today = timezone.localtime(now or timezone.now(), cs.tz).date()
    closed = 0
    for entry in TaskTimeEntry.objects.filter(ended_at__isnull=True):
        day = timezone.localtime(entry.started_at, cs.tz).date()
        if day < today:
            _close(entry, datetime.datetime.combine(day, DAY_END, tzinfo=cs.tz), TaskTimeEntry.EndReason.DAY_END)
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


def measure(tasks, now=None):
    """{task_id: {"status", "seconds", "started_at", "running", "intervals"}} for `tasks`."""
    tasks = list(tasks)
    now = now or timezone.now()
    cs = CompanySettings.get_solo()
    entries = defaultdict(list)
    for entry in TaskTimeEntry.objects.filter(task_id__in=[t.pk for t in tasks]).order_by("started_at"):
        entries[entry.task_id].append(entry)
    flat = [e for items in entries.values() for e in items]
    windows = {}
    if flat:
        day = lambda at: timezone.localtime(at, cs.tz).date()  # noqa: E731
        windows = work_windows(
            {e.employee_id for e in flat},
            min(day(e.started_at) for e in flat),
            max(day(e.ended_at or now) for e in flat),
            now,
        )
    out = {}
    for task in tasks:
        rows = entries[task.pk]
        if not rows:
            out[task.pk] = {"status": UNAVAILABLE, "seconds": None, "started_at": None, "running": False,
                            "intervals": []}
            continue
        worked, unfinished = windows[rows[0].employee_id]
        clipped = intervals.intersect([(e.started_at, e.ended_at or now) for e in rows], worked)
        uncertain = any(timezone.localtime(e.started_at, cs.tz).date() in unfinished for e in rows)
        out[task.pk] = {
            "status": PARTIAL if uncertain or not task.time_tracked else RECORDED,
            "seconds": intervals.seconds(clipped),
            "started_at": rows[0].started_at if task.time_tracked else None,
            "running": rows[-1].ended_at is None,
            "intervals": clipped,
        }
    return out


def reviewable_by(user, task):
    """Who may record a quality review: task managers, or the assignee's own manager. Never the
    assignee, nor the person who assigned a task that needs independent validation."""
    if task.status != Task.Status.COMPLETED or task.assigned_to.user_id == user.pk:
        return False
    if task.needs_validation and task.assigned_by_id == user.pk:
        return False
    if user.has_permission("tasks.manage"):
        return True
    manager = task.assigned_to.manager
    return user.has_permission("tasks.approve_team") and manager is not None and manager.user_id == user.pk


def sees_work_details(user, task):
    """Recorded time and quality reviews: the assignee, their own manager, and HR."""
    if task.assigned_to.user_id == user.pk or user.has_permission("tasks.view_all"):
        return True
    manager = task.assigned_to.manager
    return user.has_permission("tasks.view_team") and manager is not None and manager.user_id == user.pk


def history(employee_ids, start, end):
    """Time entries touching [start, end) instants, for one or more employees."""
    return TaskTimeEntry.objects.filter(employee_id__in=employee_ids, started_at__lt=end).filter(
        Q(ended_at__isnull=True) | Q(ended_at__gt=start)
    )
