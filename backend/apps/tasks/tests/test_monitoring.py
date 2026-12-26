"""Paused status, automatic stops, work periods, filters, reassignment and the department summary."""

import datetime
from unittest import mock

import pytest

from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.organization.models import Department
from apps.performance import metrics
from apps.tasks import timing
from apps.tasks.models import Task, TaskReassignment, TaskResponse, TaskTimeEntry

pytestmark = pytest.mark.django_db
DAY = datetime.date(2025, 3, 3)
TUESDAY = DAY + datetime.timedelta(days=1)


def at(hour, minute=0, day=DAY):
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)


def call(client, method, path, moment, data=None):
    with mock.patch("django.utils.timezone.now", return_value=moment):
        return getattr(client, method)(f"/api/{path}", data or {}, format="json")


@pytest.fixture
def make_task(org):
    def _make(who="alice", by="hr", title="Write report", **extra):
        with mock.patch("django.utils.timezone.now", return_value=at(8)):
            extra.setdefault("requires_response", False)
            return Task.objects.create(title=title, assigned_to=org[who], assigned_by=org[by].user, **extra)

    return _make


@pytest.fixture
def worked(org, client_for, make_task):
    """Alice worked 09:00-10:00 (paused) and 11:00-now on the task."""
    task, alice = make_task(), client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", f"tasks/{task.pk}/start/", at(9))
    call(alice, "post", f"tasks/{task.pk}/pause/", at(10))
    call(alice, "post", f"tasks/{task.pk}/resume/", at(11))
    return task


def reassign(client, task, to, moment=None, **extra):
    body = {"employee_id": to.pk, "reason": "Alice is on another project", **extra}
    return call(client, "post", f"tasks/{task.pk}/reassign/", moment or at(12), body)


def history(client, task, moment=None):
    return call(client, "get", f"tasks/{task.pk}/history/", moment or at(20)).data


def ids(client, moment=None, **query):
    res = call(client, "get", "tasks/", moment or at(20), query)
    assert res.status_code == 200, res.data
    return {row["id"] for row in res.data["results"]}


# --- Paused, automatic stops, work periods -----------------------------------------------------


def test_paused_is_shown_and_can_be_filtered(org, client_for, make_task, worked):
    alice, hr = client_for(org["alice"]), client_for(org["hr"])
    legacy = make_task("bob", status="IN_PROGRESS", acknowledged_at=at(8))  # older task without timer data
    show = lambda pk: call(hr, "get", f"tasks/{pk}/", at(13)).data["display_status"]  # noqa: E731
    assert show(worked.pk) == "IN_PROGRESS"
    call(alice, "post", f"tasks/{worked.pk}/pause/", at(12))
    assert (show(worked.pk), show(legacy.pk)) == ("PAUSED", "IN_PROGRESS")
    assert (ids(hr, status="PAUSED"), ids(hr, status="IN_PROGRESS")) == ({worked.pk}, {legacy.pk})
    assert ids(hr, status="OPEN") == {worked.pk, legacy.pk}
    row = next(t for t in call(hr, "get", "tasks/", at(13)).data["results"] if t["id"] == worked.pk)
    assert (row["status"], row["display_status"], row["is_paused"]) == ("IN_PROGRESS", "PAUSED", True)


def test_check_out_is_written_into_the_history_and_the_audit_log(org, client_for, worked):
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-out/", at(17))
    log = AuditLog.objects.get(action="TASK_AUTO_PAUSED")
    assert log.entity_id == str(worked.pk) and log.actor is None and log.metadata["reason"] == "CHECKOUT"
    last = history(client_for(org["hr"]), worked)[-1]
    assert (last["label"], last["note"], last["at"]) == (
        "Paused automatically", "Checked out, or overtime ended", at(17))
    assert call(alice, "get", f"tasks/{worked.pk}/", at(18)).data["display_status"] == "PAUSED"


def test_end_of_day_stop_shows_when_it_stopped_not_when_it_was_noticed(org, client_for, worked):
    with mock.patch("django.utils.timezone.now", return_value=at(8, day=TUESDAY)):
        assert (timing.close_stale(), timing.close_stale()) == (1, 0)
    assert AuditLog.objects.filter(action="TASK_AUTO_PAUSED").count() == 1
    last = history(client_for(org["hr"]), worked, at(9, day=TUESDAY))[-1]
    assert (last["note"], last["at"]) == ("End of the day (no check-out)", at(23, 59))
    periods = call(client_for(org["hr"]), "get", f"tasks/{worked.pk}/", at(9, day=TUESDAY)).data["work_periods"]
    # The check-out is missing, so the counted time of that day is unknown and not guessed.
    assert [(p["end_reason"], p["seconds"]) for p in periods] == [("PAUSED", None), ("DAY_END", None)]


