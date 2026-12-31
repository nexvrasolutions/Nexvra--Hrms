"""Tasks from colleagues must not raise (or lower) anybody's performance without an independent review."""

import datetime

import pytest
from django.utils import timezone

from apps.accounts.rbac import HR_ADMIN
from apps.attendance.models import AttendanceRecord
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.organization.models import CompanySettings
from apps.performance import metrics, services
from apps.tasks.models import Task, TaskAssignmentRequest, TaskCategory
from apps.tasks.services import is_official

pytestmark = pytest.mark.django_db
OK = {"outcome": "APPROVED", "complexity": "MEDIUM"}


@pytest.fixture(autouse=True)
def _rules(configure, db):
    configure(working_days=[0, 1, 2, 3, 4, 5, 6], work_start_time=datetime.time(0), late_grace_minutes=1439)


def finished(client_for, giver, receiver, **extra):
    """`giver` assigns a task through the API and `receiver` completes it."""
    due = (timezone.now() + datetime.timedelta(days=2)).isoformat()
    body = {"employee_id": receiver.pk, "title": f"Task {Task.objects.count()}", "due_date": due, **extra}
    res = client_for(giver).post("/api/tasks/", body, format="json")
    assert res.status_code == 201, res.data
    done = client_for(receiver).post(f"/api/tasks/{res.data['id']}/complete/", {"message": "Done"}, format="json")
    assert done.status_code == 200, done.data
    return Task.objects.get(pk=res.data["id"])


def review(client, task, **body):
    return client.post(f"/api/tasks/{task.pk}/review/", {**OK, **body}, format="json")


def figures(emp):
    cs = CompanySettings.get_solo()
    AttendanceRecord.objects.get_or_create(employee=emp, date=cs.today(), defaults={"check_in": timezone.now()})
    return metrics.collect([emp], *metrics.month_bounds(cs.today().year, cs.today().month), cs)[emp.pk]["figures"]


RATES = ("completion_rate", "on_time_rate", "quality_rate", "score")


def test_a_colleagues_task_earns_nothing_until_it_is_approved(org, client_for):
    alice, category = org["alice"], TaskCategory.objects.create(name="Support")
    task = finished(client_for, org["carol"], alice, complexity="HIGH", category=category.pk)
    f = figures(alice)
    assert (f["tasks_completed"], f["tasks_counted"], f["tasks_awaiting_validation"]) == (1, 0, 1)
    assert all(f[k] is None for k in RATES)
    assert (f["complex_tasks_completed"], f["specialist_tasks"]) == (0, None)
    # The manager was asked, and approves it as a small task: that is what counts.
    note = Notification.objects.get(recipient=org["manager"].user, type="TASK_COMPLETED")
    assert note.title.startswith("Quality review needed")
    assert review(client_for(org["manager"]), task, complexity="LOW").status_code == 200
    f = figures(alice)
    assert (f["tasks_counted"], f["tasks_awaiting_validation"], f["complex_tasks_completed"]) == (1, 0, 0)
    assert all(f[k] == 100 for k in RATES)


def test_poor_work_for_a_colleague_counts_only_against_quality(org, client_for):
    task = finished(client_for, org["carol"], org["alice"])
    assert review(client_for(org["manager"]), task, outcome="NEEDS_IMPROVEMENT").status_code == 200
    f = figures(org["alice"])
    assert (f["quality_rate"], f["completion_rate"], f["on_time_rate"], f["tasks_counted"]) == (0, None, None, 0)


def test_a_colleague_cannot_lower_a_score_with_a_task_nobody_does(org, client_for):
    alice = org["alice"]
    finished(client_for, org["manager"], alice)
    before = figures(alice)
    late = Task.objects.create(title="x", assigned_by=org["carol"].user, assigned_to=alice, needs_validation=True,
                               due_date=timezone.now() - datetime.timedelta(minutes=5))
    after = figures(alice)
    assert after["tasks_overdue"] == 1 and all(before[k] == after[k] for k in RATES)
    Task.objects.filter(pk=late.pk).update(needs_validation=False)
    assert figures(alice)["completion_rate"] == 50


def test_two_people_exchanging_tasks_gain_nothing(org, client_for):
    """Reciprocal tasks: no points on their own, no review by each other, and a visible warning."""
    alice, carol = org["alice"], org["carol"]
    for _ in range(5):
        finished(client_for, alice, carol, complexity="HIGH")
        task = finished(client_for, carol, alice, complexity="HIGH")
    for person in (alice, carol):
        f = figures(person)
        assert (f["tasks_completed"], f["tasks_counted"], f["score"]) == (5, 0, None)
        report = services.build_month([person], CompanySettings.get_solo().today().year,
                                      CompanySettings.get_solo().today().month)[person.pk]
        assert "top-performer" not in {b["code"] for b in report["badges"]}
    assert review(client_for(alice), task).status_code == 403
    assert review(client_for(carol), task).status_code == 403
    manager = client_for(org["manager"])
    assert manager.get(f"/api/tasks/{task.pk}/").data["exchanged_tasks"] == 5
    assert client_for(alice).get(f"/api/tasks/{task.pk}/").data["exchanged_tasks"] is None
    refused = review(manager, task)
    assert refused.status_code == 400 and "note" in refused.data["error"]["fields"]
    assert review(manager, task, note="Checked the file").status_code == 200
    log = AuditLog.objects.get(action="TASK_REVIEWED")
    assert log.metadata == {"needs_validation": True, "exchanged_tasks": 5}
    assert log.changes["complexity"] == ["HIGH", "MEDIUM"]


