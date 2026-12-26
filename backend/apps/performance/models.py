"""Performance badges and monthly reports.

Attendance, overtime, leave and tasks stay the source of truth: everything here is calculated
from them (metrics.py). Only the results that must not change silently are stored: a finished
month's report and the badges awarded for it."""

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import TimeStampedModel


class BadgeCategory(TimeStampedModel):
    """A performance category. `criteria` is a list of {"metric", "op": "min"|"max", "value"};
    an employee earns the badge for a month when every criterion is met. A metric without data
    never meets a criterion, so nothing is awarded on a guess."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=300, blank=True)
    criteria = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        verbose_name_plural = "badge categories"

    def __str__(self):
        return self.name


class MonthlyReport(TimeStampedModel):
    """Snapshot of one employee's finished month."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="monthly_reports")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)])
    department = models.ForeignKey(
        "organization.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="The employee's department when the report was made.",
    )
    designation = models.ForeignKey(
        "organization.Designation", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    score = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    data = models.JSONField(encoder=DjangoJSONEncoder)
    generated_at = models.DateTimeField()
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="Empty = generated automatically at the end of the month.",
    )

    class Meta:
        ordering = ["-year", "-month", "employee_id"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "year", "month"], name="monthly_report_unique"),
        ]
        indexes = [models.Index(fields=["year", "month"])]

    def __str__(self):
        return f"{self.employee_id} {self.year}-{self.month:02d}"


class BadgeAward(models.Model):
    """History of earned badges. An award that a recalculated report no longer supports is
    marked revoked, never deleted."""

    employee = models.ForeignKey("employees.Employee", on_delete=models.CASCADE, related_name="badge_awards")
    category = models.ForeignKey(BadgeCategory, on_delete=models.PROTECT, related_name="awards")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    evidence = models.JSONField(default=list, help_text="The criteria and measured values at the time.")
    awarded_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-year", "-month", "category_id"]
        constraints = [
            models.UniqueConstraint(fields=["employee", "category", "year", "month"], name="badge_award_unique"),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.category_id} {self.year}-{self.month:02d}"
