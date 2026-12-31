"""Direct task assignment between employees of any department, the employee autocomplete behind it,
and assigning several tasks to one employee in one transaction."""

import datetime
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.throttling import ScopedRateThrottle

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.organization.models import Department
from apps.tasks import rules, services
from apps.tasks.models import Task, TaskCategory

pytestmark = pytest.mark.django_db

BULK = "/api/tasks/bulk/"
PEOPLE = "/api/tasks/assignees/"


@pytest.fixture
def world(org, make_user, make_employee):
    """`org`, plus vishak in Sales (another department, reports to other_manager)."""
    org["sales"] = Department.objects.create(name="Sales", code="SAL")
    org["vishak"] = make_employee(
        user=make_user(first_name="Vishak", last_name="Nair", username="vishak"),
        department=org["sales"], manager=org["other_manager"], employee_code="EMP-7001",
    )
    return org


def due(days=3):
    return (timezone.now() + datetime.timedelta(days=days)).isoformat()


def assign(client, employee, **extra):
    return client.post("/api/tasks/", {"employee_id": employee.pk, "title": "Prepare deck", **extra}, format="json")


def bulk(client, employee, *tasks):
    return client.post(BULK, {"employee_id": employee.pk, "tasks": list(tasks)}, format="json")


# --- Who can assign to whom ------------------------------------------------------------------


@pytest.mark.parametrize("who", ["alice", "manager", "hr", "super_admin"])
def test_every_role_can_assign_across_departments(world, client_for, who):
    category = TaskCategory.objects.create(name="Sales support")
    res = assign(client_for(world[who]), world["vishak"], priority="HIGH", due_date=due(), category=category.pk)
    assert res.status_code == 201, res.data
    task = Task.objects.get(pk=res.data["id"])
    assert (task.assigned_to, task.assigned_by) == (world["vishak"], world[who].user)
    # Everything the task list shows.
    assert res.data["assigned_to"]["department"] == "Sales"
    assert res.data["assigned_by"]["id"] == world[who].user_id
    assert res.data["assigned_by"]["department"] == ("Engineering" if who in ("alice", "manager") else None)
    assert res.data["category"]["name"] == "Sales support" and res.data["priority"] == "HIGH" and res.data["due_date"]
    note = Notification.objects.get(recipient=world["vishak"].user, type="TASK_ASSIGNED")
    assigner = "HR" if who in ("hr", "super_admin") else f"@{world[who].user.username}"
    assert note.title == f"@vishak, {assigner} assigned you a new task"
    log = AuditLog.objects.get(action="TASK_CREATED")
    assert log.actor == world[who].user and log.entity_id == str(task.pk)


def test_a_role_without_the_permission_cannot_assign(world, client_for):
    role = Role.objects.get(code="EMPLOYEE")
    role.permissions.remove(role.permissions.get(codename="tasks.assign"))
    client = client_for(world["alice"])
    assert assign(client, world["vishak"]).status_code == 403
    assert bulk(client, world["vishak"], {"title": "A"}).status_code == 403
    assert client.get(PEOPLE, {"q": "vishak"}).status_code == 403
    assert Task.objects.count() == 0


def test_invalid_assignees_are_refused(world, client_for, anon, make_employee):
    alice = client_for(world["alice"])
    exited = make_employee(employment_status="EXITED", exit_date=datetime.date(2024, 6, 1))
    disabled = make_employee()
    disabled.user.is_active = False
    disabled.user.save()
    for person in (world["alice"], exited, disabled):
        assert "employee_id" in assign(alice, person).data["error"]["fields"]
        assert bulk(alice, person, {"title": "A"}).status_code == 400
    assert alice.post(BULK, {"tasks": [{"title": "A"}]}, format="json").status_code == 400  # nobody chosen
    assert bulk(anon, world["vishak"], {"title": "A"}).status_code in (401, 403)
    assert Task.objects.count() == 0


def test_a_colleague_cannot_block_somebodys_check_out(world, client_for):
    """Only HR and the person's own manager may require an answer before check-out."""
    vishak = world["vishak"]
    assert assign(client_for(world["alice"]), vishak).data["requires_response"] is False
    rules.assert_checkout_allowed(vishak.user)
    refused = assign(client_for(world["alice"]), vishak, requires_response=True)
    assert refused.status_code == 400 and "requires_response" in refused.data["error"]["fields"]
    task = Task.objects.get()
    client = client_for(world["alice"])
    assert client.patch(f"/api/tasks/{task.pk}/", {"requires_response": True}, format="json").status_code == 400
    # A manager: only for their own report.
    assert assign(client_for(world["manager"]), vishak).data["requires_response"] is False
    assert assign(client_for(world["other_manager"]), vishak).data["requires_response"] is True
    assert assign(client_for(world["hr"]), world["bob"]).data["requires_response"] is True


