"""Task workflow. State changes happen here, inside transactions with row locks, and the
caller's identity always comes from the authenticated request - never from the payload."""

import datetime
import uuid

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts import usernames
from apps.accounts.services import users_with_permission
from apps.audit import services as audit
from apps.core.exceptions import Conflict
from apps.employees.models import Employee
from apps.notifications.models import Notification
from apps.notifications.services import notify

from . import timing
from .models import Task, TaskReassignment, TaskResponse, TaskTimeEntry

EDITABLE_FIELDS = ["title", "description", "priority", "start_date", "due_date", "requires_response",
                   "category", "complexity"]


def handle(user):
    return f"@{user.username}" if user.username else user.full_name


def assigner_name(user):
    """How a task message names the person behind it: HR speaks as "HR", a colleague by @handle."""
    return "HR" if user.has_permission("tasks.manage") else handle(user)


def can_require_response(user, employee):
    """Only HR and the employee's own manager may make a task block the employee's check-out."""
    if user.has_permission("tasks.manage"):
        return True
    manager = employee.manager
    return user.has_permission("tasks.approve_team") and manager is not None and manager.user_id == user.pk


def is_official(user, employee):
    """Is it this person's job to give the employee work? The employee's own manager, HR for people
    outside HR (not for their own manager), and a Super Admin for everybody except another one.
    Any other task is a colleague's: it earns nothing until somebody independent has reviewed it."""
    manager = employee.manager
    if manager is not None and manager.user_id == user.pk and user.has_permission("tasks.approve_team"):
        return True
    if user.is_super_admin:
        return not employee.user.is_super_admin
    if not user.has_permission("tasks.manage") or employee.user.has_permission("tasks.manage"):
        return False
    own = getattr(user, "employee", None)
    return own is None or own.manager_id != employee.pk


EXCHANGE_WINDOW = datetime.timedelta(days=90)


def exchanged(task):
    """How many tasks the assignee gave the assigner around the same time (90 days either way)."""
    if not task.needs_validation or task.assigned_by_id is None:
        return 0
    return (
        Task.objects.filter(
            assigned_by_id=task.assigned_to.user_id,
            assigned_to__user_id=task.assigned_by_id,
            created_at__range=(task.created_at - EXCHANGE_WINDOW, task.created_at + EXCHANGE_WINDOW),
        )
        .exclude(status=Task.Status.CANCELLED)
        .count()
    )


def _validators(task):
    """Who is asked to review a colleague's task: the employee's manager, otherwise HR."""
    manager = task.assigned_to.manager
    if manager is not None and manager.user.is_active and timing.reviewable_by(manager.user, task):
        return [manager.user]
    return [u for u in users_with_permission("tasks.manage") if timing.reviewable_by(u, task)]


def resolve_assignee(employee_code=None, username=None, employee_id=None):
    """Find the active employee for ONE of: internal id (autocomplete), Employee ID, username."""
    employee_code = (employee_code or "").strip()
    username = usernames.normalize(username)
    if [bool(employee_id), bool(employee_code), bool(username)].count(True) != 1:
        raise ValidationError(
            {"non_field_errors": ["Identify the employee by Employee ID or by username (one of them)."]}
        )
    qs = Employee.objects.select_related("user", "department", "designation", "manager").exclude(
        employment_status=Employee.Status.EXITED
    )
    if employee_id:
        employee = qs.filter(pk=employee_id).first()
        field, label = "employee_id", "id"
    elif employee_code:
        employee = qs.filter(employee_code__iexact=employee_code).first()
        field, label = "employee_code", "Employee ID"
    else:
        employee = qs.filter(user__username=username).first()
        field, label = "username", "username"
    if employee is None or not employee.user.is_active:
        raise ValidationError({field: [f"No active employee found with this {label}."]})
    return employee, field


def _lock(task):
    return (
        Task.objects.select_for_update(of=("self",))
        .select_related("assigned_to__user", "assigned_to__manager", "assigned_by")
        .get(pk=task.pk)
    )


def _assert_open(task, verb):
    if not task.is_open:
        raise Conflict(f"This task is {task.get_status_display().lower()} and can no longer be {verb}.")


