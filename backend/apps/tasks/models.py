from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel
from apps.organization.models import CompanySettings


class TaskCategory(TimeStampedModel):
    """Kind of work, defined by HR (none are seeded). Used to compare like with like."""

    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "task categories"

    def __str__(self):
        return self.name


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

    class Complexity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"

    class Review(models.TextChoices):
        APPROVED = "APPROVED", "Approved"
        NEEDS_IMPROVEMENT = "NEEDS_IMPROVEMENT", "Needs improvement"

    # Derived for display, never stored (see `display_status`).
    OVERDUE = "OVERDUE"
    PAUSED = "PAUSED"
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
    category = models.ForeignKey(TaskCategory, null=True, blank=True, on_delete=models.PROTECT, related_name="tasks")
    complexity = models.CharField(max_length=6, choices=Complexity.choices, blank=True)
    # Quality review of the finished work (empty = not reviewed).
    review_status = models.CharField(max_length=20, choices=Review.choices, blank=True)
    review_note = models.CharField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    time_tracked = models.BooleanField(
        default=False,
        help_text="The task left PENDING while work timing existed, so its recorded time is complete.",
    )
    # Decided when the task is created (services.is_official), so a later role change keeps it.
    needs_validation = models.BooleanField(
        default=False,
        help_text="Assigned by a colleague: counts for performance only after HR or the manager reviewed it.",
    )

    reassigned_at = models.DateTimeField(
        null=True, blank=True, help_text="When the current assignee took over from somebody else (TaskReassignment)."
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["assigned_to", "status"]),
            models.Index(fields=["assigned_to", "completed_at"]),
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

    @property
    def awaits_validation(self):
        """Finished work from a colleague that HR or the manager has not reviewed yet."""
        return self.needs_validation and self.status == self.Status.COMPLETED and not self.review_status

    @property
    def earns_credit(self):
        """May this task, once completed, improve the assignee's performance figures?"""
        return not self.needs_validation or self.review_status == self.Review.APPROVED

    def is_overdue(self, now=None):
        """Overdue means the deadline has passed. `now` defaults to company time now."""
        if now is None:
            now = CompanySettings.get_solo().now()
        return self.is_open and self.due_date is not None and self.due_date < now

    @property
    def assigned_at(self):
        """Since when the task belongs to the current assignee."""
        return self.reassigned_at or self.created_at

    @property
    def is_paused(self):
        """In progress, work time was recorded for the current assignee, and no timer is running.
        A task without any recorded time (older tasks) is simply in progress: nothing is guessed."""
        if self.status != self.Status.IN_PROGRESS:
            return False
        if not hasattr(self, "timer_used"):  # lists add both values in one query (timing.with_timer)
            running = set(
                self.time_entries.filter(employee_id=self.assigned_to_id).values_list("ended_at__isnull", flat=True)
            )
            self.timer_used, self.timer_running = bool(running), True in running
        return self.timer_used and not self.timer_running

    def refresh_from_db(self, *args, **kwargs):
        self.__dict__.pop("timer_used", None)
        self.__dict__.pop("timer_running", None)
        super().refresh_from_db(*args, **kwargs)

    def display_status(self, now=None):
        if self.is_overdue(now):
            return self.OVERDUE
        return self.PAUSED if self.is_paused else self.status


class TaskTimeEntry(models.Model):
    """One running stretch of work on a task (see apps/tasks/timing.py). `employee` is the
    assignee when it started."""

    class EndReason(models.TextChoices):
        PAUSED = "PAUSED", "Paused"
        COMPLETED = "COMPLETED", "Task completed"
        CANCELLED = "CANCELLED", "Task cancelled"
        CHECKOUT = "CHECKOUT", "Checked out / overtime ended"
        DAY_END = "DAY_END", "End of the day"
        REASSIGNED = "REASSIGNED", "Task given to another employee"

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="time_entries")
    employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="task_time_entries")
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=10, choices=EndReason.choices, blank=True)

    class Meta:
        ordering = ["started_at", "id"]
        verbose_name_plural = "task time entries"
        indexes = [models.Index(fields=["employee", "started_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["task"], condition=models.Q(ended_at__isnull=True), name="task_time_one_running"
            ),
            models.CheckConstraint(
                condition=models.Q(ended_at__isnull=True) | models.Q(ended_at__gte=models.F("started_at")),
                name="task_time_end_after_start",
            ),
        ]

    def __str__(self):
        return f"Task {self.task_id} {self.started_at:%Y-%m-%d %H:%M}"


class TaskReassignment(models.Model):
    """An open task given to another employee. Work time stays with the person who recorded it
    (TaskTimeEntry.employee); this row keeps who had the task before."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="reassignments")
    from_employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="+")
    to_employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="+")
    reassigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    reason = models.CharField(max_length=500)
    official = models.BooleanField(help_text="It was this person's job to give the new employee work.")
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_employee=models.F("to_employee")), name="task_reassigned_to_other"
            ),
        ]

    def __str__(self):
        return f"Task {self.task_id}: {self.from_employee_id} -> {self.to_employee_id}"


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
