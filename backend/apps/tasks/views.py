import django_filters
from django.db.models import Q
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.audit import services as audit
from apps.core.permissions import SCOPE_ALL, SCOPE_TEAM, HasPermission, get_scope
from apps.employees import search as employee_search
from apps.employees.serializers import employee_ref
from apps.organization.models import CompanySettings

from . import history as task_history
from . import peer_requests, rules, services
from .models import Task, TaskAssignmentRequest, TaskCategory
from .serializers import (
    TaskBulkCreateSerializer,
    TaskCancelSerializer,
    TaskCategorySerializer,
    TaskCompleteSerializer,
    TaskCreateSerializer,
    TaskDetailSerializer,
    TaskMessageSerializer,
    TaskRequestCreateSerializer,
    TaskRequestDecisionSerializer,
    TaskRequestSerializer,
    TaskReviewSerializer,
    TaskSerializer,
    TaskUpdateSerializer,
)


class TaskFilter(django_filters.FilterSet):
    status = django_filters.CharFilter(method="filter_status")
    due_from = django_filters.DateFilter(field_name="due_date", lookup_expr="gte")
    due_to = django_filters.DateFilter(field_name="due_date", lookup_expr="lte")
    created_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    mine = django_filters.BooleanFilter(method="filter_mine")
    team = django_filters.BooleanFilter(method="filter_team", help_text="Tasks of your direct reports.")
    assigned_by_me = django_filters.BooleanFilter(method="filter_assigned_by_me")

    class Meta:
        model = Task
        fields = ["priority", "assigned_to", "requires_response", "category", "complexity", "review_status"]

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
        if value in Task.Status.values:
            return queryset.filter(status=value)
        return queryset.none()

    def filter_mine(self, queryset, name, value):
        user = self.request.user
        return queryset.filter(assigned_to__user=user) if value else queryset.exclude(assigned_to__user=user)

    def filter_team(self, queryset, name, value):
        return queryset.filter(assigned_to__manager__user=self.request.user) if value else queryset

    def filter_assigned_by_me(self, queryset, name, value):
        return queryset.filter(assigned_by=self.request.user) if value else queryset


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
                     "assigned_to__user__first_name", "assigned_to__user__last_name"]
    ordering_fields = ["created_at", "due_date", "priority", "status"]
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        qs = Task.objects.select_related(
            "assigned_to__user", "assigned_to__manager", "assigned_to__department",
            "assigned_by__employee__department", "category", "reviewed_by", "source_request",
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
        scope = {"assignees": "search"}.get(self.action)
        if self.action in ("create", "bulk", "remind") and not self.request.user.has_permission("tasks.manage"):
            scope = "task_assign"  # one colleague cannot flood another
        if scope:
            self.throttle_scope = scope
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_serializer_class(self):
        return TaskDetailSerializer if self.action == "retrieve" else TaskSerializer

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
        people = employee_search.search_assignees(request.user, request.query_params.get("q", ""))
        results = [
            {
                **employee_search.search_result(person),
                "can_require_response": services.can_require_response(request.user, person),
            }
            for person in people
        ]
        return Response({"count": len(results), "limit": employee_search.MAX_RESULTS, "results": results})

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """What happened to this task, by whom and when (from the audit log)."""
        return Response(task_history.of(request.user, self.get_object()))

    def update(self, request, *args, **kwargs):
        task = self.get_object()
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