def _assert_assignee(user, task):
    if task.assigned_to.user_id != user.pk:
        raise PermissionDenied("Only the assigned employee can do this.")


def assert_can_manage(user, task):
    if task.assigned_to.user_id == user.pk and not user.is_super_admin:
        raise PermissionDenied("You cannot manage a task assigned to you.")
    if not manageable_by(user, task):
        raise PermissionDenied("Only HR or the person who assigned this task can change it.")


def manageable_by(user, task):
    """Edit, remind, cancel: HR, or the person who assigned it directly. A task that came from an
    approved request stays with HR, so nobody can change it after the manager's decision."""
    if task.assigned_to.user_id == user.pk and not user.is_super_admin:
        return False
    if user.has_permission("tasks.manage"):
        return True
    return (
        user.has_permission("tasks.assign")
        and task.assigned_by_id == user.pk
        and not hasattr(task, "source_request")
    )


def _assignee_for(request, data):
    employee, looked_up_by = resolve_assignee(
        data.get("employee_code"), data.get("username"), data.get("employee_id")
    )
    if employee.user_id == request.user.pk:
        raise ValidationError({looked_up_by: ["You cannot assign a task to yourself."]})
    return employee, looked_up_by


def _response_rule(user, employee, wanted):
    """The `requires_response` value to store. `wanted` is None when the caller did not say."""
    allowed = can_require_response(user, employee)
    if wanted and not allowed:
        raise ValidationError(
            {"requires_response": ["Only HR or the employee's manager can require a response before check-out."]}
        )
    return allowed if wanted is None else wanted


@transaction.atomic
def create(request, data):
    employee, looked_up_by = _assignee_for(request, data)
    task = _create(request, employee, data, looked_up_by)
    due = f" Due {task.due_date:%d %b %Y}." if task.due_date else ""
    notify(
        [employee.user],
        Notification.Type.TASK_ASSIGNED,
        f"{handle(employee.user)}, {assigner_name(request.user)} assigned you a new task",
        f"Task assigned to Employee ID {employee.employee_code}: {task.title}.{due}",
        obj=task,
    )
    return task


def _same_task(title, due_date):
    return " ".join(title.split()).casefold(), due_date


def _duplicate_errors(employee, rows):
    """{row index: message} for rows that repeat another row, or a task that is still open for this
    employee (same title and deadline)."""
    open_tasks = {
        _same_task(title, due)
        for title, due in Task.objects.filter(assigned_to=employee, status__in=Task.OPEN_STATUSES).values_list(
            "title", "due_date"
        )
    }
    errors, seen = {}, {}
    for index, row in enumerate(rows):
        key = _same_task(row["title"], row.get("due_date"))
        if key in seen:
            errors[index] = f"Same title and deadline as task {seen[key] + 1}."
        elif key in open_tasks:
            errors[index] = "This employee already has an open task with this title and deadline."
        seen.setdefault(key, index)
    return errors


@transaction.atomic
def create_many(request, data):
    """Assign several tasks to one employee: all of them, or none when anything is wrong."""
    employee, looked_up_by = _assignee_for(request, data)
    rows = data["tasks"]
    # One batch at a time per employee, so a repeated click or request meets the duplicate check.
    Employee.objects.select_for_update(no_key=True).get(pk=employee.pk)
    problems = _duplicate_errors(employee, rows)
    if problems:
        raise row_errors([{"title": [problems[i]]} if i in problems else {} for i in range(len(rows))])
    batch = uuid.uuid4().hex
    tasks = [_create(request, employee, row, looked_up_by, batch) for row in rows]
    count = len(tasks)
    titles = "; ".join(task.title for task in tasks[:5]) + ("…" if count > 5 else "")
    notify(
        [employee.user],
        Notification.Type.TASK_ASSIGNED,
        f"{handle(employee.user)}, {assigner_name(request.user)} assigned you "
        + ("a new task" if count == 1 else f"{count} new tasks"),
        f"Assigned to Employee ID {employee.employee_code}: {titles}",
        obj=tasks[0],
    )
    return employee, tasks


