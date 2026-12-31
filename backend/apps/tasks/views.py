import django_filters
from django.db.models import Exists, F, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.audit import services as audit
from apps.core.permissions import SCOPE_ALL, SCOPE_TEAM, HasPermission, get_scope
from apps.employees import search as employee_search
from apps.employees.serializers import employee_ref
from apps.organization.models import CompanySettings

from . import history as task_history
from . import peer_requests, rules, services, timing
from .models import Task, TaskAssignmentRequest, TaskCategory, TaskReassignment
from .serializers import (
    TaskBulkCreateSerializer,
    TaskCancelSerializer,
    TaskCategorySerializer,
    TaskCompleteSerializer,
    TaskCreateSerializer,
    TaskDetailSerializer,
    TaskMessageSerializer,
    TaskReassignSerializer,
    TaskRequestCreateSerializer,
    TaskRequestDecisionSerializer,
    TaskRequestSerializer,
    TaskReviewSerializer,
    TaskSerializer,
    TaskUpdateSerializer,
)


class TaskFilter(django_filters.FilterSet):
    status = django_filters.CharFilter(method="filter_status")
    due_from = django_filters.DateFilter(field_name="due_date", lookup_expr="date__gte")
    due_to = django_filters.DateFilter(field_name="due_date", lookup_expr="date__lte")
    completed_from = django_filters.DateFilter(field_name="completed_at", lookup_expr="date__gte")
    completed_to = django_filters.DateFilter(field_name="completed_at", lookup_expr="date__lte")
    employee = django_filters.NumberFilter(
        method="filter_employee", help_text="Who has the task, or had it before a reassignment."
    )
    department = django_filters.CharFilter(
        method="filter_department", help_text="Department id, or 'none'. Includes tasks reassigned away."
    )
    assigner = django_filters.CharFilter(method="filter_assigner", help_text="Name, @username or Employee ID.")
    assigned_from = django_filters.DateFilter(
        method="with_assigned", help_text="First assignment or reassignment; with `employee`: only those to them."
    )
    assigned_to_date = django_filters.DateFilter(method="with_assigned")
    created_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    mine = django_filters.BooleanFilter(method="filter_mine")
    team = django_filters.BooleanFilter(method="filter_team", help_text="Tasks of your direct reports.")
    assigned_by_me = django_filters.BooleanFilter(method="filter_assigned_by_me")

    class Meta:
        model = Task
        fields = ["priority", "assigned_to", "requires_response", "category", "complexity", "review_status"]

    def with_assigned(self, queryset, name, value):
        return queryset  # both ends belong to the same assignment: see filter_queryset

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        since, until = (self.form.cleaned_data.get(k) for k in ("assigned_from", "assigned_to_date"))
        if not since and not until:
            return queryset
        within = Q()
        if since:
            within &= Q(created_at__date__gte=since)
        if until:
            within &= Q(created_at__date__lte=until)
        moves = TaskReassignment.objects.filter(task=OuterRef("pk"))
        first, later = within, moves.filter(within)
        if employee := self.form.cleaned_data.get("employee"):
            earliest = moves.order_by("created_at", "pk").values("from_employee")[:1]
            holder = Coalesce(Subquery(earliest), F("assigned_to_id"), output_field=IntegerField())
            queryset = queryset.annotate(first_assignee=holder)
            first &= Q(first_assignee=employee)
            later = later.filter(to_employee=employee)
        return queryset.filter(first | Exists(later))

    def filter_employee(self, queryset, name, value):
        before = TaskReassignment.objects.filter(from_employee_id=value).values("task")
        return queryset.filter(Q(assigned_to_id=value) | Q(pk__in=before))

    def filter_department(self, queryset, name, value):
        if value != "none" and not value.isdecimal():
            raise ValidationError({"department": ["Enter a department id, or none."]})
        department = None if value == "none" else int(value)
        before = TaskReassignment.objects.filter(from_employee__department=department).values("task")
        return queryset.filter(Q(assigned_to__department=department) | Q(pk__in=before))

    def filter_assigner(self, queryset, name, value):
        for term in value.replace("@", " ").split():
            queryset = queryset.filter(
                Q(assigned_by__first_name__icontains=term)
                | Q(assigned_by__last_name__icontains=term)
                | Q(assigned_by__username__icontains=term)
                | Q(assigned_by__employee__employee_code__icontains=term)
            )
        return queryset

    def filter_status(self, queryset, name, value):
        now = CompanySettings.get_solo().now()
        open_q = Q(status__in=Task.OPEN_STATUSES)
        overdue_q = open_q & Q(due_date__lt=now)
        if value == Task.OVERDUE:
            return queryset.filter(overdue_q)
        if value == "OPEN":
            return queryset.filter(open_q)
        if value == "TO_VALIDATE":  # colleagues' finished tasks that this person may review
            user = self.request.user
            return queryset.filter(status=Task.Status.COMPLETED, needs_validation=True, review_status="").exclude(
                assigned_to__user=user
            ).exclude(assigned_by=user)
        paused = Q(status=Task.Status.IN_PROGRESS, timer_used=True, timer_running=False)
        if value == Task.PAUSED:
            return timing.with_timer(queryset).filter(paused)
        if value == Task.Status.IN_PROGRESS:
            return timing.with_timer(queryset).filter(status=value).exclude(paused)
        if value in Task.Status.values:
            return queryset.filter(status=value)
        raise ValidationError({"status": ["Unknown status."]})

    def filter_mine(self, queryset, name, value):
        user = self.request.user
        return queryset.filter(assigned_to__user=user) if value else queryset.exclude(assigned_to__user=user)

    def filter_team(self, queryset, name, value):
        return queryset.filter(assigned_to__manager__user=self.request.user) if value else queryset

    def filter_assigned_by_me(self, queryset, name, value):
        return queryset.filter(assigned_by=self.request.user) if value else queryset


