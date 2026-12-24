from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel
from apps.organization.models import CompanySettings


class Task(TimeStampedModel):
    """A task HR assigns to one employee.

    The assignee is stored as a foreign key to the Employee record (internal id). HR may look
    the person up by Employee ID or @username, but neither is stored as the relationship, so
    renaming a username never detaches a task.

    OVERDUE is not stored: it is derived (open task whose due date has passed) so it is always
    correct without a background job. See `display_status`.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        URGENT = "URGENT", "Urgent"

    OVERDUE = "OVERDUE"
    OPEN_STATUSES = (Status.PENDING, Status.IN_PROGRESS)

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="tasks_assigned"
    )
    assigned_to = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="tasks")
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.MEDIUM)
    due_date = models.DateTimeField(null=True, blank=True, help_text="Task deadline (date and time).")
    start_date = models.DateTimeField(null=True, blank=True, help_text="Task start (date and time).")
    requires_response = models.BooleanField(
        default=True,
        help_text="The employee must respond before they can check out (see apps/tasks/rules.py).",
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    response = models.TextField(blank=True, help_text="Latest response from the assignee.")
    responded_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cancel_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["assigned_to", "status"]),
            models.Index(fields=["status", "due_date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status="COMPLETED") | models.Q(completed_at__isnull=False),
                name="task_completed_has_time",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="CANCELLED") | models.Q(cancelled_at__isnull=False),
                name="task_cancelled_has_time",
            ),
        ]

    def __str__(self):
        return f"#{self.pk} {self.title} -> {self.assigned_to_id} ({self.status})"

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def is_overdue(self, now=None):
        """Overdue means the deadline has passed. `now` defaults to company time now."""
        if now is None:
            now = CompanySettings.get_solo().now()
        return self.is_open and self.due_date is not None and self.due_date < now

    def display_status(self, now=None):
        return self.OVERDUE if self.is_overdue(now) else self.status


class TaskResponse(models.Model):
    """History of everything the assignee wrote on a task (latest is mirrored on Task.response)."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="responses")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Response to task {self.task_id}"


class TaskAssignmentRequest(TimeStampedModel):
    """An employee asking a colleague to take on a task.

    This is a *request*, not a task: nothing is assigned and nothing can block the colleague's
    check-out until the colleague's reporting manager approves it. On approval a normal `Task`
    is created (and linked back through `task`), so every downstream rule - reminders,
    responses, check-out blocking, reports - keeps working unchanged.

    `approver` records who had to decide (the assignee's manager at request time). It is empty
    when the colleague has no manager: those requests go to HR (holders of `tasks.manage`).
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="task_requests_made"
    )
    requested_for = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="task_requests_received"
    )
    approver = models.ForeignKey(
        "employees.Employee",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="task_requests_to_approve",
        help_text="The assignee's manager at request time; empty means HR decides.",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    priority = models.CharField(max_length=8, choices=Task.Priority.choices, default=Task.Priority.MEDIUM)
    start_date = models.DateTimeField(null=True, blank=True)
    due_date = models.DateTimeField(null=True, blank=True)
    requires_response = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    task = models.OneToOneField(
        Task, null=True, blank=True, on_delete=models.SET_NULL, related_name="source_request"
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["requested_for", "status"]),
            models.Index(fields=["requested_by", "status"]),
            models.Index(fields=["status", "-created_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status="APPROVED")
                | (models.Q(task__isnull=False) & models.Q(decided_at__isnull=False)),
                name="task_request_approved_has_task",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="REJECTED") | models.Q(decided_at__isnull=False),
                name="task_request_rejected_has_time",
            ),
        ]

    def __str__(self):
        return f"Request #{self.pk} {self.title} -> {self.requested_for_id} ({self.status})"

    @property
    def is_pending(self):
        return self.status == self.Status.PENDING
