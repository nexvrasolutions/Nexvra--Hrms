from rest_framework import serializers

from apps.accounts.usernames import USERNAME_MAX_LENGTH
from apps.employees.serializers import employee_ref
from apps.organization.models import CompanySettings

from . import peer_requests, rules, services, timing
from .models import Task, TaskAssignmentRequest, TaskCategory, TaskResponse

MAX_TASKS_PER_BATCH = 25
ASSIGNEE_FIELDS = {"assigned_to", "employee_id", "employee_code", "username"}


def _today(context):
    if "_today" not in context:
        context["_today"] = CompanySettings.get_solo().now()
    return context["_today"]


def validate_task_dates(attrs):
    """Deadline rules shared by HR task creation and peer task requests."""
    start_date = attrs.get("start_date")
    due_date = attrs.get("due_date")
    now = CompanySettings.get_solo().now()
    if due_date is not None and due_date < now:
        raise serializers.ValidationError({"due_date": ["The deadline cannot be in the past."]})
    if start_date is not None and due_date is not None and due_date < start_date:
        raise serializers.ValidationError({"due_date": ["The deadline must be after the start date."]})
    return attrs


def user_ref(user):
    if user is None:
        return None
    return {"id": user.id, "full_name": user.full_name, "username": user.username}


class TaskResponseSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()

    class Meta:
        model = TaskResponse
        fields = ["id", "author", "message", "created_at"]
        read_only_fields = fields

    def get_author(self, response):
        return user_ref(response.author)


class TaskCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskCategory
        fields = ["id", "name", "is_active"]

    def validate_name(self, value):
        value = value.strip()
        same = TaskCategory.objects.filter(name__iexact=value)
        if self.instance is not None:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise serializers.ValidationError("A category with this name already exists.")
        return value


PRIVATE_TO_TEAM = {"work_time", "review_status", "review_note", "reviewed_at", "reviewed_by"}


class TaskSerializer(serializers.ModelSerializer):
    category = serializers.SerializerMethodField()
    assigned_to = serializers.SerializerMethodField()
    assigned_by = serializers.SerializerMethodField()
    display_status = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField()
    is_blocking = serializers.SerializerMethodField()
    is_assignee = serializers.SerializerMethodField()
    can_manage = serializers.SerializerMethodField()
    is_paused = serializers.BooleanField(read_only=True)
    assigned_at = serializers.DateTimeField(read_only=True)
    previous_assignees = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "title",
            "description",
            "priority",
            "start_date",
            "due_date",
            "status",
            "display_status",
            "is_overdue",
            "is_paused",
            "requires_response",
            "assigned_to",
            "assigned_by",
            "assigned_at",
            "previous_assignees",
            "acknowledged_at",
            "response",
            "responded_at",
            "completed_at",
            "cancelled_at",
            "cancel_reason",
            "created_at",
            "updated_at",
            "category",
            "complexity",
            "needs_validation",
            "review_status",
            "review_note",
            "reviewed_at",
            "is_blocking",
            "is_assignee",
            "can_manage",
        ]
        read_only_fields = fields

    def _user(self):
        request = self.context.get("request")
        return request.user if request else None

    def get_category(self, task):
        return {"id": task.category_id, "name": task.category.name} if task.category_id else None

    def get_assigned_to(self, task):
        department = task.assigned_to.department
        return {**employee_ref(task.assigned_to), "department": department.name if department else None}

    def get_assigned_by(self, task):
        if task.assigned_by is None:
            return None
        employee = getattr(task.assigned_by, "employee", None)
        department = employee.department if employee else None
        return {**user_ref(task.assigned_by), "department": department.name if department else None}

    def get_previous_assignees(self, task):
        return [employee_ref(r.from_employee) for r in task.reassignments.all()]

    def to_representation(self, task):
        """Someone who only assigned the task sees its progress and answers, not the assignee's
        recorded working time or quality review."""
        data = super().to_representation(task)
        user = self._user()
        if user and not timing.sees_work_details(user, task):
            for field in PRIVATE_TO_TEAM & data.keys():
                data[field] = None
        return data

    def get_display_status(self, task):
        return task.display_status(_today(self.context))

    def get_is_overdue(self, task):
        return task.is_overdue(_today(self.context))

    def get_is_assignee(self, task):
        user = self._user()
        return bool(user and task.assigned_to.user_id == user.pk)

    def get_is_blocking(self, task):
        user = self._user()
        return bool(
            user
            and task.assigned_to.user_id == user.pk
            and not rules.is_exempt(user)
            and task.requires_response
            and task.status in rules.BLOCKING_STATUSES
            and task.responded_at is None
        )

    def get_can_manage(self, task):
        user = self._user()
        return bool(user and task.is_open and services.manageable_by(user, task))


