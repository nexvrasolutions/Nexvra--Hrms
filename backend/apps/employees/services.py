from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.accounts import devices
from apps.accounts import services as account_services
from apps.accounts.models import User
from apps.accounts.rbac import EMPLOYEE
from apps.audit import services as audit
from apps.organization.models import CompanySettings

from .models import Employee

EMPLOYEE_AUDIT_FIELDS = [
    "employee_code",
    "phone",
    "joining_date",
    "exit_date",
    "department_id",
    "designation_id",
    "manager_id",
    "employment_type",
    "employment_status",
    "address",
    "emergency_contact_name",
    "emergency_contact_phone",
    "emergency_contact_relation",
]
USER_AUDIT_FIELDS = ["email", "username", "first_name", "last_name", "role_id", "is_active"]


@transaction.atomic
def create_employee(request, data):
    actor = request.user
    data = dict(data)
    role = data.pop("role")
    account_services.assert_can_assign_role(actor, role)
    if role.code != EMPLOYEE:
        devices.require_recent_password(request)
    password = data.pop("initial_password", "") or None
    user_fields = {f: data.pop(f) for f in ("email", "username", "first_name", "last_name", "is_active") if f in data}
    if data.get("employment_status") == Employee.Status.EXITED and CompanySettings.get_solo().deactivate_user_on_exit:
        user_fields["is_active"] = False  # a record of somebody who already left
    user = User.objects.create_user(password=password, role=role, **user_fields)
    employee = Employee.objects.create(user=user, **data)
    if not password and user.is_active:
        account_services.send_password_setup_email(user, reset=False)
    audit.record(
        request,
        "EMPLOYEE_CREATED",
        obj=employee,
        changes=audit.snapshot(employee, EMPLOYEE_AUDIT_FIELDS),
        metadata={"email": user.email, "role": role.code},
    )
    return employee


def _is_sensitive(employee, data):
    """Changes that decide who can sign in, or with which rights."""
    user = employee.user
    status = data.get("employment_status", employee.employment_status)
    return (
        any(data.get(field, getattr(user, field)) != getattr(user, field) for field in ("role", "is_active", "email"))
        or (status == Employee.Status.EXITED) != (employee.employment_status == Employee.Status.EXITED)
    )


@transaction.atomic
def update_employee(request, employee, data):
    actor = request.user
    data = dict(data)
    user = employee.user
    account_services.assert_can_edit_user(actor, user, data.get("role"), data.get("is_active"))

    if user.pk != actor.pk and _is_sensitive(employee, data):
        devices.require_recent_password(request)

    before = {
        **audit.snapshot(employee, EMPLOYEE_AUDIT_FIELDS),
        **audit.snapshot(user, USER_AUDIT_FIELDS),
    }
    for field in ("email", "username", "first_name", "last_name", "role", "is_active"):
        if field in data:
            setattr(user, field, data.pop(field))
    for field, value in data.items():
        setattr(employee, field, value)

    exited = Employee.Status.EXITED
    left = employee.employment_status == exited and before["employment_status"] != exited
    if left and user.pk == actor.pk:
        raise ValidationError({"employment_status": ["Another administrator must record your own exit."]})
    if left and CompanySettings.get_solo().deactivate_user_on_exit:
        user.is_active = False

    user.save()
    employee.save()
    if left:
        devices.revoke_all(user, "EMPLOYEE_EXITED", by=actor)
    after = {**audit.snapshot(employee, EMPLOYEE_AUDIT_FIELDS), **audit.snapshot(user, USER_AUDIT_FIELDS)}
    audit.record(request, "EMPLOYEE_UPDATED", obj=employee, changes=audit.diff(before, after))
    return employee


@transaction.atomic
def self_update(request, employee, data):
    before = audit.snapshot(employee, list(data))
    for field, value in data.items():
        setattr(employee, field, value)
    employee.save()
    audit.record(request, "EMPLOYEE_SELF_UPDATED", obj=employee, changes=audit.diff(before, dict(data)))
    return employee
