from django.http import Http404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.accounts import services as account_services
from apps.audit import services as audit
from apps.core.files import IMAGE_EXTENSIONS, private_file_response, validate_upload
from apps.core.permissions import HasPermission, scope_queryset

from . import search as colleague_search
from . import services
from .models import Employee
from .serializers import (
    EmployeeSelfUpdateSerializer,
    EmployeeSerializer,
    EmployeeWriteSerializer,
    PhotoUploadSerializer,
)

# Avatars are requested with ?v=<photo_version>, so a long private cache is safe.
PHOTO_CACHE_SECONDS = 60 * 60 * 24


class EmployeeViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Employees are never hard-deleted; set employment_status=EXITED instead."""

    permission_classes = [HasPermission]
    required_permissions = {
        "list": (),
        "retrieve": (),
        "me": (),
        "photo": (),
        # Autocomplete is available to anyone who may see colleagues (own department only).
        "search": ("employees.view_department", "employees.view_team", "employees.view_all"),
        "create": ("employees.manage",),
        "update": ("employees.manage",),
        "partial_update": ("employees.manage",),
    }
    filterset_fields = ["department", "designation", "employment_status", "employment_type", "manager"]
    search_fields = ["employee_code", "user__username", "user__first_name", "user__last_name", "user__email"]
    ordering_fields = ["employee_code", "joining_date", "user__first_name"]

    def get_throttles(self):
        # The autocomplete is typed into, so it gets its own rate limit (THROTTLE_SEARCH).
        if getattr(self, "action", None) == "search":
            self.throttle_scope = "search"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_queryset(self):
        qs = Employee.objects.select_related(
            "user__role", "department", "designation", "manager__user"
        )
        return scope_queryset(qs, self.request.user, "employees", employee_path="")

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return EmployeeWriteSerializer
        return EmployeeSerializer

    def _read(self, employee, **kwargs):
        return Response(EmployeeSerializer(employee, context=self.get_serializer_context()).data, **kwargs)

    def create(self, request, *args, **kwargs):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        employee = services.create_employee(request, ser.validated_data)
        return self._read(employee, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        employee = self.get_object()
        ser = self.get_serializer(employee, data=request.data, partial=kwargs.pop("partial", False))
        ser.is_valid(raise_exception=True)
        employee = services.update_employee(request, employee, ser.validated_data)
        return self._read(employee)

    def _own_employee(self, request):
        employee = (
            Employee.objects.select_related("user__role", "department", "designation", "manager__user")
            .filter(user=request.user)
            .first()
        )
        if employee is None:
            raise Http404
        return employee

    @action(detail=False, methods=["get"])
    def search(self, request):
        """Colleague autocomplete for the caller's own department.

        The department comes from the caller's employee record, never from the request: sending
        ?department=<other> has no effect. Results are capped (20) and carry only identity
        fields. Someone without a department simply gets no suggestions.
        """
        query = request.query_params.get("q", "")
        try:
            colleagues = colleague_search.search_colleagues(request.user, query)
            results = [colleague_search.search_result(employee) for employee in colleagues]
        except colleague_search.NoDepartment:
            results = []
        return Response({"count": len(results), "limit": colleague_search.MAX_RESULTS, "results": results})

    @action(detail=False, methods=["get", "patch"])
    def me(self, request):
        employee = self._own_employee(request)
        if request.method == "PATCH":
            ser = EmployeeSelfUpdateSerializer(employee, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            employee = services.self_update(request, employee, ser.validated_data)
        return self._read(employee)

    def _photo_owner(self, pk):
        """Profile photos are shown to every signed-in colleague (messages, groups, directory), unlike
        the rest of the employee record, which stays scoped. Former employees' photos remain visible
        only to those who can see their record."""
        try:
            return self.get_object()
        except Http404:
            if not str(pk).isdigit():
                raise
            employee = Employee.objects.exclude(employment_status=Employee.Status.EXITED).filter(pk=int(pk)).first()
            if employee is None:
                raise
            return employee

    @action(detail=True, methods=["get", "post", "delete"], parser_classes=[MultiPartParser, FormParser])
    def photo(self, request, pk=None):
        if request.method == "GET":
            employee = self._photo_owner(pk)
            if not employee.photo:
                raise Http404
            content_type = "image/png" if employee.photo.name.lower().endswith(".png") else "image/jpeg"
            name = f"{employee.employee_code}-photo"
            return private_file_response(
                employee.photo, name, content_type, inline=True, cache_seconds=PHOTO_CACHE_SECONDS
            )
        employee = self.get_object()

        # Changing a photo: the employee themselves, or HR who outranks them.
        if employee.user_id != request.user.pk:
            if not request.user.has_permission("employees.manage"):
                self.permission_denied(request)
            account_services.assert_can_manage_user(request.user, employee.user)

        if request.method == "DELETE":
            if employee.photo:
                employee.photo.delete(save=False)
                employee.photo = ""
                employee.save(update_fields=["photo", "updated_at"])
                audit.record(request, "EMPLOYEE_PHOTO_REMOVED", obj=employee)
            return Response(status=status.HTTP_204_NO_CONTENT)

        ser = PhotoUploadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        upload = ser.validated_data["photo"]
        validate_upload(upload, IMAGE_EXTENSIONS)
        if employee.photo:
            employee.photo.delete(save=False)
        employee.photo.save(upload.name, upload, save=False)
        employee.save(update_fields=["photo", "updated_at"])
        audit.record(request, "EMPLOYEE_PHOTO_UPDATED", obj=employee)
        return Response({"has_photo": True, "photo_version": employee.photo_version})
