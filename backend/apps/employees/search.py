"""Department-scoped colleague lookup for the autocomplete.

Deliberately isolated from `apps.core.permissions.scope_queryset`: every other endpoint keeps
the existing own / team / all rule untouched. This endpoint has one narrow rule of its own —
"only people in my own department" — derived from the *server-side* employee record of the
caller, never from a request parameter.
"""

from django.db.models import Case, IntegerField, Q, Value, When

from .models import Employee

MAX_RESULTS = 20
MIN_QUERY_LENGTH = 1

# People who can be picked as a colleague: everyone currently employed.
ACTIVE_STATUSES = (
    Employee.Status.ACTIVE,
    Employee.Status.PROBATION,
    Employee.Status.NOTICE_PERIOD,
)


class NoDepartment(Exception):
    """The caller has no employee record or no department, so there is nothing to search."""


def _caller_department_id(viewer):
    employee = getattr(viewer, "employee", None)
    if employee is None or employee.department_id is None:
        raise NoDepartment
    return employee.department_id


def _identity_filter(terms):
    """Every term must appear in an identity field (name words, username or Employee ID)."""
    combined = Q()
    for term in terms:
        combined &= (
            Q(user__first_name__icontains=term)
            | Q(user__last_name__icontains=term)
            | Q(user__username__icontains=term)
            | Q(employee_code__icontains=term)
        )
    return combined


def _prefix_rank(terms):
    """Prefix matches rank first, so "vis" suggests Vishak before Viswanathan."""
    prefix = Q()
    for term in terms:
        prefix |= (
            Q(user__first_name__istartswith=term)
            | Q(user__last_name__istartswith=term)
            | Q(user__username__istartswith=term)
            | Q(employee_code__istartswith=term)
        )
    return Case(When(prefix, then=Value(0)), default=Value(1), output_field=IntegerField())


def search_colleagues(viewer, query, limit=MAX_RESULTS):
    """Colleagues in the caller's own department matching `query`.

    Returns an empty list when the caller has no department (never everyone's records).
    The caller's own record is excluded: this lookup exists to pick *another* person.
    """
    department_id = _caller_department_id(viewer)
    text = (query or "").strip().lstrip("@").strip()
    if len(text) < MIN_QUERY_LENGTH:
        return []

    terms = [term for term in text.split() if term]
    if not terms:
        return []

    queryset = (
        Employee.objects.select_related("user", "department", "designation")
        .filter(
            department_id=department_id,
            employment_status__in=ACTIVE_STATUSES,
            user__is_active=True,
        )
        .exclude(user=viewer)
        .filter(_identity_filter(terms))
        .annotate(_prefix_rank=_prefix_rank(terms))
        .order_by("_prefix_rank", "user__first_name", "user__last_name", "employee_code")
    )
    return list(queryset[: min(limit, MAX_RESULTS)])


def search_result(employee):
    """Only what the picker needs. No email, phone, address or other confidential field."""
    return {
        "id": employee.id,
        "employee_code": employee.employee_code,
        "full_name": employee.user.full_name,
        "username": employee.user.username,
        "department": (
            {"id": employee.department_id, "name": employee.department.name}
            if employee.department_id
            else None
        ),
        "designation": (
            {"id": employee.designation_id, "name": employee.designation.name}
            if employee.designation_id
            else None
        ),
        "has_photo": bool(employee.photo),
        "photo_version": employee.photo_version,
    }


def search_assignees(viewer, query, limit=MAX_RESULTS, *, team_only=False, for_history=False):
    """Everyone who can be given a task, in every department (callers hold `tasks.assign` or
    `tasks.manage`). Matches name, @username, Employee ID and department; every word must match.

    A single letter only looks at names: "a" should list people called A..., not everybody whose
    Employee ID or department contains the letter. Name matches always come first.

    `team_only`: direct reports of the viewer. `for_history`: whose tasks to look at, so people who
    left and the viewer are included.
    """
    terms = (query or "").strip().lstrip("@").split()
    if not terms:
        return []
    matches = Q()
    for term in terms:
        if len(term) == 1 and term.isalpha():
            matches &= (
                Q(user__first_name__icontains=term) | Q(user__last_name__icontains=term)
            )
        else:
            matches &= _identity_filter([term]) | Q(department__name__icontains=term)
    people = Employee.objects.select_related("user", "department", "designation", "manager").filter(matches)
    if not for_history:
        people = people.filter(employment_status__in=ACTIVE_STATUSES, user__is_active=True).exclude(user=viewer)
    if team_only:
        people = people.filter(Q(manager__user=viewer) | (Q(user=viewer) if for_history else Q()))
    return list(
        people
        .annotate(_rank=_name_rank(terms))
        .order_by("_rank", "user__first_name", "user__last_name", "employee_code")[: min(limit, MAX_RESULTS)]
    )


def _name_rank(terms):
    starts, contains = Q(), Q()
    for term in terms:
        starts |= (
            Q(user__first_name__istartswith=term)
            | Q(user__last_name__istartswith=term)
            | Q(user__username__istartswith=term)
            | Q(employee_code__iexact=term)
        )
        contains |= _identity_filter([term])
    return Case(
        When(starts, then=Value(0)), When(contains, then=Value(1)), default=Value(2), output_field=IntegerField()
    )
