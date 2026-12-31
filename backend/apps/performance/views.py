import datetime

from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.core.permissions import HasPermission
from apps.organization.models import CompanySettings

from . import badges, exports, metrics, services
from .models import BadgeCategory
from .serializers import BadgeCategorySerializer, RecalculateSerializer

MONITOR = ("performance.view_team", "performance.view_all")
MAX_RANGE_DAYS = 366
GRANULARITIES = ("day", "week", "month")


def _int(request, name, low=1, high=2**31 - 1, default=None):
    raw = request.query_params.get(name)
    if raw in (None, ""):
        return default
    if not raw.isdecimal() or not low <= int(raw) <= high:
        raise ValidationError({name: ["Enter a valid number."]})
    return int(raw)


def _date(request, name):
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        raise ValidationError({name: ["Use YYYY-MM-DD."]}) from None


def _month(request):
    today = CompanySettings.get_solo().today()
    return (
        _int(request, "year", 2000, 2100, default=today.year),
        _int(request, "month", 1, 12, default=today.month),
    )


class PerformanceView(APIView):
    """Company / department screens: Super Admin, HR and managers (each within their scope)."""

    permission_classes = [HasPermission]
    required_permissions = {"get": MONITOR}

    def people(self):
        """The employees in the caller's scope that match the filters."""
        qs = services.visible_employees(self.request.user)
        for name, field in (("department", "department_id"), ("designation", "designation_id"), ("employee", "pk")):
            value = _int(self.request, name)
            if value is not None:
                qs = qs.filter(**{field: value})
        return qs


class OverviewView(PerformanceView):
    def get(self, request):
        start, end = _date(request, "date_from"), _date(request, "date_to")
        if start is None and end is None:
            start, end = metrics.month_bounds(*_month(request))
        elif start is None or end is None:
            raise ValidationError({"date_from": ["Give both dates, or a month and year."]})
        if end < start:
            raise ValidationError({"date_to": ["Must be on or after date_from."]})
        if (end - start).days >= MAX_RANGE_DAYS:
            raise ValidationError({"date_to": [f"Range is limited to {MAX_RANGE_DAYS} days."]})
        granularity = request.query_params.get("granularity") or "day"
        if granularity not in GRANULARITIES:
            raise ValidationError({"granularity": ["Use day, week or month."]})
        return Response(
            services.overview(self.people(), start, end, category=_int(request, "category"), granularity=granularity)
        )


class TrendsView(PerformanceView):
    def get(self, request):
        year, month = _month(request)
        return Response({"results": services.trends(self.people(), year, month, _int(request, "months", 2, 12, 6))})


class MonthlyReportsView(PerformanceView):
    """Every employee's report for a month, with department summaries; or a PDF / Excel file."""

    def get(self, request):
        year, month = _month(request)
        employee = _int(request, "employee")
        reports = services.month_reports(
            request.user, year, month,
            department=_int(request, "department"), designation=_int(request, "designation"), employee=employee,
        )
        kind = request.query_params.get("export")
        if kind:
            return _export(request, kind, year, month, reports, None)
        return Response({
            "year": year,
            "month": month,
            "finished": services.is_finished(year, month, CompanySettings.get_solo()),
            "departments": services.department_summary(reports),
            "results": reports,
        })


def _export(request, kind, year, month, reports, employee):
    if kind not in ("pdf", "xlsx"):
        raise ValidationError({"export": ["Use pdf or xlsx."]})
    if not reports:
        raise ValidationError({"month": ["There are no reports for this month and selection."]})
    name = f"performance_{year}-{month:02d}" + (f"_{employee.employee_code}" if employee else "")
    name = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in name)
    audit.record(request, "PERFORMANCE_REPORT_EXPORTED", obj=employee,
                 metadata={"year": year, "month": month, "format": kind, "employees": len(reports)})
    departments = services.department_summary(reports)
    if kind == "xlsx":
        detail = services.sheet(request.user, employee, year, month) if employee else None
        return exports.excel(reports, departments, name, detail)
    return exports.employee_pdf(reports[0], name) if employee else exports.company_pdf(reports, departments, name)


class RecalculateView(APIView):
    permission_classes = [HasPermission]
    required_permissions = {"post": ("performance.manage",)}

    def post(self, request):
        ser = RecalculateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        employee = None
        if data.get("employee"):
            employee = get_object_or_404(services.visible_employees(request.user), pk=data["employee"])
        return Response({"employees": services.recalculate(request, data["year"], data["month"], employee)})


class EmployeeView(APIView):
    """One person: within the caller's scope, always including themselves. Anyone else is 404."""

    permission_classes = [HasPermission]
    required_permissions = {"get": ()}

    def employee(self, pk):
        qs = services.visible_employees(self.request.user)
        return get_object_or_404(qs, user=self.request.user) if pk is None else get_object_or_404(qs, pk=pk)


class SheetView(EmployeeView):
    def get(self, request, pk=None):
        return Response(services.sheet(request.user, self.employee(pk), *_month(request)))


class StreakView(EmployeeView):
    """Attendance streak, month calendar and badges for the profile."""

    def get(self, request, pk=None):
        employee = self.employee(pk)
        return Response({
            "employee": employee.pk,
            "streak": services.streak_payload(employee, *_month(request)),
            "badges": [b for b in services.award_rows(employee) if b["revoked_at"] is None],
        })


class DayView(EmployeeView):
    def get(self, request, pk=None):
        day = _date(request, "date")
        if day is None:
            raise ValidationError({"date": ["Choose a date."]})
        return Response(services.day_detail(self.employee(pk), day))


class ReportFileView(EmployeeView):
    """One employee's monthly report as a file."""

    def get(self, request, pk=None):
        employee = self.employee(pk)
        year, month = _month(request)
        reports = services.month_reports(request.user, year, month, employee=employee.pk)
        return _export(request, request.query_params.get("export") or "pdf", year, month, reports, employee)


class BadgeCategoryViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet
):
    """Categories and their criteria. Changing them affects months closed (or recalculated)
    afterwards; earned badges keep the evidence they were awarded on."""

    permission_classes = [HasPermission]
    required_permissions = {
        "list": MONITOR,
        "create": ("performance.manage",),
        "update": ("performance.manage",),
        "partial_update": ("performance.manage",),
    }
    serializer_class = BadgeCategorySerializer
    queryset = BadgeCategory.objects.all()
    AUDITED = ["name", "description", "criteria", "is_active"]

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        response.data["metrics"] = [{"key": k, "label": v[0], "unit": v[1]} for k, v in badges.METRICS.items()]
        response.data["score_weights"] = metrics.SCORE_WEIGHTS
        return response

    def perform_create(self, serializer):
        category = serializer.save()
        audit.record(self.request, "BADGE_CATEGORY_CREATED", obj=category,
                     metadata={"name": category.name, "criteria": category.criteria})

    def perform_update(self, serializer):
        before = audit.snapshot(serializer.instance, self.AUDITED)
        category = serializer.save()
        audit.record(self.request, "BADGE_CATEGORY_UPDATED", obj=category,
                     changes=audit.diff(before, audit.snapshot(category, self.AUDITED)))