# --- Visibility and changes afterwards ---------------------------------------------------------


def test_assigner_follows_and_changes_own_tasks_others_cannot(world, client_for):
    task_id = assign(client_for(world["alice"]), world["vishak"]).data["id"]
    url = f"/api/tasks/{task_id}/"
    alice = client_for(world["alice"])
    assert alice.get(url).data["can_manage"] is True
    assert [t["id"] for t in alice.get("/api/tasks/", {"assigned_by_me": True}).data["results"]] == [task_id]
    assert alice.get("/api/tasks/", {"mine": True}).data["count"] == 0
    assert alice.patch(url, {"title": "Prepare the sales deck"}, format="json").status_code == 200
    assert alice.post(f"{url}remind/").status_code == 200

    for outsider in ("bob", "manager", "carol"):
        client = client_for(world[outsider])
        assert client.get(url).status_code == 404
        assert client.patch(url, {"title": "x"}, format="json").status_code == 404
        assert client.post(f"{url}cancel/").status_code == 404
    # The assignee and their manager see it, but cannot rewrite what was asked.
    for viewer in ("vishak", "other_manager"):
        client = client_for(world[viewer])
        assert client.get(url).data["can_manage"] is False
        assert client.patch(url, {"title": "x"}, format="json").status_code == 403
        assert client.post(f"{url}cancel/").status_code == 403
    # The assigner cannot do the assignee's part or judge the quality.
    assert alice.post(f"{url}start/").status_code == 403
    assert alice.post(f"{url}review/", {"outcome": "APPROVED"}, format="json").status_code == 403
    # HR can always step in.
    assert client_for(world["hr"]).post(f"{url}cancel/").status_code == 200
    assert Task.objects.get().title == "Prepare the sales deck"


def test_team_filter_leaves_out_tasks_given_to_other_teams(world, client_for):
    manager = client_for(world["manager"])
    own = assign(manager, world["alice"]).data["id"]
    other = assign(manager, world["vishak"]).data["id"]
    assert {t["id"] for t in manager.get("/api/tasks/").data["results"]} == {own, other}
    assert [t["id"] for t in manager.get("/api/tasks/", {"team": True}).data["results"]] == [own]


def test_assigner_sees_progress_but_not_working_time_or_review(world, client_for):
    task_id = assign(client_for(world["alice"]), world["vishak"]).data["id"]
    url = f"/api/tasks/{task_id}/"
    vishak = client_for(world["vishak"])
    vishak.post("/api/attendance/check-in/", {}, format="json")
    assert vishak.post(f"{url}start/").data["work_time"]["running"] is True
    vishak.post(f"{url}pause/")
    vishak.post(f"{url}complete/", {"message": "Sent."}, format="json")
    client_for(world["other_manager"]).post(f"{url}review/", {"outcome": "NEEDS_IMPROVEMENT", "note": "Late",
                                                             "complexity": "LOW"}, format="json")

    seen = client_for(world["alice"]).get(url).data
    assert seen["status"] == "COMPLETED" and seen["responses"][0]["message"] == "Sent."
    assert all(seen[f] is None for f in ("work_time", "review_status", "review_note", "reviewed_by"))
    for insider in ("vishak", "other_manager", "hr"):
        data = client_for(world[insider]).get(url).data
        assert data["work_time"]["status"] and data["review_note"] == "Late"

    def actions(who):
        return [row["action"] for row in client_for(world[who]).get(f"{url}history/").data]

    full = ["TASK_CREATED", "TASK_STARTED", "TASK_PAUSED", "TASK_RESPONDED", "TASK_COMPLETED", "TASK_REVIEWED"]
    assert actions("hr") == [a for a in full if a != "TASK_RESPONDED"]
    assert actions("alice") == ["TASK_CREATED", "TASK_STARTED", "TASK_COMPLETED"]
    assert client_for(world["bob"]).get(f"{url}history/").status_code == 404


def test_history_names_who_changed_what(world, client_for):
    category = TaskCategory.objects.create(name="Design")
    task_id = assign(client_for(world["alice"]), world["vishak"]).data["id"]
    client_for(world["hr"]).patch(f"/api/tasks/{task_id}/", {"priority": "URGENT", "category": category.pk},
                                  format="json")
    created, edited = client_for(world["vishak"]).get(f"/api/tasks/{task_id}/history/").data
    assert created["by"] == world["alice"].user.full_name and created["label"] == "Assigned"
    assert edited["by"] == world["hr"].user.full_name
    assert {"field": "priority", "from": "MEDIUM", "to": "URGENT"} in edited["changes"]
    assert {"field": "category", "from": None, "to": "Design"} in edited["changes"]


