"""The history of one task, read from the append-only audit log (nothing is stored twice)."""

from apps.audit.models import AuditLog

from .models import Task, TaskCategory
from .timing import sees_work_details

LABELS = {
    "TASK_CREATED": "Assigned",
    "TASK_REQUEST_APPROVED": "Assigned after manager approval",
    "TASK_UPDATED": "Edited",
    "TASK_REMINDER_SENT": "Reminder sent",
    "TASK_STARTED": "Started",
    "TASK_PAUSED": "Paused",
    "TASK_RESUMED": "Resumed",
    "TASK_RESPONDED": "Responded",
    "TASK_COMPLETED": "Completed",
    "TASK_CANCELLED": "Cancelled",
    "TASK_REVIEWED": "Quality reviewed",
}
# Part of the assignee's working time and review, so hidden from someone who only assigned the task.
WITH_CHANGES = {"TASK_UPDATED", "TASK_REVIEWED"}
TEAM_ONLY = {"TASK_PAUSED", "TASK_RESUMED", "TASK_REVIEWED"}


def of(viewer, task):
    entries = AuditLog.objects.filter(entity_type=Task._meta.label, entity_id=str(task.pk))
    source = getattr(task, "source_request", None)
    if source is not None:
        entries |= AuditLog.objects.filter(
            entity_type=source._meta.label, entity_id=str(source.pk), action="TASK_REQUEST_APPROVED"
        )
    details = sees_work_details(viewer, task)
    rows = [
        entry
        for entry in entries.select_related("actor").order_by("created_at", "id")
        if entry.action in LABELS and (details or entry.action not in TEAM_ONLY)
    ]
    category_ids = {pk for row in rows for pk in row.changes.get("category", []) if pk}
    categories = dict(TaskCategory.objects.filter(pk__in=category_ids).values_list("pk", "name"))
    return [
        {
            "id": row.pk,
            "action": row.action,
            "label": LABELS[row.action],
            "by": row.actor.full_name if row.actor else row.actor_email or None,
            "at": row.created_at,
            "changes": [
                {
                    "field": field,
                    "from": categories.get(old, old) if field == "category" else old,
                    "to": categories.get(new, new) if field == "category" else new,
                }
                for field, (old, new) in (row.changes.items() if row.action in WITH_CHANGES else ())
            ],
        }
        for row in rows
    ]
