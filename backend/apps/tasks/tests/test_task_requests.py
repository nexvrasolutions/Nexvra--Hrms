"""Employee-to-employee task requests with mandatory manager approval.

Covers the whole guarantee: a request is inert until the target colleague's manager approves
it, nobody else can decide, another department can never be targeted, and a pending request
never blocks a check-out.
"""

import pytest
from rest_framework.throttling import ScopedRateThrottle

from apps.accounts.rbac import HR_ADMIN, MANAGER, SUPER_ADMIN
from apps.employees.models import Employee
from apps.notifications.models import Notification
from apps.organization.models import Department
from apps.tasks import rules
from apps.tasks.models import Task, TaskAssignmentRequest

LIST_URL = "/api/tasks/requests/"


@pytest.fixture
def world(make_user, make_employee):
    """Engineering and Sales, each with a manager and staff, plus HR and a managerless employee."""
    eng = Department.objects.create(name="Engineering", code="ENG")
    sales = Department.objects.create(name="Sales", code="SAL")

    people = {
        "eng": eng,
        "sales": sales,
        "hr": make_employee(role=HR_ADMIN, employee_code="EMP-HR"),
        "super_admin": make_employee(role=SUPER_ADMIN, employee_code="EMP-SA"),
        "manager_a": make_employee(role=MANAGER, department=eng, employee_code="EMP-MA"),
        "manager_b": make_employee(role=MANAGER, department=sales, employee_code="EMP-MB"),
    }
    people["alice"] = make_employee(
        department=eng, manager=people["manager_a"], employee_code="EMP-ALICE",
        user=make_user(first_name="Alice", last_name="Anderson"),
    )
    people["bob"] = make_employee(
        department=eng, manager=people["manager_a"], employee_code="EMP-BOB",
        user=make_user(first_name="Bob", last_name="Brown"),
    )
    people["carol"] = make_employee(
        department=sales, manager=people["manager_b"], employee_code="EMP-CAROL",
        user=make_user(first_name="Carol", last_name="Clark"),
    )
    # No manager on record: HR decides these requests.
    people["solo"] = make_employee(
        department=eng, employee_code="EMP-SOLO",
        user=make_user(first_name="Solo", last_name="Worker"),
    )
    return people


def payload(employee, **extra):
    body = {"employee_id": employee.pk, "title": "Prepare the quarterly deck"}
    body.update(extra)
    return body


def request_for(client, employee, **extra):
    return client.post(LIST_URL, payload(employee, **extra), format="json")


def test_employee_can_request_a_task_for_a_colleague(client_for, world):
    response = request_for(client_for(world["alice"]), world["bob"])

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["requested_for"]["employee_code"] == "EMP-BOB"
    assert body["approver"]["username"] == world["manager_a"].user.username
    assert body["task_id"] is None
    assert body["can_cancel"] is True
    assert body["can_decide"] is False

    # Nothing is assigned yet: a request is not a task.
    assert Task.objects.filter(assigned_to=world["bob"]).count() == 0
    # The manager is the one asked to decide.
    assert Notification.objects.filter(
        recipient=world["manager_a"].user, type=Notification.Type.TASK_REQUEST_CREATED
    ).exists()


def test_cannot_request_a_task_for_another_department(client_for, world):
    client = client_for(world["alice"])

    response = request_for(client, world["carol"])

    assert response.status_code == 400
    assert "employee_id" in response.json()["error"]["fields"]
    assert TaskAssignmentRequest.objects.count() == 0


def test_another_department_is_indistinguishable_from_an_unknown_id(client_for, world):
    client = client_for(world["alice"])

    other_department = request_for(client, world["carol"]).json()["error"]["fields"]["employee_id"]
    unknown = request_for(client, type("X", (), {"pk": 999_999})()).json()["error"]["fields"]["employee_id"]

    assert other_department == unknown


def test_cannot_request_a_task_for_yourself(client_for, world):
    response = request_for(client_for(world["alice"]), world["alice"])

    assert response.status_code == 400
    assert "yourself" in response.json()["error"]["fields"]["employee_id"][0].lower()


def test_request_for_a_colleague_without_a_manager_goes_to_hr(client_for, world):
    response = request_for(client_for(world["alice"]), world["solo"])

    assert response.status_code == 201
    assert response.json()["approver"] is None
    assert Notification.objects.filter(
        recipient=world["hr"].user, type=Notification.Type.TASK_REQUEST_CREATED
    ).exists()