def test_work_periods_are_listed_without_breaks(org, client_for, worked):
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/breaks/start/", at(12))
    call(alice, "post", "attendance/breaks/end/", at(12, 30))
    data = call(alice, "post", f"tasks/{worked.pk}/complete/", at(13)).data
    assert [(p["started_at"], p["ended_at"], p["end_reason"], p["seconds"]) for p in data["work_periods"]] == [
        (at(9), at(10), "PAUSED", 3600), (at(11), at(13), "COMPLETED", 5400)]
    assert sum(p["seconds"] for p in data["work_periods"]) == data["work_time"]["seconds"]


def test_answering_without_start_is_explained(org, client_for, make_task):
    task = make_task()
    call(client_for(org["alice"]), "post", f"tasks/{task.pk}/respond/", at(9), {"message": "On it"})
    entry = history(client_for(org["hr"]), task)[-1]
    assert entry["note"].startswith("Answered without pressing Start")
    assert entry["changes"] == [{"field": "status", "from": "PENDING", "to": "IN_PROGRESS"}]


# --- Filters --------------------------------------------------------------------------------


def test_filters_and_search(org, client_for, make_task, make_employee):
    hr = client_for(org["hr"])
    sales = Department.objects.create(name="Sales", code="SAL")
    dan = make_employee(department=sales)
    a = make_task("alice", by="manager", due_date=at(10, day=TUESDAY))
    b = make_task("carol", by="hr", title="Call client", due_date=at(10, day=DAY + datetime.timedelta(days=5)))
    c = make_task("bob", by="super_admin", title="Old", status="COMPLETED", completed_at=at(15))
    Task.objects.filter(pk=c.pk).update(assigned_to=dan)
    manager = org["manager"]
    for term in (manager.employee_code, manager.user.full_name, manager.user.first_name):
        assert ids(hr, assigner=term) == {a.pk}
        assert ids(hr, search=term) == {a.pk}
    assert ids(hr, employee=org["alice"].pk) == {a.pk}
    assert ids(hr, department=sales.pk) == {c.pk}
    assert ids(hr, department="none") == {b.pk}
    day = TUESDAY.isoformat()
    assert ids(hr, due_from=day, due_to=day) == {a.pk}  # due at 10:00 on the last day of the range
    assert ids(hr, completed_from=DAY.isoformat(), completed_to=DAY.isoformat()) == {c.pk}
    assert ids(hr, completed_to="2025-03-02") == set()
    for bad in ({"status": "zzz"}, {"asigned_by": 1}, {"department": "x"}, {"due_to": "soon"}):
        assert call(hr, "get", "tasks/", at(20), bad).status_code == 400, bad


def test_department_and_employee_summary_follow_the_visibility(org, client_for, make_task, worked):
    make_task("carol", due_date=at(9))
    call(client_for(org["alice"]), "post", f"tasks/{worked.pk}/pause/", at(12))
    hr = call(client_for(org["hr"]), "get", "tasks/summary/", at(20)).data["results"]
    assert [(r["name"], r["total"], r["PAUSED"], r["PENDING"], r["OVERDUE"]) for r in hr] == [
        ("Engineering", 1, 1, 0, 0), (None, 1, 0, 1, 1)]
    team = call(client_for(org["manager"]), "get", "tasks/summary/", at(20), {"group": "employee"}).data["results"]
    assert [r["id"] for r in team] == [org["alice"].pk]
    assert call(client_for(org["alice"]), "get", "tasks/summary/", at(20)).status_code == 403


def test_people_search_includes_those_who_left_within_the_scope(org, client_for):
    type(org["bob"]).objects.filter(pk=org["bob"].pk).update(employment_status="EXITED", exit_date=DAY)
    found = lambda who, name: {p["id"] for p in client_for(org[who]).get(  # noqa: E731
        "/api/tasks/people/", {"q": org[name].employee_code}).data["results"]}
    assert found("hr", "bob") == found("manager", "bob") == {org["bob"].pk}
    assert found("manager", "carol") == set()
    assert client_for(org["alice"]).get("/api/tasks/people/", {"q": "a"}).status_code == 403