def test_the_reviewer_must_set_the_complexity(org, client_for):
    task = finished(client_for, org["carol"], org["alice"], complexity="HIGH")
    res = client_for(org["manager"]).post(f"/api/tasks/{task.pk}/review/", {"outcome": "APPROVED"}, format="json")
    assert res.status_code == 400 and "complexity" in res.data["error"]["fields"]
    task.refresh_from_db()
    assert (task.review_status, task.complexity) == ("", "HIGH")


def test_who_gives_work_officially(org, make_employee):
    hr2, manager = make_employee(role=HR_ADMIN), org["manager"]
    boss = make_employee(role="MANAGER")
    type(org["hr"]).objects.filter(pk=org["hr"].pk).update(manager=boss)
    hr = type(boss).objects.select_related("manager", "user").get(pk=org["hr"].pk)
    official = {
        (manager, org["alice"]): True, (hr, org["alice"]): True, (org["super_admin"], hr): True, (boss, hr): True,
        (org["alice"], org["bob"]): False, (org["alice"], manager): False, (manager, org["carol"]): False,
        (hr, hr2): False, (hr2, hr): False, (hr, org["super_admin"]): False,
        (hr, boss): False,  # HR and their own manager would otherwise score each other
    }
    for (giver, receiver), expected in official.items():
        assert is_official(giver.user, receiver) is expected, (giver.pk, receiver.pk)


def test_hr_colleagues_need_a_third_person(org, client_for, make_employee):
    hr2 = make_employee(role=HR_ADMIN)
    task = finished(client_for, org["hr"], hr2)
    assert client_for(org["hr"]).get(f"/api/tasks/{task.pk}/").data["can_review"] is False
    assert review(client_for(org["hr"]), task).status_code == 403
    assert review(client_for(hr2), task).status_code == 403
    assert review(client_for(org["super_admin"]), task).status_code == 200


def test_an_approved_request_still_needs_a_quality_review(org, client_for):
    body = {"employee_id": org["bob"].pk, "title": "Help me"}
    res = client_for(org["alice"]).post("/api/tasks/requests/", body, format="json")
    assert res.status_code == 201, res.data
    client_for(org["manager"]).post(f"/api/tasks/requests/{res.data['id']}/approve/", {}, format="json")
    task = TaskAssignmentRequest.objects.get().task
    assert task.needs_validation
    client_for(org["bob"]).post(f"/api/tasks/{task.pk}/complete/", {"message": "Done"}, format="json")
    assert figures(org["bob"])["tasks_counted"] == 0
    assert review(client_for(org["manager"]), task).status_code == 200
    assert figures(org["bob"])["tasks_counted"] == 1


def test_waiting_reviews_are_listed_for_the_right_people(org, client_for):
    first = finished(client_for, org["carol"], org["alice"])
    finished(client_for, org["manager"], org["alice"])  # official
    own = finished(client_for, org["manager"], org["carol"])  # not this manager's to review
    waiting = lambda who: {t["id"] for t in  # noqa: E731
                           client_for(org[who]).get("/api/tasks/", {"status": "TO_VALIDATE"}).data["results"]}
    assert waiting("manager") == {first.pk}
    assert waiting("hr") == {first.pk, own.pk}
    assert waiting("alice") == set()


def test_history_shows_who_assigned_and_who_reviewed(org, client_for):
    task = finished(client_for, org["carol"], org["alice"], complexity="HIGH")
    created = AuditLog.objects.get(action="TASK_CREATED")
    assert created.metadata["needs_validation"] is True and created.actor == org["carol"].user
    review(client_for(org["manager"]), task, complexity="LOW")
    # A later change of role does not change what the task is.
    type(org["carol"].user).objects.filter(pk=org["carol"].user_id).update(role=org["hr"].user.role)
    task.refresh_from_db()
    assert task.needs_validation
    rows = client_for(org["alice"]).get(f"/api/tasks/{task.pk}/history/").data
    assert rows[0]["by"] == org["carol"].user.full_name
    last = {c["field"]: (c["from"], c["to"]) for c in rows[-1]["changes"]}
    assert last["complexity"] == ("HIGH", "LOW") and last["review_status"] == ("", "APPROVED")