def test_duplicate_pending_requests_are_rejected(client_for, world):
    client = client_for(world["alice"])

    assert request_for(client, world["bob"]).status_code == 201
    duplicate = request_for(client, world["bob"])

    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"


def test_only_the_targets_manager_can_approve(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"]).json()
    url = f"{LIST_URL}{created['id']}/approve/"

    # The requester, a peer, the other department's manager: none of them may decide.
    assert client_for(world["alice"]).post(url).status_code in (403, 404)
    assert client_for(world["bob"]).post(url).status_code in (403, 404)
    assert client_for(world["manager_b"]).post(url).status_code in (403, 404)

    assert TaskAssignmentRequest.objects.get(pk=created["id"]).status == "PENDING"
    assert Task.objects.count() == 0


def test_manager_approval_creates_the_task(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"]).json()

    response = client_for(world["manager_a"]).post(f"{LIST_URL}{created['id']}/approve/")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["task_id"] is not None

    task = Task.objects.get(pk=body["task_id"])
    assert task.assigned_to == world["bob"]
    assert task.assigned_by == world["alice"].user
    assert task.title == "Prepare the quarterly deck"
    assert task.status == Task.Status.PENDING
    # Both sides are told.
    assert Notification.objects.filter(
        recipient=world["bob"].user, type=Notification.Type.TASK_ASSIGNED
    ).exists()
    assert Notification.objects.filter(
        recipient=world["alice"].user, type=Notification.Type.TASK_REQUEST_APPROVED
    ).exists()


def test_manager_rejection_needs_a_reason_and_creates_nothing(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"]).json()
    url = f"{LIST_URL}{created['id']}/reject/"
    manager = client_for(world["manager_a"])

    assert manager.post(url, {"reason": ""}, format="json").status_code == 400

    response = manager.post(url, {"reason": "Bob is on the payroll run this week."}, format="json")

    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"
    assert response.json()["decision_note"] == "Bob is on the payroll run this week."
    assert Task.objects.count() == 0
    note = Notification.objects.get(recipient=world["alice"].user, type=Notification.Type.TASK_REQUEST_REJECTED)
    assert "payroll run" in note.message


def test_a_decided_request_cannot_be_approved_afterwards(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"]).json()
    manager = client_for(world["manager_a"])
    manager.post(f"{LIST_URL}{created['id']}/reject/", {"reason": "No capacity."}, format="json")

    again = manager.post(f"{LIST_URL}{created['id']}/approve/")

    assert again.status_code == 409
    assert Task.objects.count() == 0


def test_requester_can_withdraw_a_pending_request(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"]).json()

    response = client_for(world["alice"]).post(f"{LIST_URL}{created['id']}/cancel/")

    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    assert Notification.objects.filter(
        recipient=world["manager_a"].user, type=Notification.Type.TASK_REQUEST_CANCELLED
    ).exists()
    # A withdrawn request can no longer be approved.
    assert client_for(world["manager_a"]).post(f"{LIST_URL}{created['id']}/approve/").status_code == 409


def test_hr_decides_requests_for_colleagues_without_a_manager(client_for, world):
    created = request_for(client_for(world["alice"]), world["solo"]).json()
    url = f"{LIST_URL}{created['id']}/approve/"

    # A colleague without the manager relationship cannot decide.
    assert client_for(world["bob"]).post(url).status_code in (403, 404)
    # HR can.
    assert client_for(world["hr"]).post(url).status_code == 200
    assert Task.objects.filter(assigned_to=world["solo"]).count() == 1


def test_pending_request_never_blocks_checkout_but_an_approved_one_does(client_for, world):
    request_for(client_for(world["alice"]), world["bob"])

    # The request is inert: Bob can still check out.
    assert rules.blocking_tasks(world["bob"].user).count() == 0
    rules.assert_checkout_allowed(world["bob"].user)  # does not raise

    created = TaskAssignmentRequest.objects.get(requested_for=world["bob"])
    client_for(world["manager_a"]).post(f"{LIST_URL}{created.id}/approve/")

    # Once approved it is a normal task, so the usual response rule applies.
    assert rules.blocking_tasks(world["bob"].user).count() == 1
    with pytest.raises(rules.CheckoutBlocked):
        rules.assert_checkout_allowed(world["bob"].user)


def test_listing_is_scoped_to_the_caller(client_for, world):
    alice_request = request_for(client_for(world["alice"]), world["bob"]).json()
    carol_request = request_for(client_for(world["carol"]), world["manager_b"]).json()

    def ids(who):
        response = client_for(who).get(LIST_URL)
        assert response.status_code == 200
        return {row["id"] for row in response.json()["results"]}

    assert ids(world["alice"]) == {alice_request["id"]}  # her own request
    assert ids(world["bob"]) == set()  # the target is not an approver
    assert alice_request["id"] in ids(world["manager_a"])  # her manager decides it
    assert carol_request["id"] not in ids(world["manager_a"])  # other department
    assert {alice_request["id"], carol_request["id"]} <= ids(world["hr"])  # HR oversight
    assert ids(world["super_admin"]) == {alice_request["id"], carol_request["id"]}


def test_requesting_requires_the_permission(client_for, make_user, make_employee, world):
    from apps.accounts.models import Role

    role = Role.objects.create(code="NO_REQUEST", name="No requests", level=5)
    user = make_user(role=role.code)
    requester = make_employee(user=user, department=world["eng"])

    assert request_for(client_for(requester), world["bob"]).status_code == 403


def test_deciding_requires_the_permission(client_for, world, make_user):
    """A manager without tasks.approve_team cannot decide even for their own report."""
    from apps.accounts.models import Role

    role = Role.objects.create(code="LIMITED_MANAGER", name="Limited manager", level=20)
    role.permissions.set([])
    limited = make_user(role=role.code)
    report_user = make_user()
    report = Employee.objects.create(
        user=report_user, employee_code="EMP-REPORT", joining_date="2024-01-01",
        employment_type=Employee.EmploymentType.FULL_TIME, department=world["eng"], manager=None,
    )
    report.manager = Employee.objects.create(
        user=limited, employee_code="EMP-LIMITED", joining_date="2024-01-01",
        employment_type=Employee.EmploymentType.FULL_TIME, department=world["eng"],
    )
    report.save()

    created = request_for(client_for(world["alice"]), report).json()
    assert created["approver"]["username"] == limited.username

    response = client_for(limited).post(f"{LIST_URL}{created['id']}/approve/")
    assert response.status_code == 403


def test_creating_is_rate_limited(client_for, world, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"task_request": "2/hour"})
    client = client_for(world["alice"])

    assert request_for(client, world["bob"], title="One").status_code == 201
    assert request_for(client, world["bob"], title="Two").status_code == 201
    throttled = request_for(client, world["bob"], title="Three")
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "throttled"


def test_creating_a_request_is_audited(client_for, world):
    from apps.audit.models import AuditLog

    created = request_for(client_for(world["alice"]), world["bob"]).json()
    client_for(world["manager_a"]).post(f"{LIST_URL}{created['id']}/approve/")

    actions = set(
        AuditLog.objects.filter(entity_type="tasks.TaskAssignmentRequest", entity_id=str(created["id"])).values_list(
            "action", flat=True
        )
    )
    assert {"TASK_REQUEST_CREATED", "TASK_REQUEST_APPROVED"} <= actions


def test_approved_task_is_visible_to_the_assignee_and_can_be_answered(client_for, world):
    created = request_for(client_for(world["alice"]), world["bob"], title="Update the runbook").json()
    client_for(world["manager_a"]).post(f"{LIST_URL}{created['id']}/approve/")
    task_id = TaskAssignmentRequest.objects.get(pk=created["id"]).task_id

    listing = client_for(world["bob"]).get("/api/tasks/")
    assert task_id in {row["id"] for row in listing.json()["results"]}

    answered = client_for(world["bob"]).post(f"/api/tasks/{task_id}/respond/", {"message": "On it"}, format="json")
    assert answered.status_code == 200
    assert answered.json()["status"] == "IN_PROGRESS"


def test_role_filter_separates_requests_to_decide_from_requests_made(client_for, world):
    made = request_for(client_for(world["alice"]), world["bob"]).json()
    request_for(client_for(world["alice"]), world["solo"])

    to_approve = client_for(world["manager_a"]).get(LIST_URL, {"role": "to_approve"}).json()
    assert [row["id"] for row in to_approve["results"]] == [made["id"]]

    mine = client_for(world["alice"]).get(LIST_URL, {"role": "made"}).json()
    assert {row["id"] for row in mine["results"]} == {made["id"], made["id"] + 1}

    # Requests for a managerless colleague are HR's queue, not the manager's.
    hr_queue = client_for(world["hr"]).get(LIST_URL, {"role": "to_approve"}).json()
    assert [row["requested_for"]["employee_code"] for row in hr_queue["results"]] == ["EMP-SOLO"]