LIST_PARAMS = {"page", "page_size", "search", "ordering", "format", "v"}  # v: the app's reload counter


class TaskViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Employees see the tasks assigned to them; managers also their direct reports' tasks
    (tasks.view_team); HR / Super Admin see all (tasks.view_all). Everybody also sees the tasks
    they assigned. Objects outside that scope return 404. Who may do what with a task is checked
    again in the services."""

    permission_classes = [HasPermission]
    required_permissions = {
        "list": (),
        "retrieve": (),
        "blocking": (),
        "start": (),
        "respond": (),
        "complete": (),
        "pause": (),
        "resume": (),
        "review": ("tasks.manage", "tasks.approve_team"),
        "history": (),
        "summary": ("tasks.view_all", "tasks.view_team"),
        "people": ("tasks.view_all", "tasks.view_team"),
        # Which task and to whom: services.reassign.
        "reassign": ("tasks.manage", "tasks.approve_team"),
        "create": ("tasks.assign", "tasks.manage"),
        "bulk": ("tasks.assign", "tasks.manage"),
        "assignees": ("tasks.assign", "tasks.manage"),
        # Which task: HR any, others only the ones they assigned (services.manageable_by).
        "update": ("tasks.assign", "tasks.manage"),
        "partial_update": ("tasks.assign", "tasks.manage"),
        "cancel": ("tasks.assign", "tasks.manage"),
        "remind": ("tasks.assign", "tasks.manage"),
        "lookup": ("tasks.manage",),
    }
    filterset_class = TaskFilter
    search_fields = ["title", "assigned_to__employee_code", "assigned_to__user__username",
                     "assigned_to__user__first_name", "assigned_to__user__last_name",
                     "assigned_by__employee__employee_code", "assigned_by__username",
                     "assigned_by__first_name", "assigned_by__last_name"]
    ordering_fields = ["created_at", "due_date", "priority", "status"]
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        qs = timing.with_timer(Task.objects.select_related(
            "assigned_to__user", "assigned_to__manager", "assigned_to__department",
            "assigned_by__employee__department", "category", "reviewed_by", "source_request",
        )).prefetch_related(
            "reassignments__from_employee__user", "reassignments__to_employee__user", "reassignments__reassigned_by"
        )
        if self.action == "retrieve":
            qs = qs.prefetch_related("responses__author")
        user = self.request.user
        if get_scope(user, "tasks") == SCOPE_ALL:
            return qs
        visible = Q(assigned_to__user=user) | Q(assigned_by=user)
        if get_scope(user, "tasks") == SCOPE_TEAM:
            visible |= Q(assigned_to__manager__user=user)
        return qs.filter(visible)

    def get_throttles(self):
        scope = {"assignees": "search", "people": "search"}.get(self.action)
        assigning = self.action in ("create", "bulk", "remind", "reassign")
        if assigning and not self.request.user.has_permission("tasks.manage"):
            scope = "task_assign"  # one colleague cannot flood another
        if scope:
            self.throttle_scope = scope
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_serializer_class(self):
        return TaskDetailSerializer if self.action == "retrieve" else TaskSerializer

    def filter_queryset(self, queryset):
        """A misspelt filter is an error: ignoring it would show every task as if it matched."""
        if self.action in ("list", "summary"):
            known = LIST_PARAMS | set(TaskFilter.base_filters) | ({"group"} if self.action == "summary" else set())
            unknown = set(self.request.query_params) - known
            if unknown:
                raise ValidationError({name: ["Unknown filter."] for name in sorted(unknown)})
        return super().filter_queryset(queryset)

    def _detail(self, task, **kwargs):
        task = self.get_queryset().prefetch_related("responses__author").get(pk=task.pk)
        return Response(TaskDetailSerializer(task, context=self.get_serializer_context()).data, **kwargs)

    def create(self, request, *args, **kwargs):
        ser = TaskCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        task = services.create(request, ser.validated_data)
        return self._detail(task, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """Assign 1-25 tasks to one employee in one transaction: all are saved, or none."""
        ser = TaskBulkCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        employee, tasks = services.create_many(request, ser.validated_data)
        saved = self.get_queryset().filter(pk__in=[task.pk for task in tasks]).order_by("pk")
        data = TaskSerializer(saved, many=True, context=self.get_serializer_context()).data
        return Response(
            {"employee": employee_ref(employee), "count": len(data), "tasks": data}, status=status.HTTP_201_CREATED
        )

    @action(detail=False, methods=["get"])
    def assignees(self, request):
        """Autocomplete for choosing who gets a task: name, Employee ID or department, company-wide.
        Identity fields only, at most 20 people."""
        # For a reassignment a manager chooses from their own team only (services.reassign checks it).
        team = "reassign" in request.query_params and not request.user.has_permission("tasks.manage")
        people = employee_search.search_assignees(request.user, request.query_params.get("q", ""), team_only=team)
        results = [
            {
                **employee_search.search_result(person),
                "can_require_response": services.can_require_response(request.user, person),
            }
            for person in people
        ]
        return Response({"count": len(results), "limit": employee_search.MAX_RESULTS, "results": results})

    @action(detail=False, methods=["get"])
    def people(self, request):
        """Autocomplete for whose task history to look at: also people who left. Managers find
        themselves and their direct reports."""
        people = employee_search.search_assignees(
            request.user, request.query_params.get("q", ""), for_history=True,
            team_only=get_scope(request.user, "tasks") != SCOPE_ALL,
        )
        results = [employee_search.search_result(person) for person in people]
        return Response({"count": len(results), "limit": employee_search.MAX_RESULTS, "results": results})

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Task counts per department or employee (who has the task now) for the same filters and
        the same visibility as the list."""
        group = request.query_params.get("group", "department")
        if group not in ("department", "employee"):
            raise ValidationError({"group": ["Use department or employee."]})
        tasks = self.filter_queryset(self.get_queryset()).order_by().prefetch_related(None)
        now = CompanySettings.get_solo().now()
        rows = {}
        for task in tasks:
            who = task.assigned_to
            key, label = (
                (who.pk, who.user.full_name) if group == "employee"
                else (who.department_id, who.department.name if who.department_id else None)
            )
            row = rows.setdefault(key, {
                "id": key, "name": label, "employee_code": who.employee_code if group == "employee" else None,
                "total": 0, "PENDING": 0, "IN_PROGRESS": 0, "PAUSED": 0, "COMPLETED": 0, "CANCELLED": 0, "OVERDUE": 0,
            })
            row["total"] += 1
            row[Task.PAUSED if task.is_paused else task.status] += 1
            row[Task.OVERDUE] += task.is_overdue(now)
        ordered = sorted(rows.values(), key=lambda row: (row["name"] is None, row["name"] or ""))
        return Response({"group": group, "results": ordered})

    @action(detail=True, methods=["post"])
    def reassign(self, request, pk=None):
        """Give the task to another employee: `reason` is required (rules: services.reassign)."""
        task = self.get_object()
        ser = TaskReassignSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        task = services.reassign(request, task, ser.validated_data)
        return self._detail(task)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """What happened to this task, by whom and when (from the audit log)."""
        return Response(task_history.of(request.user, self.get_object()))

    def update(self, request, *args, **kwargs):
        task = self.get_object()
        services.assert_can_manage(request.user, task)  # not allowed comes before "wrong field"
        ser = TaskUpdateSerializer(data=request.data, partial=kwargs.pop("partial", False))
        ser.is_valid(raise_exception=True)
        task = services.update(request, task, ser.validated_data)
        return self._detail(task)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        ser = TaskCancelSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return self._detail(services.cancel(request, self.get_object(), ser.validated_data.get("reason", "")))

    @action(detail=True, methods=["post"])
    def remind(self, request, pk=None):
        return self._detail(services.remind(request, self.get_object()))

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._detail(services.start(request, self.get_object()))

    @action(detail=True, methods=["post"])
    def respond(self, request, pk=None):
        ser = TaskMessageSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return self._detail(services.respond(request, self.get_object(), ser.validated_data["message"]))

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        ser = TaskCompleteSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return self._detail(services.complete(request, self.get_object(), ser.validated_data.get("message", "")))

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        return self._detail(services.pause(request, self.get_object()))

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._detail(services.resume(request, self.get_object()))

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        ser = TaskReviewSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        return self._detail(services.review(
            request, self.get_object(), data["outcome"], data.get("note", ""), data.get("complexity")
        ))

    @action(detail=False, methods=["get"])
    def blocking(self, request):
        """Tasks that currently stop the caller from checking out (see apps/tasks/rules.py)."""
        tasks = rules.blocking_tasks(request.user).select_related("assigned_to__user", "assigned_by")
        data = TaskSerializer(tasks.order_by("created_at"), many=True, context=self.get_serializer_context()).data
        return Response({"exempt": rules.is_exempt(request.user), "count": len(data), "results": data})

    @action(detail=False, methods=["get"])
    def lookup(self, request):
        """Confirm who an Employee ID or @username refers to before assigning (HR)."""
        employee, looked_up_by = services.resolve_assignee(
            request.query_params.get("employee_code"), request.query_params.get("username")
        )
        return Response(
            {
                "looked_up_by": looked_up_by,
                "employee": {
                    **employee_ref(employee),
                    "department": employee.department.name if employee.department_id else None,
                    "designation": employee.designation.name if employee.designation_id else None,
                    "is_self": employee.user_id == request.user.pk,
                },
            }
        )


class TaskCategoryViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet
):
    """Task categories. Never deleted (tasks keep them): switch a category off instead."""

    permission_classes = [HasPermission]
    required_permissions = {
        "list": (),
        "create": ("tasks.manage",),
        "update": ("tasks.manage",),
        "partial_update": ("tasks.manage",),
    }
    serializer_class = TaskCategorySerializer
    queryset = TaskCategory.objects.all()
    filterset_fields = ["is_active"]

    def perform_create(self, serializer):
        category = serializer.save()
        audit.record(self.request, "TASK_CATEGORY_CREATED", obj=category, metadata={"name": category.name})

    def perform_update(self, serializer):
        before = audit.snapshot(serializer.instance, ["name", "is_active"])
        category = serializer.save()
        audit.record(self.request, "TASK_CATEGORY_UPDATED", obj=category,
                     changes=audit.diff(before, audit.snapshot(category, ["name", "is_active"])))


class TaskRequestViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Employee-to-employee task requests.

    A request is not a task: until the target colleague's manager approves it, nothing is
    assigned and nothing can block a check-out. See apps/tasks/peer_requests.py for the rules.
    """

    permission_classes = [HasPermission]
    required_permissions = {
        "list": ("tasks.assign_peer", "tasks.approve_team", "tasks.manage", "tasks.view_all"),
        "retrieve": ("tasks.assign_peer", "tasks.approve_team", "tasks.manage", "tasks.view_all"),
        "create": ("tasks.assign_peer",),
        "approve": ("tasks.approve_team", "tasks.manage"),
        "reject": ("tasks.approve_team", "tasks.manage"),
        "cancel": ("tasks.assign_peer",),
    }
    serializer_class = TaskRequestSerializer
    filterset_fields = ["status", "priority", "requested_for"]
    ordering_fields = ["created_at", "due_date", "status"]

    def get_throttles(self):
        if getattr(self, "action", None) == "create":
            self.throttle_scope = "task_request"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_queryset(self):
        queryset = peer_requests.visible_to(self.request.user)
        role = self.request.query_params.get("role")
        if role == "made":
            queryset = queryset.filter(requested_by=self.request.user)
        elif role == "to_approve":
            # Exactly the requests this user is expected to decide (see peer_requests.can_decide).
            deciding = Q(requested_for__manager__user=self.request.user)
            if self.request.user.has_permission("tasks.manage"):
                deciding |= Q(requested_for__manager__isnull=True)
            queryset = queryset.filter(status=TaskAssignmentRequest.Status.PENDING).filter(deciding)
        return queryset

    def _detail(self, request_obj, **kwargs):
        request_obj = self.get_queryset().get(pk=request_obj.pk)
        return Response(TaskRequestSerializer(request_obj, context=self.get_serializer_context()).data, **kwargs)

    def create(self, request, *args, **kwargs):
        ser = TaskRequestCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return self._detail(peer_requests.create(request, ser.validated_data), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        request_obj = self.get_object()
        return self._detail(peer_requests.approve(request, request_obj, request.data.get("note", "")))

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        request_obj = self.get_object()
        ser = TaskRequestDecisionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return self._detail(peer_requests.reject(request, request_obj, ser.validated_data["reason"]))

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        request_obj = self.get_object()
        return self._detail(peer_requests.cancel(request, request_obj))