# --- Reassignment ----------------------------------------------------------------------------


def test_who_may_reassign(org, client_for, make_task):
    alice, bob, carol = org["alice"], org["bob"], org["carol"]
    for who, task_of, to, status in [
        ("super_admin", "alice", carol, 200), ("hr", "alice", carol, 200), ("manager", "alice", bob, 200),
        ("manager", "alice", carol, 403),  # out of the team
        ("manager", "carol", alice, 404),  # somebody else's team: not even visible
        ("other_manager", "alice", carol, 404), ("alice", "alice", bob, 403), ("bob", "alice", bob, 403),
    ]:
        task = make_task(task_of)
        res = reassign(client_for(org[who]), task, to)
        assert res.status_code == status, (who, task_of, res.data)
        task.refresh_from_db()
        assert task.assigned_to == (to if status == 200 else org[task_of])
    assert TaskReassignment.objects.count() == AuditLog.objects.filter(action="TASK_REASSIGNED").count() == 3


def test_an_assigner_who_is_not_the_manager_cannot_reassign(org, client_for, make_task):
    for giver in ("bob", "other_manager"):
        task = make_task("alice", by=giver)
        client = client_for(org[giver])
        assert call(client, "get", f"tasks/{task.pk}/", at(9)).data["can_reassign"] is False
        assert reassign(client, task, org["carol"]).status_code == 403


def test_invalid_reassignments_change_nothing(org, client_for, make_task, make_employee):
    hr, task = client_for(org["hr"]), make_task()
    gone = make_employee(employment_status="EXITED", exit_date=DAY)
    for to, extra, status, field in [
        (org["bob"], {"reason": "  "}, 400, "reason"), (org["alice"], {}, 400, "employee_id"),
        (org["hr"], {}, 400, "employee_id"), (gone, {}, 400, "employee_id"),
        (org["bob"], {"due_date": at(9).isoformat()}, 400, "due_date"),
        (org["bob"], {"current_employee_id": org["carol"].pk}, 409, None),
    ]:
        res = reassign(hr, task, to, **extra)
        assert res.status_code == status, res.data
        assert field is None or field in res.data["error"]["fields"]
    assert call(hr, "post", f"tasks/{task.pk}/reassign/", at(12), {"employee_id": org["bob"].pk}).status_code == 400
    # An edit is no way around it, and never answers as if it had worked.
    for field in ("assigned_to", "employee_id"):
        res = call(hr, "patch", f"tasks/{task.pk}/", at(12), {field: org["bob"].pk})
        assert res.status_code == 400 and "Reassign" in res.data["error"]["fields"][field][0]
    done = make_task("bob", status="COMPLETED", completed_at=at(9))
    assert reassign(hr, done, org["alice"]).status_code == 409
    task.refresh_from_db()
    assert task.assigned_to == org["alice"] and not TaskReassignment.objects.exists()
    assert not AuditLog.objects.filter(entity_id=str(task.pk)).exists() and not Notification.objects.exists()


def test_a_passed_deadline_must_be_renewed(org, client_for, make_task):
    hr, task = client_for(org["hr"]), make_task(due_date=at(10))
    res = reassign(hr, task, org["bob"])
    assert res.status_code == 400 and "due_date" in res.data["error"]["fields"]
    assert reassign(hr, task, org["bob"], due_date=at(10, day=TUESDAY).isoformat()).status_code == 200
    task.refresh_from_db()
    assert task.due_date == at(10, day=TUESDAY)


