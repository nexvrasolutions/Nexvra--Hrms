"""Owner policy since 2026-12-26: the inactivity limit is empty, so nobody is checked out (and no
overtime is stopped) for being inactive on the website. Everything else keeps working."""

import datetime
from importlib import import_module
from unittest import mock

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command

from apps.attendance.models import AttendanceRecord, NonWorkingPeriod, OvertimeSession
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.organization.models import CompanySettings

pytestmark = pytest.mark.django_db

DAY = datetime.date(2025, 3, 3)
WORK = (12.9716, 77.5946)
IDLE = {"idle_seconds": 20_000, "activity": [], "observed_seconds": 20_000}


def at(hour, minute=0, day=DAY):
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)


def call(client, method, path, moment, data=None):
    with mock.patch("django.utils.timezone.now", return_value=moment):
        return getattr(client, method)(f"/api/{path}", data or {}, format="json")


def reconcile(moment):
    with mock.patch("django.utils.timezone.now", return_value=moment):
        call_command("reconcile_attendance", "--quiet")


def record(org, who="alice"):
    return AttendanceRecord.objects.get(employee=org[who], date=DAY)


def test_the_rule_is_off_by_default(db):
    assert CompanySettings.get_solo().inactivity_timeout_minutes is None
    assert CompanySettings().inactivity_timeout_minutes is None


@pytest.mark.parametrize("who", ["alice", "manager", "hr", "super_admin"])
def test_nobody_is_checked_out_for_inactivity(org, client_for, who):
    client = client_for(org[who])
    assert call(client, "post", "attendance/check-in/", at(9)).status_code == 201
    # An idle page that keeps reporting, the scheduled job, a page load, and a closed browser.
    assert call(client, "post", "attendance/heartbeat/", at(9, 31), IDLE).data["changed"] is False
    reconcile(at(10, 5))
    assert call(client, "get", "attendance/today/", at(13)).data["record"]["check_out"] is None
    reconcile(at(17, 59))
    assert record(org, who).check_out is None
    assert not AuditLog.objects.filter(action="ATTENDANCE_AUTO_CHECKOUT").exists()
    assert not Notification.objects.filter(type="ATTENDANCE_AUTO_CHECKOUT").exists()
    assert not NonWorkingPeriod.objects.exists()
    # The employee's own check-out counts the whole day.
    assert call(client, "post", "attendance/check-out/", at(18)).status_code == 200
    rec = record(org, who)
    assert (rec.check_out, rec.checkout_reason, rec.worked_minutes) == (at(18), "MANUAL", 9 * 60)


def test_breaks_are_still_deducted_and_still_end_at_the_allowance(org, client_for):
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", "attendance/breaks/start/", at(12))
    reconcile(at(15))
    rec = record(org)
    assert rec.total_break_seconds == 3600 and rec.check_out is None
    call(alice, "post", "attendance/check-out/", at(18))
    assert record(org).worked_minutes == 8 * 60


def test_leaving_the_workplace_still_checks_out(org, client_for, configure):
    configure(workplace_latitude=WORK[0], workplace_longitude=WORK[1], geofence_radius_m=20)
    alice = client_for(org["alice"])
    here = {"latitude": WORK[0], "longitude": WORK[1], "accuracy": 10}
    assert call(alice, "post", "attendance/check-in/", at(9), here).status_code == 201
    call(alice, "post", "attendance/heartbeat/", at(11), {**IDLE, "location_status": "ok", **here})
    assert record(org).check_out is None  # idle but present
    away = {"location_status": "ok", "latitude": WORK[0] + 0.01, "longitude": WORK[1], "accuracy": 10}
    call(alice, "post", "attendance/heartbeat/", at(12), {**IDLE, **away})
    assert record(org).checkout_reason == "GEO_FENCE_EXIT"


def test_overtime_runs_until_the_employee_ends_it(org, client_for, configure):
    configure(overtime_requires_approval=False)
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", "attendance/check-out/", at(17))
    res = call(alice, "post", "attendance/overtime/request/", at(17, 5), {
        "task_ids": [], "use_other_reason": True, "other_reason": "Production incident follow-up work",
        "work_description": "Fix the production incident.", "declaration_confirmed": True})
    assert res.status_code == 201, res.data
    reconcile(at(19))
    assert OvertimeSession.objects.get().status == "ACTIVE"
    assert call(alice, "post", "attendance/overtime/end/", at(19, 5)).status_code == 200
    assert OvertimeSession.objects.get().duration_seconds == 2 * 3600


