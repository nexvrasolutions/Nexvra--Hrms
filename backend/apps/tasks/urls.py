from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("", views.TaskViewSet, basename="task")
router.register("categories", views.TaskCategoryViewSet, basename="task-category")
router.register("requests", views.TaskRequestViewSet, basename="task-request")

urlpatterns = router.urls