def test_work_time_stays_with_the_person_who_recorded_it(org, client_for, worked):
    alice, bob, hr = client_for(org["alice"]), client_for(org["bob"]), client_for(org["hr"])
    call(alice, "post", f"tasks/{worked.pk}/respond/", at(11, 30), {"message": "Half done"})
    before = list(TaskTimeEntry.objects.order_by("id").values("id", "employee_id", "started_at"))
    res = reassign(hr, worked, org["bob"], at(12))
    assert res.status_code == 200, res.data
    assert (res.data["status"], res.data["response"], res.data["work_time"]["seconds"]) == ("PENDING", "", None)
    assert list(TaskTimeEntry.objects.order_by("id").values("id", "employee_id", "started_at")) == before
    assert TaskTimeEntry.objects.order_by("id").last().end_reason == "REASSIGNED"
    assert TaskResponse.objects.get().author == org["alice"].user

    call(bob, "post", "attendance/check-in/", at(13))
    call(bob, "post", f"tasks/{worked.pk}/start/", at(13))
    data = call(bob, "post", f"tasks/{worked.pk}/complete/", at(13, 30)).data
    assert data["work_time"] == {"status": "RECORDED", "seconds": 1800, "started_at": at(13), "running": False}
    # Bob sees his own periods; HR sees whose time is whose.
    assert [p["seconds"] for p in data["work_periods"]] == [1800]
    periods = call(hr, "get", f"tasks/{worked.pk}/", at(20)).data["work_periods"]
    assert [(p["employee"]["id"], p["seconds"]) for p in periods] == [
        (org["alice"].pk, 3600), (org["alice"].pk, 3600), (org["bob"].pk, 1800)]
    call(alice, "post", "attendance/check-out/", at(18))
    call(bob, "post", "attendance/check-out/", at(18))
    with mock.patch("django.utils.timezone.now", return_value=at(20)):
        from apps.organization.models import CompanySettings

        out = metrics.collect([org["alice"], org["bob"]], DAY, DAY, CompanySettings.get_solo())
    a, b = (out[org[n].pk]["figures"] for n in ("alice", "bob"))
    assert (a["task_minutes"], a["tasks_completed"], a["tasks_assigned"]) == (120, 0, 0)
    assert (b["task_minutes"], b["avg_task_seconds"], b["tasks_completed"]) == (30, 1800, 1)
    day = call(alice, "get", "performance/me/day/", at(20), {"date": DAY.isoformat()}).data
    assert [e["label"] for e in day["events"]] == ["Write report", "Write report"]
    assert day["events"][-1]["ended_at"] == at(12)


def test_given_back_the_task_shows_only_ones_own_time(org, client_for, worked):
    hr = client_for(org["hr"])
    reassign(hr, worked, org["bob"], at(12))
    reassign(hr, worked, org["alice"], at(13))
    call(client_for(org["alice"]), "post", f"tasks/{worked.pk}/start/", at(14))
    data = call(client_for(org["alice"]), "post", f"tasks/{worked.pk}/complete/", at(15)).data
    assert data["work_time"]["seconds"] == 3 * 3600


def test_reassignment_history_notifications_and_privacy(org, client_for, worked):
    hr = client_for(org["hr"])
    reassign(hr, worked, org["bob"], at(12))
    old, new = org["alice"], org["bob"]
    entry = history(hr, worked)[-1]
    changes = {c["field"]: (c["from"], c["to"]) for c in entry["changes"]}
    assert (entry["label"], entry["by"], entry["note"]) == (
        "Reassigned", org["hr"].user.full_name, "Alice is on another project")
    assert changes["assigned_to"] == tuple(f"{e.user.full_name} ({e.employee_code})" for e in (old, new))
    assert changes["status"] == ("IN_PROGRESS", "PENDING")
    assert Notification.objects.get(recipient=new.user).type == "TASK_ASSIGNED"
    note = Notification.objects.get(recipient=old.user)
    assert note.type == "TASK_REASSIGNED" and new.user.full_name in note.message and not note.entity_id
    # The new assignee does not learn when the earlier one worked; the earlier one lost access.
    seen = {e["action"] for e in history(client_for(new), worked)}
    assert "TASK_REASSIGNED" in seen and not seen & {"TASK_PAUSED", "TASK_RESUMED"}
    assert call(client_for(old), "get", f"tasks/{worked.pk}/", at(13)).status_code == 404
    # Both histories contain the task.
    assert ids(hr, employee=old.pk) == ids(hr, employee=new.pk) == {worked.pk}
    row = call(hr, "get", "tasks/", at(13)).data["results"][0]
    assert [p["id"] for p in row["previous_assignees"]] == [old.pk]