def test_an_approved_request_cannot_be_rewritten_by_the_requester(world, client_for):
    alice = client_for(world["alice"])
    request_id = alice.post("/api/tasks/requests/", {"employee_id": world["bob"].pk, "title": "Help"},
                            format="json").data["id"]
    task_id = client_for(world["manager"]).post(f"/api/tasks/requests/{request_id}/approve/").data["task_id"]
    assert alice.get(f"/api/tasks/{task_id}/").data["can_manage"] is False
    assert alice.patch(f"/api/tasks/{task_id}/", {"title": "Other"}, format="json").status_code == 403
    history = alice.get(f"/api/tasks/{task_id}/history/").data
    assert [row["label"] for row in history] == ["Assigned after manager approval"]


# --- Autocomplete ------------------------------------------------------------------------------


@pytest.fixture
def people(world, make_user, make_employee):
    def person(first, last, code, department, **extra):
        return make_employee(user=make_user(first_name=first, last_name=last), employee_code=code,
                             department=department, **extra)

    person("Arun", "Kumar", "EMP-8001", world["sales"])
    person("Priya", "Anand", "EMP-8002", world["department"])
    person("Joseph", "Selvin", "EMP-8003", world["sales"])
    person("Gone", "Away", "EMP-8004", world["sales"], employment_status="EXITED",
           exit_date=datetime.date(2024, 6, 1))
    return world


def found(client, q):
    return [r["full_name"] for r in client.get(PEOPLE, {"q": q}).data["results"]]


def test_search_by_name_id_and_department(people, client_for):
    client = client_for(people["alice"])
    assert found(client, "Vishak") == ["Vishak Nair"]
    assert found(client, "vIsH") == ["Vishak Nair"]  # partial, any case
    assert found(client, "@vishak") == ["Vishak Nair"]
    assert found(client, "emp-7001") == ["Vishak Nair"]
    assert found(client, "8001") == ["Arun Kumar"]
    assert set(found(client, "sales")) == {"Arun Kumar", "Joseph Selvin", "Vishak Nair"}
    assert found(client, "sales arun") == ["Arun Kumar"]
    assert found(client, "nobody") == found(client, "") == found(client, "  ") == []


def test_one_letter_lists_names_with_that_letter_first_letter_first(people, client_for):
    names = found(client_for(people["alice"]), "A")
    assert names[:2] == ["Arun Kumar", "Priya Anand"]
    assert "Vishak Nair" in names  # contains "a"
    assert "Joseph Selvin" not in names  # only the department (Sales) has an "a"


def test_search_leaves_out_the_caller_and_former_employees_and_shows_identity_only(people, client_for):
    client = client_for(people["vishak"])
    assert found(client, "vishak") == [] and found(client, "gone") == []
    row = client.get(PEOPLE, {"q": "8001"}).data["results"][0]
    assert set(row) == {"id", "employee_code", "full_name", "username", "department", "designation", "has_photo",
                        "photo_version", "can_require_response"}
    assert row["department"]["name"] == "Sales" and row["can_require_response"] is False
    hr = client_for(people["hr"]).get(PEOPLE, {"q": "8001"}).data["results"][0]
    assert hr["can_require_response"] is True


def test_search_is_capped_and_needs_the_same_queries_for_many_people(people, client_for, make_user, make_employee):
    client = client_for(people["alice"])

    def queries(q):
        with CaptureQueriesContext(connection) as ctx:
            count = client.get(PEOPLE, {"q": q}).data["count"]
        return count, len(ctx)

    queries("Arun")  # the first request also registers the device
    one = queries("Arun")
    for i in range(30):
        make_employee(user=make_user(first_name="Bulk", last_name=f"Person{i}"), department=people["sales"])
    many = queries("Bulk")
    assert one[0] == 1 and many[0] == 20
    assert one[1] == many[1]


# --- Several tasks for one employee ------------------------------------------------------------


def test_bulk_creates_every_task_with_its_own_values(world, client_for):
    design = TaskCategory.objects.create(name="Design")
    deadline = due(5)
    res = bulk(
        client_for(world["alice"]), world["vishak"],
        {"title": "Login page", "description": "New layout", "category": design.pk, "complexity": "HIGH",
         "priority": "URGENT", "due_date": deadline},
        {"title": "Release notes", "complexity": "LOW", "priority": "LOW"},
        {"title": "Call the client"},
    )
    assert res.status_code == 201, res.data
    assert res.data["count"] == 3 and res.data["employee"]["employee_code"] == "EMP-7001"
    assert [t["title"] for t in res.data["tasks"]] == ["Login page", "Release notes", "Call the client"]
    first, second, third = Task.objects.order_by("pk")
    assert (first.description, first.category, first.complexity, first.priority) == (
        "New layout", design, "HIGH", "URGENT")
    assert first.due_date == datetime.datetime.fromisoformat(deadline)
    assert (second.complexity, second.priority, second.due_date) == ("LOW", "LOW", None)
    assert (third.complexity, third.priority, third.category) == ("", "MEDIUM", None)
    # One notification for the batch, one audit entry per task.
    note = Notification.objects.get(recipient=world["vishak"].user, type="TASK_ASSIGNED")
    assert "assigned you 3 new tasks" in note.title and "Release notes" in note.message
    logs = AuditLog.objects.filter(action="TASK_CREATED")
    assert logs.count() == 3 and len({log.metadata["batch"] for log in logs}) == 1