def test_an_earlier_inactivity_check_out_can_still_be_resumed_with_approval(org, client_for, configure):
    """Checked out while the rule was on; the rule is then switched off."""
    configure(inactivity_timeout_minutes=30)
    alice, hr = client_for(org["alice"]), client_for(org["hr"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", "attendance/heartbeat/", at(9, 31), IDLE)
    assert record(org).check_out == at(9, 30)
    configure(inactivity_timeout_minutes=None)
    assert call(alice, "post", "attendance/check-in/", at(10)).data["error"]["code"] == "resume_required"
    res = call(alice, "post", "attendance/resume-requests/", at(10), {"reason": "I was working on paper files."})
    pk = res.data["state"]["resume_request"]["id"]
    assert call(alice, "post", f"attendance/resume-requests/{pk}/approve/", at(10, 5)).status_code == 403
    assert call(hr, "post", f"attendance/resume-requests/{pk}/approve/", at(10, 5)).status_code == 200
    assert call(alice, "post", "attendance/check-in/", at(10, 30)).status_code == 201
    call(alice, "post", "attendance/check-out/", at(17, 30))
    rec = record(org)
    assert rec.total_non_working_seconds == 3600 and rec.worked_minutes == 7 * 60 + 30


def test_a_forgotten_check_out_stays_open_for_hr_and_does_not_block_the_next_day(org, client_for):
    alice, hr = client_for(org["alice"]), client_for(org["hr"])
    tuesday = DAY + datetime.timedelta(days=1)
    call(alice, "post", "attendance/check-in/", at(9))
    reconcile(at(8, day=tuesday))
    assert record(org).check_out is None and record(org).worked_minutes is None  # no invented hours
    assert call(alice, "post", "attendance/check-in/", at(9, day=tuesday)).status_code == 201
    # A company meeting still starts for everyone and pauses only the current day.
    res = call(hr, "post", "attendance/meetings/", at(9, 30, day=tuesday), {"title": "All hands", "kind": "OVERALL"})
    assert res.status_code == 201, res.data
    assert call(hr, "post", f"attendance/meetings/{res.data['id']}/start/", at(10, day=tuesday)).status_code == 200
    assert call(hr, "post", f"attendance/meetings/{res.data['id']}/end/", at(11, day=tuesday)).status_code == 200
    assert record(org).total_meeting_seconds == 0
    assert call(alice, "post", "attendance/check-out/", at(17, day=tuesday)).status_code == 200
    # HR enters the real time for Monday; the employee cannot.
    fix = {"check_out": at(18).isoformat(), "remarks": "Forgot to check out"}
    url = f"attendance/{record(org).pk}/"
    assert call(alice, "patch", url, at(12, day=tuesday), fix).status_code == 403
    assert call(hr, "patch", url, at(12, day=tuesday), fix).status_code == 200
    assert record(org).worked_minutes == 9 * 60


def test_a_meeting_is_never_recorded_on_a_forgotten_earlier_day(org, client_for):
    alice, hr = client_for(org["alice"]), client_for(org["hr"])
    tuesday = DAY + datetime.timedelta(days=1)
    call(alice, "post", "attendance/check-in/", at(9))  # Monday, never checked out
    meeting = {"title": "All hands", "kind": "OVERALL"}
    pk = call(hr, "post", "attendance/meetings/", at(8, day=tuesday), meeting).data["id"]
    call(hr, "post", f"attendance/meetings/{pk}/start/", at(8, 30, day=tuesday))
    assert call(alice, "post", "attendance/check-in/", at(9, day=tuesday)).status_code == 201  # joins it
    call(hr, "post", f"attendance/meetings/{pk}/end/", at(10, day=tuesday))
    assert record(org).total_meeting_seconds == 0
    assert AttendanceRecord.objects.get(employee=org["alice"], date=tuesday).total_meeting_seconds == 3600


def test_hr_can_switch_the_rule_on_and_off_but_zero_is_refused(org, client_for):
    hr = client_for(org["hr"])
    for value, status in ((0, 400), (4, 400), (60, 200), (None, 200)):
        res = hr.patch("/api/settings/", {"inactivity_timeout_minutes": value}, format="json")
        assert res.status_code == status, value
    assert CompanySettings.get_solo().inactivity_timeout_minutes is None
    assert client_for(org["alice"]).patch(
        "/api/settings/", {"inactivity_timeout_minutes": 30}, format="json").status_code == 403


def test_the_migration_only_clears_the_limit(org, client_for, configure):
    configure(inactivity_timeout_minutes=30, break_allowance_minutes=45)
    alice = client_for(org["alice"])
    call(alice, "post", "attendance/check-in/", at(9))
    call(alice, "post", "attendance/heartbeat/", at(9, 31), IDLE)
    settings_before = CompanySettings.objects.values().get()
    records_before = list(AttendanceRecord.objects.values())
    import_module("apps.organization.migrations.0007_inactivity_check_out_off").forwards(django_apps, None)
    assert CompanySettings.objects.values().get() == {**settings_before, "inactivity_timeout_minutes": None}
    assert list(AttendanceRecord.objects.values()) == records_before
