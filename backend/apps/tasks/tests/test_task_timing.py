"""Recorded task time: real start / pause / resume / completion events, limited to working time."""

import datetime
from unittest import mock

import pytest

from apps.attendance.models import AttendanceRecord
from apps.audit.models import AuditLog
from apps.tasks import timing
from apps.tasks.models import Task, TaskCategory, TaskTimeEntry

pytestmark = pytest.mark.django_db
DAY = datetime.date(2025, 3, 3)


def at(hour, minute=0, day=DAY):
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)


def call(client, method, path, moment, data=None):
    with mock.patch("django.utils.timezone.now", return_value=moment):
        return getattr(client, method)(f"/api/{path}", data or {}, format="json")


@pytest.fixture
def task(org):
    with mock.patch("django.utils.timezone.now", return_value=at(8)):
        return Task.objects.create(title="Write report", assigned_to=org["alice"], assigned_by=org["hr"].user,
                                   requires_response=False)


def measured(task, moment):
    task.refresh_from_db()
    return timing.measure([task], moment)[task.pk]


def test_start_pause_resume_complete_adds_only_running_time(org, client_for, task):
    alice, url = client_for(org["alice"]), f"tasks/{task.pk}/"
    call(alice, "post", "attendance/check-in/", at(9))
    assert call(alice, "post", url + "start/", at(9, 30)).status_code == 200
    assert call(alice, "post", url + "pause/", at(10)).status_code == 200
    assert call(alice, "post", url + "pause/", at(10, 1)).status_code == 409
    assert call(alice, "post", url + "resume/", at(11)).status_code == 200
    assert call(alice, "post", url + "resume/", at(11, 1)).status_code == 409
    body = call(alice, "post", url + "complete/", at(12)).data
    assert body["work_time"] == {"status": "RECORDED", "seconds": 90 * 60, "started_at": at(9, 30), "running": False}
    assert list(AuditLog.objects.filter(entity_type="tasks.Task").order_by("id").values_list("action", flat=True)) == [
        "TASK_STARTED", "TASK_PAUSED", "TASK_RESUMED", "TASK_COMPLETED"]


def test_breaks_are_not_task_time(org, client_for, task):
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{task.pk}/start/", at(9))
    call(alice, "post", "attendance/breaks/start/", at(10))
    call(alice, "post", "attendance/breaks/end/", at(10, 30))
    assert call(alice, "post", f"tasks/{task.pk}/complete/", at(12)).data["work_time"]["seconds"] == 150 * 60


def test_check_out_stops_the_timer_and_signing_out_does_not_check_out(org, client_for, task):
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{task.pk}/start/", at(9))
    assert call(alice, "post", "auth/logout/", at(11)).status_code in (200, 204)
    assert AttendanceRecord.objects.get().check_out is None
    assert TaskTimeEntry.objects.get().ended_at is None
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-out/", at(17))
    entry = TaskTimeEntry.objects.get()
    assert (entry.ended_at, entry.end_reason) == (at(17), "CHECKOUT")
    refused = call(alice, "post", f"tasks/{task.pk}/resume/", at(18))
    assert refused.status_code == 409 and "Check in first" in str(refused.data)


def test_overtime_counts_as_working_time(org, client_for, task, configure):
    configure(overtime_requires_approval=False)
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{task.pk}/start/", at(16))
    call(alice, "post", "attendance/check-out/", at(17))
    call(alice, "post", "attendance/overtime/request/", at(18), {
        "task_ids": [], "use_other_reason": True, "other_reason": "Production incident follow-up work",
        "work_description": "Fix the production incident.", "declaration_confirmed": True})
    assert call(alice, "post", f"tasks/{task.pk}/resume/", at(18)).status_code == 200
    call(alice, "post", "attendance/overtime/end/", at(19))
    assert TaskTimeEntry.objects.filter(ended_at__isnull=True).count() == 0
    assert measured(task, at(20))["seconds"] == 2 * 3600


def test_started_without_being_checked_in_records_no_time(org, client_for, task):
    alice = client_for(org["alice"])
    assert call(alice, "post", f"tasks/{task.pk}/start/", at(9)).data["status"] == "IN_PROGRESS"
    body = call(alice, "post", f"tasks/{task.pk}/complete/", at(12)).data
    assert body["work_time"] == {"status": "UNAVAILABLE", "seconds": None, "started_at": None, "running": False}


def test_historical_tasks_are_unavailable_or_partial_never_invented(org, client_for):
    alice = client_for(org["alice"])
    old = Task.objects.create(title="Old", assigned_to=org["alice"], status="COMPLETED", acknowledged_at=at(9),
                              completed_at=at(12))
    assert measured(old, at(13))["status"] == "UNAVAILABLE"
    running = Task.objects.create(title="Old open", assigned_to=org["alice"], status="IN_PROGRESS",
                                  acknowledged_at=at(8), requires_response=False)
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{running.pk}/resume/", at(10))
    body = call(alice, "post", f"tasks/{running.pk}/complete/", at(11)).data["work_time"]
    assert (body["status"], body["seconds"], body["started_at"]) == ("PARTIAL", 3600, None)