def row_errors(errors):
    """400 for a batch: `tasks` has one entry per row, {} for the rows that are fine."""
    numbers = ", ".join(str(i + 1) for i, error in enumerate(errors) if error)
    return ValidationError(
        {"non_field_errors": [f"Nothing was assigned. Please correct task {numbers}."], "tasks": errors}
    )


def _create(request, employee, data, looked_up_by, batch=None):
    task = Task.objects.create(
        title=data["title"],
        description=data.get("description", ""),
        priority=data.get("priority", Task.Priority.MEDIUM),
        start_date=data.get("start_date"),
        due_date=data.get("due_date"),
        requires_response=_response_rule(request.user, employee, data.get("requires_response")),
        category=data.get("category"),
        complexity=data.get("complexity", ""),
        assigned_by=request.user,
        assigned_to=employee,
        needs_validation=not is_official(request.user, employee),
    )
    audit.record(
        request,
        "TASK_CREATED",
        obj=task,
        metadata={
            "assigned_to": employee.pk,
            "employee_code": employee.employee_code,
            "looked_up_by": looked_up_by,
            "priority": task.priority,
            "due_date": task.due_date,
            "requires_response": task.requires_response,
            "needs_validation": task.needs_validation,
            **({"batch": batch} if batch else {}),
        },
    )
    return task


@transaction.atomic
def update(request, task, data):
    task = _lock(task)
    assert_can_manage(request.user, task)
    _assert_open(task, "edited")
    fields = [f for f in EDITABLE_FIELDS if f in data and data[f] != getattr(task, f)]
    if not fields:
        return task  # nothing changed, so the history says nothing either
    if data.get("requires_response") and not task.requires_response:
        _response_rule(request.user, task.assigned_to, True)
    before = audit.snapshot(task, fields)
    for field in fields:
        setattr(task, field, data[field])
    task.save()
    audit.record(request, "TASK_UPDATED", obj=task, changes=audit.diff(before, audit.snapshot(task, fields)))
    return task


def can_reassign(user, task):
    """HR and Super Admin: any task. A manager: tasks of their own direct reports. Nobody else,
    not even the person who assigned the task."""
    if user.has_permission("tasks.manage"):
        return True
    manager = task.assigned_to.manager
    return user.has_permission("tasks.approve_team") and manager is not None and manager.user_id == user.pk


@transaction.atomic
def reassign(request, task, data):
    """Give an open task to another employee, who starts it from the beginning. Recorded work time,
    responses and history stay with the person they came from."""
    task = _lock(task)
    user, previous = request.user, task.assigned_to
    if not can_reassign(user, task):
        raise PermissionDenied("Only HR, or a manager within their own team, can give this task to somebody else.")
    _assert_open(task, "given to somebody else")
    if data.get("current_employee_id") not in (None, previous.pk):
        raise Conflict("Somebody else has just reassigned this task. Reload it first.")
    employee, field = resolve_assignee(data.get("employee_code"), data.get("username"), data.get("employee_id"))
    if employee.pk == previous.pk:
        raise ValidationError({field: ["This employee already has the task."]})
    if employee.user_id == user.pk:
        raise ValidationError({field: ["You cannot assign a task to yourself."]})
    if not user.has_permission("tasks.manage") and (employee.manager is None or employee.manager.user_id != user.pk):
        raise PermissionDenied("You can only give this task to somebody in your own team.")
    now = timezone.now()
    due_date = data.get("due_date") or task.due_date
    if due_date is not None and due_date < now:
        raise ValidationError({"due_date": ["The deadline has passed. Set a new deadline for the new employee."]})
    if due_date is not None and task.start_date is not None and due_date < task.start_date:
        raise ValidationError({"due_date": ["The deadline must be after the start date."]})

    name = lambda e: f"{e.user.full_name} ({e.employee_code})"  # noqa: E731
    official = is_official(user, employee)
    changes = {"assigned_to": [name(previous), name(employee)]}
    if task.status != Task.Status.PENDING:
        changes["status"] = [task.status, Task.Status.PENDING]
    if due_date != task.due_date:
        changes["due_date"] = [task.due_date, due_date]
    kept = {"previous_acknowledged_at": task.acknowledged_at, "previous_responded_at": task.responded_at}
    timing.close_task(task, now, TaskTimeEntry.EndReason.REASSIGNED)
    TaskReassignment.objects.create(task=task, from_employee=previous, to_employee=employee, reassigned_by=user,
                                    reason=data["reason"], official=official, created_at=now)
    task.assigned_to = employee
    task.reassigned_at = now
    task.due_date = due_date
    task.status = Task.Status.PENDING
    task.acknowledged_at = task.responded_at = None
    task.response = ""  # every response stays in TaskResponse
    task.time_tracked = False
    # A colleague's task stays one; giving it to its own author does not make it official either.
    task.needs_validation = task.needs_validation or not official or task.assigned_by_id == employee.user_id
    task.save()
    due = f" Due {due_date:%d %b %Y}." if due_date else ""
    notify(
        [employee.user],
        Notification.Type.TASK_ASSIGNED,
        f"{handle(employee.user)}, {assigner_name(user)} gave you a task: {task.title}",
        f"It was assigned to {previous.user.full_name} before. Reason: {data['reason']}.{due}",
        obj=task,
    )
    # No link: the task is no longer theirs to open.
    notify(
        [previous.user],
        Notification.Type.TASK_REASSIGNED,
        f"Task given to somebody else: {task.title}",
        f"{assigner_name(user)} gave it to {employee.user.full_name}. Reason: {data['reason']}. "
        "Your recorded work time stays yours.",
    )
    audit.record(
        request,
        "TASK_REASSIGNED",
        obj=task,
        changes=changes,
        metadata={"from_employee": previous.pk, "to_employee": employee.pk, "reason": data["reason"],
                  "needs_validation": task.needs_validation, **{k: v for k, v in kept.items() if v}},
    )
    return task


