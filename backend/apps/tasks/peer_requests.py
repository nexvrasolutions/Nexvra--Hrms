"""Employee-to-employee task requests, with mandatory manager approval.

The flow is deliberately one-way:

    colleague A requests  ->  PENDING (no Task exists, so nothing blocks B's check-out)
                          ->  B's reporting manager approves  ->  Task created, B notified
                          ->  or rejects (with a reason) / A withdraws

Authorization rules, all enforced here (never in the payload):

* A request may only target a colleague in A's own department, resolved from A's employee
  record. An id from another department behaves exactly like a non-existent one.
* Only the target employee's reporting manager may decide. When the target has no manager,
  the decision goes to HR (holders of `tasks.manage`); a Super Admin may always decide.
* A rejected or cancelled request can never become a task: every state change locks the row
  and requires the PENDING status.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import User
from apps.audit import services as audit
from apps.core.exceptions import Conflict
from apps.employees.models import Employee
from apps.notifications.models import Notification
from apps.notifications.services import notify

from .models import Task, TaskAssignmentRequest
from .services import is_official

# Guards against a single employee flooding a colleague's manager with requests.
MAX_PENDING_PER_REQUESTER = 20


def handle(user):
    return f"@{user.username}" if user and user.username else (user.full_name if user else "A colleague")


def _own_employee(user):
    employee = getattr(user, "employee", None)
    if employee is None or employee.department_id is None:
        raise PermissionDenied("You need an employee record with a department to request a task.")
    return employee


def resolve_colleague(requester, employee_id):
    """The target colleague, restricted to the requester's own department.

    Someone from another department is reported exactly like a non-existent employee, so the
    endpoint cannot be used to probe who works elsewhere.
    """
    employee = _own_employee(requester)
    target = (
        Employee.objects.select_related("user", "department", "designation", "manager__user")
        .filter(
            pk=employee_id,
            department_id=employee.department_id,
            employment_status__in=(
                Employee.Status.ACTIVE,
                Employee.Status.PROBATION,
                Employee.Status.NOTICE_PERIOD,
            ),
            user__is_active=True,
        )
        .first()
    )
    if target is None:
        raise ValidationError({"employee_id": ["No colleague with this id was found in your department."]})
    if target.user_id == requester.pk:
        raise ValidationError({"employee_id": ["You cannot request a task for yourself."]})
    return target


def hr_approvers():
    """Fallback approvers for colleagues without a reporting manager."""
    return User.objects.filter(is_active=True, role__permissions__codename="tasks.manage").distinct()


def can_decide(user, request_obj):
    """May `user` approve or reject this request?"""
    if request_obj.status != TaskAssignmentRequest.Status.PENDING:
        return False
    if user.is_super_admin:
        return True
    target = request_obj.requested_for
    if target.manager_id is not None:
        return target.manager.user_id == user.pk
    return user.has_permission("tasks.manage")


def _lock(request_obj):
    return (
        TaskAssignmentRequest.objects.select_for_update(of=("self",))
        .select_related("requested_by", "requested_for__user", "requested_for__manager__user", "approver__user")
        .get(pk=request_obj.pk)
    )


def _assert_pending(request_obj):
    if not request_obj.is_pending:
        raise Conflict(f"This request is already {request_obj.get_status_display().lower()}.")


@transaction.atomic
def create(request, data):
    requester = request.user
    target = resolve_colleague(requester, data["employee_id"])
    title = data["title"].strip()

    if TaskAssignmentRequest.objects.filter(
        requested_by=requester, requested_for=target, status=TaskAssignmentRequest.Status.PENDING, title__iexact=title
    ).exists():
        raise Conflict("You already have a pending request with this title for this colleague.")
    pending = TaskAssignmentRequest.objects.filter(
        requested_by=requester, status=TaskAssignmentRequest.Status.PENDING
    ).count()
    if pending >= MAX_PENDING_PER_REQUESTER:
        raise Conflict("You have too many requests waiting for approval. Wait for a decision first.")

    assignment_request = TaskAssignmentRequest.objects.create(
        requested_by=requester,
        requested_for=target,
        approver=target.manager,
        title=title,
        description=data.get("description", ""),
        priority=data.get("priority", Task.Priority.MEDIUM),
        start_date=data.get("start_date"),
        due_date=data.get("due_date"),
        requires_response=data.get("requires_response", True),
    )

    due = f" Due {assignment_request.due_date:%d %b %Y}." if assignment_request.due_date else ""
    if target.manager_id is not None:
        recipients = [target.manager.user]
        audience = f"{handle(target.manager.user)}, {handle(requester)} asked {handle(target.user)} to take on a task"
    else:
        recipients = list(hr_approvers())
        audience = f"{handle(requester)} asked {handle(target.user)} to take on a task (no manager on record)"
    notify(
        recipients,
        Notification.Type.TASK_REQUEST_CREATED,
        f"Task request needs your approval: {assignment_request.title}",
        f"{audience}.{due}",
        obj=assignment_request,
    )
    audit.record(
        request,
        "TASK_REQUEST_CREATED",
        obj=assignment_request,
        metadata={
            "requested_for": target.pk,
            "employee_code": target.employee_code,
            "approver": target.manager_id,
            "priority": assignment_request.priority,
            "due_date": assignment_request.due_date,
        },
    )
    return assignment_request


@transaction.atomic
def approve(request, request_obj, note=""):
    request_obj = _lock(request_obj)
    # Status first: an already-decided request answers 409 whatever the caller's role.
    _assert_pending(request_obj)
    if not can_decide(request.user, request_obj):
        raise PermissionDenied("Only this colleague's manager can approve the request.")

    target = request_obj.requested_for
    task = Task.objects.create(
        title=request_obj.title,
        description=request_obj.description,
        priority=request_obj.priority,
        start_date=request_obj.start_date,
        due_date=request_obj.due_date,
        requires_response=request_obj.requires_response,
        assigned_by=request_obj.requested_by,
        assigned_to=target,
        # The approval says the work may be done, not that it was done well.
        needs_validation=not is_official(request_obj.requested_by, target),
    )
    request_obj.status = TaskAssignmentRequest.Status.APPROVED
    request_obj.decided_by = request.user
    request_obj.decided_at = timezone.now()
    request_obj.decision_note = note[:500]
    request_obj.task = task
    request_obj.save()

    due = f" Due {task.due_date:%d %b %Y}." if task.due_date else ""
    notify(
        [target.user],
        Notification.Type.TASK_ASSIGNED,
        f"{handle(request_obj.requested_by)} asked you to work on: {task.title}",
        f"Your manager approved the request.{due}",
        obj=task,
    )
    notify(
        [request_obj.requested_by],
        Notification.Type.TASK_REQUEST_APPROVED,
        f"Request approved: {task.title}",
        f"{handle(request.user)} approved it and it is now assigned to {handle(target.user)}.",
        obj=request_obj,
    )
    audit.record(
        request,
        "TASK_REQUEST_APPROVED",
        obj=request_obj,
        metadata={"task": task.pk, "assigned_to": target.pk, "employee_code": target.employee_code,
                  "needs_validation": task.needs_validation},
    )
    return request_obj


@transaction.atomic
def reject(request, request_obj, reason):
    request_obj = _lock(request_obj)
    _assert_pending(request_obj)
    if not can_decide(request.user, request_obj):
        raise PermissionDenied("Only this colleague's manager can reject the request.")

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": ["Explain why the request is rejected."]})

    request_obj.status = TaskAssignmentRequest.Status.REJECTED
    request_obj.decided_by = request.user
    request_obj.decided_at = timezone.now()
    request_obj.decision_note = reason[:500]
    request_obj.save()

    notify(
        [request_obj.requested_by],
        Notification.Type.TASK_REQUEST_REJECTED,
        f"Request rejected: {request_obj.title}",
        f"{handle(request.user)} rejected the request for {handle(request_obj.requested_for.user)}. Reason: {reason}",
        obj=request_obj,
    )
    audit.record(request, "TASK_REQUEST_REJECTED", obj=request_obj, metadata={"reason": reason})
    return request_obj


@transaction.atomic
def cancel(request, request_obj):
    """The requester withdraws a request that is still waiting for a decision."""
    request_obj = _lock(request_obj)
    if request_obj.requested_by_id != request.user.pk and not request.user.is_super_admin:
        raise PermissionDenied("Only the person who made the request can withdraw it.")
    _assert_pending(request_obj)

    request_obj.status = TaskAssignmentRequest.Status.CANCELLED
    request_obj.decided_by = request.user
    request_obj.decided_at = timezone.now()
    request_obj.save()

    notify(
        [request_obj.approver.user] if request_obj.approver_id else list(hr_approvers()),
        Notification.Type.TASK_REQUEST_CANCELLED,
        f"Request withdrawn: {request_obj.title}",
        f"{handle(request.user)} withdrew the request for {handle(request_obj.requested_for.user)}.",
        obj=request_obj,
    )
    audit.record(request, "TASK_REQUEST_CANCELLED", obj=request_obj)
    return request_obj


def visible_to(user):
    """Requests the user may see: their own, the ones they must decide, and (HR) everything."""
    queryset = TaskAssignmentRequest.objects.select_related(
        "requested_by", "requested_for__user", "requested_for__department", "requested_for__designation",
        "approver__user", "decided_by", "task",
    )
    if user.has_permission("tasks.view_all"):
        return queryset
    visible = (
        Q(requested_by=user)
        | Q(requested_for__manager__user=user)
        | Q(approver__user=user)
    )
    if user.has_permission("tasks.manage"):
        # HR decides the requests of colleagues who have no manager on record.
        visible |= Q(requested_for__manager__isnull=True)
    return queryset.filter(visible).distinct()
