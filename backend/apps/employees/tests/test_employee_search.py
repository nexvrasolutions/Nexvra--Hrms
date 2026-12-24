"""Department-scoped colleague autocomplete (GET /api/employees/search/).

The rule under test: the caller only ever sees colleagues in their OWN department, chosen on
the server from the caller's employee record. Request parameters cannot widen it, results are
capped at 20, and only identity fields are returned.
"""

import pytest
from rest_framework.throttling import ScopedRateThrottle

from apps.employees.models import Employee
from apps.organization.models import Department

URL = "/api/employees/search/"


@pytest.fixture
def depts(db):
    return {
        "eng": Department.objects.create(name="Engineering", code="ENG"),
        "sales": Department.objects.create(name="Sales", code="SAL"),
    }


@pytest.fixture
def org_two_depts(make_user, make_employee, depts):
    def person(first, last, department, code, status=Employee.Status.ACTIVE, username=None):
        user = make_user(first_name=first, last_name=last, username=username)
        return make_employee(
            user=user,
            department=department,
            employee_code=code,
            employment_status=status,
        )

    return {
        "priya": person("Priya", "Raman", depts["eng"], "EMP-0001"),
        "vishak": person("Vishak", "Nair", depts["eng"], "EMP-0002"),
        "viswanathan": person("Viswanathan", "Iyer", depts["eng"], "EMP-0003"),
        "kumar": person("Arun", "Kumar", depts["eng"], "EMP-0004"),
        "carol": person("Carol", "Sales", depts["sales"], "EMP-0005"),
        "exited": person("Gone", "Away", depts["eng"], "EMP-0006", status=Employee.Status.EXITED),
    }


def names(payload):
    return [row["full_name"] for row in payload["results"]]


def test_returns_only_the_callers_department(client_for, org_two_depts):
    response = client_for(org_two_depts["priya"]).get(URL, {"q": "a"})

    assert response.status_code == 200
    found = names(response.json())
    assert "Vishak Nair" in found
    assert "Arun Kumar" in found
    # Another department never appears, even though the query matches the name.
    assert "Carol Sales" not in found


def test_cross_department_filter_in_the_url_is_ignored(client_for, org_two_depts, depts):
    """A tampered ?department= must not widen the result set (authorization is server-side)."""
    response = client_for(org_two_depts["priya"]).get(URL, {"q": "carol", "department": depts["sales"].pk})

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_partial_and_multi_word_matching(client_for, org_two_depts):
    client = client_for(org_two_depts["priya"])

    assert names(client.get(URL, {"q": "vis"}).json()) == ["Vishak Nair", "Viswanathan Iyer"]
    # Prefix matches rank before substring matches.
    assert names(client.get(URL, {"q": "kum"}).json()) == ["Arun Kumar"]
    # Every word must match ("arun kum" matches the first and last name separately).
    assert names(client.get(URL, {"q": "arun kum"}).json()) == ["Arun Kumar"]
    # Username and Employee ID work too.
    assert names(client.get(URL, {"q": "@vishak"}).json()) == ["Vishak Nair"]
    assert names(client.get(URL, {"q": "EMP-0003"}).json()) == ["Viswanathan Iyer"]


def test_excludes_the_caller_and_exited_employees(client_for, org_two_depts):
    client = client_for(org_two_depts["priya"])

    assert "Priya Raman" not in names(client.get(URL, {"q": "priya"}).json())
    assert "Gone Away" not in names(client.get(URL, {"q": "gone"}).json())


def test_returns_at_most_twenty_results(client_for, make_user, make_employee, depts):
    caller = make_employee(department=depts["eng"], employee_code="EMP-CALLER")
    for index in range(25):
        make_employee(
            user=make_user(first_name=f"Bulk{index}", last_name="Tester"),
            department=depts["eng"],
            employee_code=f"EMP-B{index:03d}",
        )

    payload = client_for(caller).get(URL, {"q": "bulk"}).json()

    assert payload["count"] == 20
    assert payload["limit"] == 20
    assert len(payload["results"]) == 20


def test_returns_only_identity_fields(client_for, org_two_depts):
    payload = client_for(org_two_depts["priya"]).get(URL, {"q": "vishak"}).json()
    row = payload["results"][0]

    assert set(row) == {
        "id",
        "employee_code",
        "full_name",
        "username",
        "department",
        "designation",
        "has_photo",
        "photo_version",
    }
    # Confidential employee fields must never leak through the autocomplete.
    for forbidden in ("email", "phone", "address", "emergency_contact_phone", "role", "manager", "is_active"):
        assert forbidden not in row
    assert row["department"]["name"] == "Engineering"


def test_empty_query_returns_nothing(client_for, org_two_depts):
    client = client_for(org_two_depts["priya"])
    assert client.get(URL, {"q": ""}).json()["results"] == []
    assert client.get(URL).json()["results"] == []


def test_caller_without_a_department_gets_no_results(client_for, org):
    """HR has no department in this fixture: the endpoint returns nothing rather than everyone."""
    response = client_for(org["hr"]).get(URL, {"q": "a"})

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_requires_authentication(anon):
    assert anon.get(URL, {"q": "a"}).status_code in (401, 403)


def test_requires_the_permission(client_for, make_user, make_employee, depts):
    from apps.accounts.models import Role

    role = Role.objects.create(code="NO_SEARCH", name="No search", level=5)
    user = make_user(role=role.code)
    caller = make_employee(user=user, department=depts["eng"])

    assert client_for(caller).get(URL, {"q": "a"}).status_code == 403


def test_is_rate_limited(client_for, org_two_depts, monkeypatch):
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"search": "2/min"})
    client = client_for(org_two_depts["priya"])

    assert client.get(URL, {"q": "vis"}).status_code == 200
    assert client.get(URL, {"q": "vis"}).status_code == 200
    throttled = client.get(URL, {"q": "vis"})
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "throttled"


def test_employee_directory_scope_is_unchanged(client_for, org_two_depts):
    """Regression: the new permission must not widen the existing employee list."""
    response = client_for(org_two_depts["priya"]).get("/api/employees/", {"page_size": 100})

    assert response.status_code == 200
    codes = [row["employee_code"] for row in response.json()["results"]]
    assert codes == ["EMP-0001"]  # only the caller's own record