class TaskDetailSerializer(TaskSerializer):
    responses = TaskResponseSerializer(many=True, read_only=True)
    work_time = serializers.SerializerMethodField()
    reviewed_by = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()
    exchanged_tasks = serializers.SerializerMethodField()
    can_reassign = serializers.SerializerMethodField()
    reassignments = serializers.SerializerMethodField()
    work_periods = serializers.SerializerMethodField()

    class Meta(TaskSerializer.Meta):
        fields = [*TaskSerializer.Meta.fields, "responses", "work_time", "reviewed_by", "can_review", "exchanged_tasks",
                  "can_reassign", "reassignments", "work_periods"]
        read_only_fields = fields

    def get_work_time(self, task):
        """Recorded working time (never estimated; see apps/tasks/timing.py)."""
        measured = timing.measure([task])[task.pk]
        return {k: measured[k] for k in ("status", "seconds", "started_at", "running")}

    def get_can_reassign(self, task):
        user = self._user()
        return bool(user and task.is_open and services.can_reassign(user, task))

    def get_reassignments(self, task):
        return [
            {
                "id": r.pk,
                "from": employee_ref(r.from_employee),
                "to": employee_ref(r.to_employee),
                "by": user_ref(r.reassigned_by),
                "reason": r.reason,
                "at": r.created_at,
            }
            for r in task.reassignments.all()
        ]

    def get_work_periods(self, task):
        user = self._user()
        return timing.work_periods(user, task) if user else []

    def get_reviewed_by(self, task):
        return user_ref(task.reviewed_by)

    def get_can_review(self, task):
        user = self._user()
        return bool(user and timing.reviewable_by(user, task))

    def get_exchanged_tasks(self, task):
        """For the reviewer only: tasks these two people gave each other the other way round."""
        return services.exchanged(task) if self.get_can_review(task) else None


class TaskFieldsSerializer(serializers.Serializer):
    """What one new task consists of."""

    title = serializers.CharField(max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    priority = serializers.ChoiceField(choices=Task.Priority.choices, default=Task.Priority.MEDIUM)
    start_date = serializers.DateTimeField(required=False, allow_null=True)
    due_date = serializers.DateTimeField(required=False, allow_null=True, help_text="Task deadline (date and time).")
    requires_response = serializers.BooleanField(
        required=False, help_text="Default: true for HR and the employee's manager, false for colleagues."
    )
    category = serializers.PrimaryKeyRelatedField(
        queryset=TaskCategory.objects.filter(is_active=True), required=False, allow_null=True
    )
    complexity = serializers.ChoiceField(choices=Task.Complexity.choices, required=False, allow_blank=True)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Title is required.")
        return value

    def validate(self, attrs):
        return validate_task_dates(attrs)


class AssigneeSerializer(serializers.Serializer):
    """The assignee is identified by ONE of `employee_id` (from the autocomplete), `employee_code`
    or `username`; the server resolves it to the internal employee record."""

    employee_id = serializers.IntegerField(required=False, min_value=1)
    employee_code = serializers.CharField(required=False, allow_blank=True, max_length=32)
    username = serializers.CharField(required=False, allow_blank=True, max_length=USERNAME_MAX_LENGTH + 1)


class TaskCreateSerializer(AssigneeSerializer, TaskFieldsSerializer):
    pass


class TaskBulkCreateSerializer(AssigneeSerializer):
    tasks = serializers.ListField(child=serializers.DictField(), min_length=1, max_length=MAX_TASKS_PER_BATCH)

    def validate(self, attrs):
        rows = TaskFieldsSerializer(data=attrs["tasks"], many=True)
        if not rows.is_valid():
            raise services.row_errors(rows.errors)
        return {**attrs, "tasks": rows.validated_data}


class TaskUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    priority = serializers.ChoiceField(choices=Task.Priority.choices, required=False)
    start_date = serializers.DateTimeField(required=False, allow_null=True)
    due_date = serializers.DateTimeField(required=False, allow_null=True)
    requires_response = serializers.BooleanField(required=False)
    category = serializers.PrimaryKeyRelatedField(
        queryset=TaskCategory.objects.all(), required=False, allow_null=True
    )
    complexity = serializers.ChoiceField(choices=Task.Complexity.choices, required=False, allow_blank=True)

    def to_internal_value(self, data):
        """An edit cannot do anything else: saying "saved" for a field it ignores would be untrue."""
        errors = {
            field: ["Use Reassign to give the task to another employee." if field in ASSIGNEE_FIELDS
                    else "This cannot be changed here."]
            for field in data if field not in self.fields
        }
        if errors:
            raise serializers.ValidationError(errors)
        return super().to_internal_value(data)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Title is required.")
        return value

    def validate(self, attrs):
        instance = getattr(self, "instance", None)
        start_date = attrs.get("start_date", getattr(instance, "start_date", None) if instance else None)
        due_date = attrs.get("due_date", getattr(instance, "due_date", None) if instance else None)
        now = CompanySettings.get_solo().now()
        if due_date is not None and due_date < now:
            raise serializers.ValidationError({"due_date": ["The deadline cannot be in the past."]})
        if start_date is not None and due_date is not None and due_date < start_date:
            raise serializers.ValidationError({"due_date": ["The deadline must be after the start date."]})
        return attrs


class TaskReassignSerializer(AssigneeSerializer):
    """`current_employee_id`: who had the task on the caller's screen; refused when that is outdated."""

    reason = serializers.CharField(max_length=500, trim_whitespace=True)
    due_date = serializers.DateTimeField(required=False, allow_null=True)
    current_employee_id = serializers.IntegerField(required=False, min_value=1)


class TaskMessageSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=5000, trim_whitespace=True)


class TaskCompleteSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=5000, required=False, allow_blank=True)


class TaskReviewSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=Task.Review.choices)
    complexity = serializers.ChoiceField(choices=Task.Complexity.choices, required=False)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class TaskCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True)


class TaskRequestSerializer(serializers.ModelSerializer):
    """A peer task request as the UI sees it, including what the caller may do with it."""

    requested_by = serializers.SerializerMethodField()
    requested_for = serializers.SerializerMethodField()
    approver = serializers.SerializerMethodField()
    decided_by = serializers.SerializerMethodField()
    task_id = serializers.SerializerMethodField()
    is_requester = serializers.SerializerMethodField()
    can_decide = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = TaskAssignmentRequest
        fields = [
            "id",
            "status",
            "title",
            "description",
            "priority",
            "start_date",
            "due_date",
            "requires_response",
            "requested_by",
            "requested_for",
            "approver",
            "decided_by",
            "decided_at",
            "decision_note",
            "task_id",
            "is_requester",
            "can_decide",
            "can_cancel",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def _user(self):
        request = self.context.get("request")
        return request.user if request else None

    def get_requested_by(self, obj):
        return user_ref(obj.requested_by)

    def get_requested_for(self, obj):
        return {
            **employee_ref(obj.requested_for),
            "department": obj.requested_for.department.name if obj.requested_for.department_id else None,
            "designation": obj.requested_for.designation.name if obj.requested_for.designation_id else None,
        }

    def get_approver(self, obj):
        """The manager who must decide; null means HR decides (the colleague has no manager)."""
        return user_ref(obj.approver.user) if obj.approver_id else None

    def get_decided_by(self, obj):
        return user_ref(obj.decided_by)

    def get_task_id(self, obj):
        return obj.task_id

    def get_is_requester(self, obj):
        user = self._user()
        return bool(user and obj.requested_by_id == user.pk)

    def get_can_decide(self, obj):
        user = self._user()
        return bool(user and peer_requests.can_decide(user, obj))

    def get_can_cancel(self, obj):
        user = self._user()
        return bool(
            user
            and obj.is_pending
            and (obj.requested_by_id == user.pk or user.is_super_admin)
        )


class TaskRequestCreateSerializer(serializers.Serializer):
    """`employee_id` comes from the department-scoped autocomplete; the server re-checks the
    department, so an id from elsewhere is rejected exactly like an unknown id."""

    employee_id = serializers.IntegerField()
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    priority = serializers.ChoiceField(choices=Task.Priority.choices, default=Task.Priority.MEDIUM)
    start_date = serializers.DateTimeField(required=False, allow_null=True)
    due_date = serializers.DateTimeField(required=False, allow_null=True)
    requires_response = serializers.BooleanField(default=True)

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Title is required.")
        return value

    def validate(self, attrs):
        return validate_task_dates(attrs)


class TaskRequestDecisionSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)