@transaction.atomic
def cancel(request, task, reason=""):
    task = _lock(task)
    assert_can_manage(request.user, task)
    _assert_open(task, "cancelled")
    previous = task.status
    task.status = Task.Status.CANCELLED
    task.cancelled_at = timezone.now()
    task.cancelled_by = request.user
    task.cancel_reason = reason
    task.save()
    timing.close_task(task, task.cancelled_at, TaskTimeEntry.EndReason.CANCELLED)
    notify(
        [task.assigned_to.user],
        Notification.Type.TASK_CANCELLED,
        f"Task cancelled: {task.title}",
        reason or f"{assigner_name(request.user)} cancelled this task. No further action is needed.",
        obj=task,
    )
    audit.record(
        request, "TASK_CANCELLED", obj=task, changes={"status": [previous, task.status]}, metadata={"reason": reason}
    )
    return task


@transaction.atomic
def remind(request, task):
    task = _lock(task)
    assert_can_manage(request.user, task)
    _assert_open(task, "reminded about")
    notify(
        [task.assigned_to.user],
        Notification.Type.TASK_REMINDER,
        f"{handle(task.assigned_to.user)}, reminder: {task.title}",
        f"{assigner_name(request.user)} sent a reminder about this task."
        + (f" Due {task.due_date:%d %b %Y}." if task.due_date else ""),
        obj=task,
    )
    audit.record(request, "TASK_REMINDER_SENT", obj=task)
    return task


@transaction.atomic
def start(request, task):
    task = _lock(task)
    _assert_assignee(request.user, task)
    _assert_open(task, "started")
    if task.status == Task.Status.PENDING:
        now = timezone.now()
        task.status = Task.Status.IN_PROGRESS
        task.acknowledged_at = task.acknowledged_at or now
        task.time_tracked = True
        task.save()
        if timing.on_the_clock(task.assigned_to):
            timing.open_entry(task, now)
        audit.record(request, "TASK_STARTED", obj=task, changes={"status": [Task.Status.PENDING, task.status]})
    return task


@transaction.atomic
def pause(request, task):
    task = _lock(task)
    _assert_assignee(request.user, task)
    _assert_open(task, "paused")
    if not timing.close_task(task, timezone.now(), TaskTimeEntry.EndReason.PAUSED):
        raise Conflict("Work on this task is not running.")
    audit.record(request, "TASK_PAUSED", obj=task)
    return task