def test_one_bad_row_saves_nothing_and_says_which_row(world, client_for):
    past = (timezone.now() - datetime.timedelta(days=1)).isoformat()
    res = bulk(client_for(world["alice"]), world["vishak"],
               {"title": "Good"}, {"title": " "}, {"title": "Late", "due_date": past})
    assert res.status_code == 400
    error = res.data["error"]
    assert error["message"] == "Nothing was assigned. Please correct task 2, 3."
    good, blank, late = error["fields"]["tasks"]
    assert good == {} and "title" in blank and "due_date" in late
    assert Task.objects.count() == 0 and not Notification.objects.exists()


@pytest.mark.parametrize("broken", ["_create", "notify"])
def test_a_failure_in_the_middle_rolls_everything_back(world, client_for, monkeypatch, broken):
    original, calls = getattr(services, broken), []

    def fail_late(*args, **kwargs):
        calls.append(1)
        if broken == "notify" or len(calls) == 3:
            raise RuntimeError("database went away")
        return original(*args, **kwargs)

    monkeypatch.setattr(services, broken, fail_late)
    res = bulk(client_for(world["alice"]), world["vishak"], {"title": "A"}, {"title": "B"}, {"title": "C"})
    assert res.status_code == 500
    assert Task.objects.count() == 0
    assert not AuditLog.objects.filter(action="TASK_CREATED").exists()
    assert not Notification.objects.exists()


def test_duplicates_are_refused(world, client_for):
    alice, vishak, deadline = client_for(world["alice"]), world["vishak"], due()
    res = bulk(alice, vishak, {"title": "Weekly report", "due_date": deadline},
               {"title": "weekly  REPORT ", "due_date": deadline})
    assert res.data["error"]["fields"]["tasks"][1]["title"] == ["Same title and deadline as task 1."]
    # The same title with another deadline is another task.
    assert bulk(alice, vishak, {"title": "Weekly report", "due_date": deadline},
                {"title": "Weekly report", "due_date": due(10)}).status_code == 201
    # A repeated request (double click, retry) creates nothing.
    again = bulk(alice, vishak, {"title": "Weekly report", "due_date": deadline}, {"title": "New"})
    assert again.status_code == 400
    assert "already has an open task" in again.data["error"]["fields"]["tasks"][0]["title"][0]
    assert Task.objects.count() == 2
    # Another employee, or the same one after finishing it, is fine.
    assert bulk(alice, world["bob"], {"title": "Weekly report", "due_date": deadline}).status_code == 201
    Task.objects.filter(assigned_to=vishak).update(status="COMPLETED", completed_at=timezone.now())
    assert bulk(alice, vishak, {"title": "Weekly report", "due_date": deadline}).status_code == 201


def test_batch_size_and_shape_are_limited(world, client_for):
    alice = client_for(world["alice"])
    assert bulk(alice, world["vishak"]).status_code == 400
    assert bulk(alice, world["vishak"], *[{"title": f"T{i}"} for i in range(26)]).status_code == 400
    assert bulk(alice, world["vishak"], "text").status_code == 400
    required = bulk(alice, world["vishak"], {"title": "A", "requires_response": True})
    assert required.status_code == 400
    assert Task.objects.count() == 0


def test_each_batch_gives_one_notification(world, client_for):
    alice = client_for(world["alice"])
    bulk(alice, world["vishak"], {"title": "A"}, {"title": "B"})
    bulk(alice, world["vishak"], {"title": "C"}, {"title": "D"})
    assert Notification.objects.filter(recipient=world["vishak"].user).count() == 2  # one per batch


def test_colleagues_are_rate_limited_but_hr_is_not(world, client_for, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"task_assign": "2/hour"})
    for who, last in (("alice", 429), ("hr", 201)):
        client = client_for(world[who])
        codes = [bulk(client, world["vishak"], {"title": f"{who} {i}"}).status_code for i in range(3)]
        assert codes == [201, 201, last]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_same_batch_sent_twice_at_the_same_moment_is_saved_once(world, client_for):
    clients = [client_for(world["alice"]) for _ in range(2)]
    for client in clients:
        client.get("/api/auth/me/")

    def send(client):
        try:
            return bulk(client, world["vishak"], {"title": "A"}, {"title": "B"}).status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(send, clients))
    assert codes == [201, 400]
    assert Task.objects.count() == 2
