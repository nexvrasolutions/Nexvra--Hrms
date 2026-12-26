from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("categories", views.BadgeCategoryViewSet, basename="badge-category")

PERSON = [("", views.SheetView), ("streak/", views.StreakView), ("day/", views.DayView),
          ("report/", views.ReportFileView)]

urlpatterns = [
    path("overview/", views.OverviewView.as_view(), name="performance-overview"),
    path("trends/", views.TrendsView.as_view(), name="performance-trends"),
    path("monthly/", views.MonthlyReportsView.as_view(), name="performance-monthly"),
    path("monthly/recalculate/", views.RecalculateView.as_view(), name="performance-recalculate"),
    *[path(f"me/{tail}", view.as_view(), name=f"performance-me-{i}") for i, (tail, view) in enumerate(PERSON)],
    *[path(f"employees/<int:pk>/{tail}", view.as_view(), name=f"performance-employee-{i}")
      for i, (tail, view) in enumerate(PERSON)],
    *router.urls,
]