def test_taking_over_counts_from_that_moment(org, client_for, make_task, configure):
    """An earlier month of the new employee must not change because of a task they got today."""
    task = make_task(due_date=at(10, day=DAY + datetime.timedelta(days=60)))
    later = at(9, day=datetime.date(2025, 4, 10))
    assert reassign(client_for(org["hr"]), task, org["bob"], later).status_code == 200
    cs = configure()
    with mock.patch("django.utils.timezone.now", return_value=later):
        march = metrics.collect([org["bob"]], *metrics.month_bounds(2025, 3), cs)[org["bob"].pk]["figures"]
        april = metrics.collect([org["bob"]], *metrics.month_bounds(2025, 4), cs)[org["bob"].pk]["figures"]
    assert (march["tasks_assigned"], march["tasks_pending"]) == (0, 0)
    assert (april["tasks_assigned"], april["tasks_pending"]) == (1, 1)


def test_assigned_dates_follow_the_person(org, client_for, make_task):
    hr, task = client_for(org["hr"]), make_task()  # Alice on Monday, Bob on Tuesday
    assert reassign(hr, task, org["bob"], at(9, day=TUESDAY)).status_code == 200

    def found(day, **extra):
        day = day.isoformat()
        return bool(ids(hr, at(20, day=TUESDAY), assigned_from=day, assigned_to_date=day, **extra))

    alice, bob = {"employee": org["alice"].pk}, {"employee": org["bob"].pk}
    assert [found(DAY), found(TUESDAY)] == [True, True]
    assert [found(DAY, **alice), found(TUESDAY, **alice)] == [True, False]
    assert [found(DAY, **bob), found(TUESDAY, **bob)] == [False, True]
    assert not found(TUESDAY + datetime.timedelta(days=1))


def test_reassigning_never_removes_the_independent_review(org, client_for, make_task, make_employee):
    peer = make_task("alice", by="bob", needs_validation=True)
    reassign(client_for(org["hr"]), peer, org["carol"])
    own = make_task("alice", by="bob")
    reassign(client_for(org["manager"]), own, org["bob"])  # back to the person who wrote it
    hr2 = make_employee(role="HR_ADMIN")
    among_hr = make_task("alice")
    reassign(client_for(org["super_admin"]), among_hr, org["hr"])
    reassign(client_for(org["hr"]), among_hr, hr2)
    for task in (peer, own, among_hr):
        task.refresh_from_db()
        assert task.needs_validation
    Task.objects.filter(pk=among_hr.pk).update(status="COMPLETED", completed_at=at(13), assigned_by=None)
    among_hr.refresh_from_db()
    assert not timing.reviewable_by(org["hr"].user, among_hr)
    assert timing.reviewable_by(org["super_admin"].user, among_hr)


def test_an_edit_that_changes_nothing_leaves_no_history(org, client_for, make_task):
    task = make_task()
    assert call(client_for(org["hr"]), "patch", f"tasks/{task.pk}/", at(9), {"title": task.title}).status_code == 200
    assert not AuditLog.objects.filter(action="TASK_UPDATED").exists()


# --- Audit log --------------------------------------------------------------------------------


def test_the_audit_log_names_the_task_and_finds_it(org, client_for, worked):
    reassign(client_for(org["hr"]), worked, org["bob"], at(12))
    admin = client_for(org["super_admin"])
    search = lambda q: call(admin, "get", "audit-logs/", at(20), {"search": q}).data["results"]  # noqa: E731
    for q in ("write report", org["bob"].employee_code, org["alice"].employee_code, "reassigned write"):
        rows = search(q)
        assert "TASK_REASSIGNED" in {r["action"] for r in rows}, q
        subject = next(r for r in rows if r["action"] == "TASK_REASSIGNED")["subject"]
        assert subject == {"title": "Write report", "employee": org["bob"].user.full_name,
                           "employee_code": org["bob"].employee_code, "task_id": worked.pk}
    assert search("no such title") == []
    assert next(r for r in search(org["hr"].user.first_name))["actor_name"] == org["hr"].user.full_name
    assert call(client_for(org["hr"]), "get", "audit-logs/", at(20)).status_code == 403


def test_lists_do_not_ask_per_task(org, client_for, make_task, django_assert_max_num_queries):
    hr, admin = client_for(org["hr"]), client_for(org["super_admin"])
    for i in range(12):
        task = make_task(title=f"T{i}")
        reassign(hr, task, org["bob"])
    for client, url in ((hr, "tasks/"), (hr, "tasks/summary/"), (admin, "audit-logs/")):
        with django_assert_max_num_queries(20):
            assert client.get(f"/api/{url}").status_code == 200