def test_a_forgotten_check_out_waits_for_the_correction(org, client_for, task):
    alice, tuesday = client_for(org["alice"]), DAY + datetime.timedelta(days=1)
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{task.pk}/start/", at(16))
    with mock.patch("django.utils.timezone.now", return_value=at(8, day=tuesday)):
        assert timing.close_stale() == 1 and timing.close_stale() == 0
    assert TaskTimeEntry.objects.get().ended_at == at(23, 59)
    m = measured(task, at(8, day=tuesday))
    assert (m["status"], m["seconds"]) == ("PARTIAL", 0)
    pk = AttendanceRecord.objects.get().pk
    call(client_for(org["hr"]), "patch", f"attendance/{pk}/", at(9, day=tuesday), {"check_out": at(18).isoformat()})
    m = measured(task, at(9, day=tuesday))
    assert (m["status"], m["seconds"]) == ("RECORDED", 2 * 3600)


def test_correcting_an_earlier_day_does_not_stop_todays_timer(org, client_for, task):
    alice, tuesday = client_for(org["alice"]), DAY + datetime.timedelta(days=1)
    call(alice, "post", "attendance/check-in/", at(9))
    monday = AttendanceRecord.objects.get().pk
    call(alice, "post", "attendance/check-in/", at(9, day=tuesday))
    call(alice, "post", f"tasks/{task.pk}/start/", at(9, day=tuesday))
    call(client_for(org["hr"]), "patch", f"attendance/{monday}/", at(10, day=tuesday),
         {"check_out": at(18).isoformat()})
    assert TaskTimeEntry.objects.get().ended_at is None


def test_only_the_assignee_controls_the_timer(org, client_for, task):
    for who, status in (("bob", 404), ("manager", 403), ("hr", 403)):
        for action in ("pause", "resume"):
            assert call(client_for(org[who]), "post", f"tasks/{task.pk}/{action}/", at(9)).status_code == status


def test_review_rules(org, client_for, task):
    url = f"tasks/{task.pk}/review/"
    ok = {"outcome": "APPROVED", "note": "Good work"}
    assert call(client_for(org["hr"]), "post", url, at(9), ok).status_code == 409  # not completed
    call(client_for(org["alice"]), "post", f"tasks/{task.pk}/complete/", at(10))
    assert call(client_for(org["alice"]), "post", url, at(11), ok).status_code == 403
    assert call(client_for(org["other_manager"]), "post", url, at(11), ok).status_code == 404
    assert call(client_for(org["manager"]), "post", url, at(11), {"outcome": "GREAT"}).status_code == 400
    res = call(client_for(org["manager"]), "post", url, at(11), ok)
    assert res.status_code == 200 and res.data["review_status"] == "APPROVED"
    call(client_for(org["hr"]), "post", url, at(12), {"outcome": "NEEDS_IMPROVEMENT"})
    logs = AuditLog.objects.filter(action="TASK_REVIEWED").order_by("id")
    assert [log.changes["review_status"] for log in logs] == [["", "APPROVED"], ["APPROVED", "NEEDS_IMPROVEMENT"]]


def test_nobody_reviews_their_own_task_even_hr(org, client_for):
    mine = Task.objects.create(title="HR work", assigned_to=org["hr"], status="COMPLETED", completed_at=at(9))
    assert call(client_for(org["hr"]), "post", f"tasks/{mine.pk}/review/", at(10),
                {"outcome": "APPROVED"}).status_code == 403


def test_categories_are_managed_by_task_managers(org, client_for):
    hr, alice = client_for(org["hr"]), client_for(org["alice"])
    assert alice.post("/api/tasks/categories/", {"name": "Support"}, format="json").status_code == 403
    res = hr.post("/api/tasks/categories/", {"name": "Support"}, format="json")
    assert res.status_code == 201
    assert hr.post("/api/tasks/categories/", {"name": "support "}, format="json").status_code == 400
    assert alice.get("/api/tasks/categories/").data["count"] == 1
    task = hr.post("/api/tasks/", {"employee_code": org["alice"].employee_code, "title": "Call back",
                                   "category": res.data["id"], "complexity": "HIGH"}, format="json")
    assert task.status_code == 201, task.data
    assert (task.data["category"]["name"], task.data["complexity"]) == ("Support", "HIGH")
    hr.patch(f"/api/tasks/categories/{res.data['id']}/", {"is_active": False}, format="json")
    assert hr.post("/api/tasks/", {"employee_code": org["alice"].employee_code, "title": "x",
                                   "category": res.data["id"]}, format="json").status_code == 400
    assert TaskCategory.objects.get().tasks.count() == 1
