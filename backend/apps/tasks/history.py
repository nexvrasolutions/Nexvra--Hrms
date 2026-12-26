"""The history of one task, read from the append-only audit log (nothing is stored twice)."""

from django.utils.dateparse import parse_datetime

from apps.audit.models import AuditLog
from apps.employees.models import Employee

from .models import Task, TaskCategory
from .timing import sees_person, sees_work_details

LABELS = {
    "TASK_CREATED": "Assigned",
    "TASK_REQUEST_APPROVED": "Assigned after manager approval",
    "TASK_UPDATED": "Edited",
    "TASK_REASSIGNED": "Reassigned",
    "TASK_REMINDER_SENT": "Reminder sent",
    "TASK_STARTED": "Started",
    "TASK_PAUSED": "Paused",
    "TASK_AUTO_PAUSED": "Paused automatically",
    "TASK_RESUMED": "Resumed",
    "TASK_RESPONDED": "Responded",
    "TASK_COMPLETED": "Completed",
    "TASK_CANCELLED": "Cancelled",
    "TASK_REVIEWED": "Quality reviewed",
}
WITH_CHANGES = {"TASK_UPDATED", "TASK_REVIEWED", "TASK_REASSIGNED", "TASK_RESPONDED", "TASK_COMPLETED"}
# Somebody's working time: only for people who may see that person's work details.
WORKING_TIME = {"TASK_PAUSED", "TASK_RESUMED", "TASK_AUTO_PAUSED"}
STOPPED = {"CHECKOUT": "Checked out, or overtime ended", "DAY_END": "End of the day (no check-out)"}


def _note(row):
    """What the entry needs besides its changes, in words."""
    if row.action == "TASK_AUTO_PAUSED":
        return STOPPED.get(row.metadata.get("reason"), "")
    if row.action in ("TASK_REASSIGNED", "TASK_CANCELLED"):
        return row.metadata.get("reason", "")
    if row.action == "TASK_RESPONDED" and "status" in row.changes:
        return "Answered without pressing Start: no timer was started"
    if row.action == "TASK_COMPLETED" and row.changes.get("status", [""])[0] == Task.Status.PENDING:
        return "Completed without pressing Start: no work time was recorded"
    return ""


def of(viewer, task):
    entries = AuditLog.objects.filter(entity_type=Task._meta.label, entity_id=str(task.pk))
    source = getattr(task, "source_request", None)
    if source is not None:
        entries |= AuditLog.objects.filter(
            entity_type=source._meta.label, entity_id=str(source.pk), action="TASK_REQUEST_APPROVED"
        )
    rows = [e for e in entries.select_related("actor").order_by("created_at", "id") if e.action in LABELS]

    # The person whose working time an entry shows: named in the entry, otherwise who did it.
    people = Employee.objects.select_related("manager")
    by_id = people.in_bulk({r.metadata.get("employee") for r in rows if r.metadata.get("employee")})
    by_user = {e.user_id: e for e in people.filter(user__in={r.actor_id for r in rows if r.action in WORKING_TIME})}
    details = sees_work_details(viewer, task)

    def allowed(row):
        if row.action in WORKING_TIME:
            person = by_id.get(row.metadata.get("employee")) or by_user.get(row.actor_id)
            return sees_person(viewer, person) if person else details
        return details or row.action != "TASK_REVIEWED"

    rows = [row for row in rows if allowed(row)]
    category_ids = {pk for row in rows for pk in row.changes.get("category", []) if pk}
    categories = dict(TaskCategory.objects.filter(pk__in=category_ids).values_list("pk", "name"))
    out = [
        {
            "id": row.pk,
            "action": row.action,
            "label": LABELS[row.action],
            "by": row.actor.full_name if row.actor else row.actor_email or None,
            # An automatic stop can be written down later than it happened.
            "at": parse_datetime(row.metadata["stopped_at"]) if "stopped_at" in row.metadata else row.created_at,
            "note": _note(row),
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
    return sorted(out, key=lambda entry: entry["at"])
