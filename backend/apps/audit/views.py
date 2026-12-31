import django_filters
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.core.permissions import HasPermission
from apps.tasks.models import Task, TaskAssignmentRequest, TaskReassignment

from .models import AuditLog
from .serializers import AuditLogSerializer

TASK, REQUEST = Task._meta.label, TaskAssignmentRequest._meta.label


def _person(path, term):
    """Employee ID or name of the employee at `path`."""
    return (
        Q(**{f"{path}__employee_code__icontains": term})
        | Q(**{f"{path}__user__first_name__icontains": term})
        | Q(**{f"{path}__user__last_name__icontains": term})
    )


def _ids(queryset):
    """Audit entries keep the record id as text."""
    return queryset.annotate(as_text=Cast("pk", CharField())).values("as_text")


class AuditSearch(SearchFilter):
    """Every word must match the actor, the action, the entity type, or the task the entry is about
    (its title, or an employee who has or had it)."""

    def filter_queryset(self, request, queryset, view):
        for term in self.get_search_terms(request):
            earlier = TaskReassignment.objects.filter(_person("from_employee", term)).values("task")
            tasks = Task.objects.filter(Q(title__icontains=term) | _person("assigned_to", term) | Q(pk__in=earlier))
            requests = TaskAssignmentRequest.objects.filter(Q(title__icontains=term) | _person("requested_for", term))
            queryset = queryset.filter(
                Q(actor_email__icontains=term)
                | Q(actor__first_name__icontains=term)
                | Q(actor__last_name__icontains=term)
                | Q(action__icontains=term)
                | Q(entity_type__icontains=term)
                | Q(entity_type=TASK, entity_id__in=_ids(tasks))
                | Q(entity_type=REQUEST, entity_id__in=_ids(requests))
            )
        return queryset


class AuditLogFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    action = django_filters.CharFilter(lookup_expr="iexact")

    class Meta:
        model = AuditLog
        fields = ["actor", "action", "entity_type", "entity_id"]


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only by design: there is no API to change or delete audit records."""

    queryset = AuditLog.objects.select_related("actor")
    serializer_class = AuditLogSerializer
    permission_classes = [HasPermission]
    required_permissions = {"*": ("audit.view",)}
    filterset_class = AuditLogFilter
    filter_backends = [DjangoFilterBackend, AuditSearch, OrderingFilter]
    search_fields = ["actor_email"]  # shown in the API schema; AuditSearch decides

    def get_serializer(self, *args, **kwargs):
        logs = args[0] if args else []
        kwargs["context"] = {
            **self.get_serializer_context(), "subjects": _subjects(logs if kwargs.get("many") else [logs])
        }
        return super().get_serializer(*args, **kwargs)


def _subjects(logs):
    """{(entity type, id): the task as it is called now and who has it}, in one query per kind."""
    out = {}
    for label, model, person in ((TASK, Task, "assigned_to"), (REQUEST, TaskAssignmentRequest, "requested_for")):
        ids = {int(log.entity_id) for log in logs if log.entity_type == label and log.entity_id.isdecimal()}
        for obj in model.objects.filter(pk__in=ids).select_related(f"{person}__user") if ids else ():
            employee = getattr(obj, person)
            task_id = obj.pk if label == TASK else obj.task_id
            out[(label, str(obj.pk))] = {
                "title": obj.title,
                "employee": employee.user.full_name,
                "employee_code": employee.employee_code,
                "task_id": task_id,
            }
    return out