@transaction.atomic
def resume(request, task):
    """Start (again) recording work on a task that is in progress."""
    task = _lock(task)
    _assert_assignee(request.user, task)
    _assert_open(task, "resumed")
    if task.status == Task.Status.PENDING:
        raise Conflict("Start this task first.")
    if not timing.on_the_clock(task.assigned_to):
        raise Conflict("Check in first. Task time is recorded only during your working time.")
    timing.close_stale()
    if not timing.open_entry(task, timezone.now()):
        raise Conflict("Work on this task is already running.")
    audit.record(request, "TASK_RESUMED", obj=task)
    return task


@transaction.atomic
def review(request, task, outcome, note="", complexity=None):
    """Quality review of a completed task. It can be changed later; every change is audited.

    For a colleague's task this is also what makes it count, so the reviewer (never the person who
    assigned it) sets the complexity, and explains an approval when the two gave each other tasks."""
    task = _lock(task)
    if task.status != Task.Status.COMPLETED:
        raise Conflict("Only a completed task can be reviewed.")
    if not timing.reviewable_by(request.user, task):
        raise PermissionDenied("You cannot review this task.")
    given_back = exchanged(task)
    if task.needs_validation and not complexity:
        raise ValidationError({"complexity": ["Set the complexity: a colleague assigned this task."]})
    if given_back and outcome == Task.Review.APPROVED and not note.strip():
        raise ValidationError({"note": ["These two people assigned tasks to each other. Explain the approval."]})
    fields = ["review_status", "review_note", "complexity"]
    before = audit.snapshot(task, fields)
    task.complexity = complexity or task.complexity
    task.review_status = outcome
    task.review_note = note
    task.reviewed_by = request.user
    task.reviewed_at = timezone.now()
    task.save(update_fields=[*fields, "reviewed_by", "reviewed_at", "updated_at"])
    audit.record(
        request,
        "TASK_REVIEWED",
        obj=task,
        changes=audit.diff(before, audit.snapshot(task, fields)),
        metadata={"needs_validation": task.needs_validation, "exchanged_tasks": given_back},
    )
    return task


def _add_response(request, task, message):
    now = timezone.now()
    TaskResponse.objects.create(task=task, author=request.user, message=message)
    task.response = message
    task.responded_at = now
    if task.status == Task.Status.PENDING:
        task.status = Task.Status.IN_PROGRESS
        task.time_tracked = True
    task.acknowledged_at = task.acknowledged_at or now


@transaction.atomic
def respond(request, task, message):
    task = _lock(task)
    _assert_assignee(request.user, task)
    _assert_open(task, "responded to")
    previous = task.status
    _add_response(request, task, message)
    task.save()
    if task.assigned_by_id:
        notify(
            [task.assigned_by],
            Notification.Type.TASK_RESPONSE,
            f"{handle(request.user)} responded to: {task.title}",
            message[:300],
            obj=task,
        )
    # The response text is work content kept on the task itself; the audit log only records the event.
    audit.record(
        request,
        "TASK_RESPONDED",
        obj=task,
        changes={"status": [previous, task.status]} if previous != task.status else None,
        metadata={"length": len(message)},
    )
    return task


@transaction.atomic
def complete(request, task, message=""):
    task = _lock(task)
    _assert_assignee(request.user, task)
    _assert_open(task, "completed")
    if message:
        _add_response(request, task, message)
    elif task.requires_response and task.responded_at is None:
        raise ValidationError({"response": ["Add a response before completing this task."]})
    previous = task.status
    task.status = Task.Status.COMPLETED
    task.completed_at = timezone.now()
    task.save()
    timing.close_task(task, task.completed_at, TaskTimeEntry.EndReason.COMPLETED)
    if task.assigned_by_id:
        notify(
            [task.assigned_by],
            Notification.Type.TASK_COMPLETED,
            f"{handle(request.user)} completed: {task.title}",
            message[:300] if message else "",
            obj=task,
        )
    if task.awaits_validation:
        notify(
            _validators(task),
            Notification.Type.TASK_COMPLETED,
            f"Quality review needed: {task.title}",
            f"{handle(request.user)} finished a task from a colleague. It counts for performance after your review.",
            obj=task,
        )
    audit.record(request, "TASK_COMPLETED", obj=task, changes={"status": [previous, task.status]})
    return task
