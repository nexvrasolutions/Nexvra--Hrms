"""Forgotten overtime: a session still running at 23:59 company time is closed at exactly 23:59,
once, whenever the server gets to it, and HR / Admin are told."""

import datetime
import threading
import uuid
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.db import connection

from apps.attendance import activity
from apps.attendance.models import AttendanceRecord, OvertimeSession
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.payroll.models import PayComponent, Payslip, SalaryStructure, SalaryStructureItem

pytestmark = pytest.mark.django_db

DAY = datetime.date(2025, 3, 3)
NEXT = DAY + datetime.timedelta(days=1)
IST = ZoneInfo("Asia/Kolkata")
DECLARATION = {"task_ids": [], "use_other_reason": True, "other_reason": "Production incident follow-up work",
               "work_description": "Fix the production incident.", "declaration_confirmed": True}


@pytest.fixture(autouse=True)
def _company(settings, configure, db):
    settings.TIME_ZONE = "Asia/Kolkata"  # the production default; the company timezone field is empty
    configure(overtime_requires_approval=False)


def at(hour, minute=0, day=DAY, second=0, tz=IST):
    return datetime.datetime.combine(day, datetime.time(hour, minute, second), tzinfo=tz)


def call(client, method, path, moment, data=None):
    with mock.patch("django.utils.timezone.now", return_value=moment.astimezone(datetime.UTC)):
        return getattr(client, method)(f"/api/attendance/{path}", data or {}, format="json")


def reconcile(moment):
    with mock.patch("django.utils.timezone.now", return_value=moment.astimezone(datetime.UTC)):
        call_command("reconcile_attendance", "--quiet")


def start(client, moment=None, tz=IST, day=DAY):
    """Normal day 09:00-18:00, then overtime from `moment` (default 20:00)."""
    assert call(client, "post", "check-in/", at(9, tz=tz, day=day)).status_code == 201
    assert call(client, "post", "check-out/", at(18, tz=tz, day=day)).status_code == 200
    res = call(client, "post", "overtime/request/", moment or at(20, tz=tz, day=day), DECLARATION)
    assert res.status_code == 201, res.data
    return OvertimeSession.objects.latest("id")


def closed(session):
    session.refresh_from_db()
    return session.status, session.end_reason, session.ended_at, session.duration_seconds


FORGOTTEN = ("AUTO_STOPPED", "DAY_END_CUTOFF", at(23, 59), 3 * 3600 + 59 * 60)


def test_normal_overtime_check_out_is_unchanged(org, client_for):
    alice = client_for(org["alice"])
    session = start(alice)
    reconcile(at(21))
    assert call(alice, "post", "overtime/end/", at(22, 30)).status_code == 200
    reconcile(at(0, 1, NEXT))
    assert closed(session) == ("COMPLETED", "MANUAL", at(22, 30), 9000)
    assert not Notification.objects.filter(type="OVERTIME_AUTO_STOPPED").exists()


def test_forgotten_overtime_is_closed_at_the_cutoff_not_before(org, client_for):
    session = start(client_for(org["alice"]))
    reconcile(at(23, 58, second=59))
    assert closed(session)[0] == "ACTIVE"
    reconcile(at(23, 59))
    assert closed(session) == FORGOTTEN
    assert session.ended_at.astimezone(IST).date() == session.date == DAY


def test_normal_attendance_is_untouched(org, client_for):
    start(client_for(org["alice"]))
    before = AttendanceRecord.objects.values().get()
    reconcile(at(0, 1, NEXT))
    assert AttendanceRecord.objects.values().get() == before


@pytest.mark.parametrize("late", [at(0, 1, NEXT), at(9, 0, NEXT), at(9, 0, DAY + datetime.timedelta(days=5))])
def test_missed_jobs_and_restarts_record_the_same_end(org, client_for, late):
    """Server or scheduler down at midnight: the first run afterwards records 23:59, not "now"."""
    session = start(client_for(org["alice"]))
    reconcile(late)
    assert closed(session) == FORGOTTEN


@pytest.mark.parametrize("path,data", [
    ("today/", None),
    ("heartbeat/", {"idle_seconds": 0, "activity": [0], "observed_seconds": 5}),
    ("check-in/", {}),
])
def test_without_any_scheduler_the_next_visit_closes_it(org, client_for, path, data):
    alice = client_for(org["alice"])
    session = start(alice)
    res = call(alice, "get" if data is None else "post", path, at(9, 0, NEXT), data)
    assert res.status_code in (200, 201), res.data
    assert closed(session) == FORGOTTEN


def test_repeated_jobs_and_requests_close_it_once(org, client_for):
    alice = client_for(org["alice"])
    session = start(alice)
    for moment in (at(23, 59), at(23, 59, second=30), at(0, 1, NEXT), at(9, 0, NEXT)):
        reconcile(moment)
    call(alice, "get", "today/", at(9, 1, NEXT))
    late_end = call(alice, "post", "overtime/end/", at(9, 2, NEXT))
    assert late_end.status_code == 409 and "already closed automatically at 11:59 PM" in str(late_end.data)
    assert closed(session) == FORGOTTEN
    assert AuditLog.objects.filter(action="OVERTIME_AUTO_STOPPED").count() == 1
    assert Notification.objects.filter(type="OVERTIME_AUTO_STOPPED", recipient=org["hr"].user).count() == 1


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_jobs_running_at_the_same_moment_close_it_once(org, client_for):
    session = start(client_for(org["alice"]))
    barrier, results, errors = threading.Barrier(4), [], []

    def job():
        try:
            barrier.wait(timeout=10)
            results.append(activity.reconcile_all(now=at(0, 1, NEXT))["overtime_stopped"])
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=job) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    assert not errors and sorted(results) == [0, 0, 0, 1]
    assert closed(session) == FORGOTTEN
    assert AuditLog.objects.filter(action="OVERTIME_AUTO_STOPPED").count() == 1
    assert Notification.objects.filter(type="OVERTIME_AUTO_STOPPED", recipient=org["hr"].user).count() == 1


def test_ending_it_exactly_when_the_day_closes_never_passes_the_cutoff(org, client_for):
    """The end request reaches the handler after 23:59 while the session still counts as running."""
    alice = client_for(org["alice"])
    session = start(alice)
    with mock.patch("apps.attendance.views.settle_rules"):
        assert call(alice, "post", "overtime/end/", at(0, 0, NEXT, second=5)).status_code == 200
    assert closed(session) == FORGOTTEN


def test_overtime_cannot_start_between_the_cutoff_and_midnight(org, client_for):
    alice = client_for(org["alice"])
    call(alice, "post", "check-in/", at(9))
    call(alice, "post", "check-out/", at(18))
    assert call(alice, "post", "overtime/request/", at(23, 59, second=30), DECLARATION).status_code == 409
    assert not OvertimeSession.objects.exists()


def test_the_next_days_overtime_is_not_blocked(org, client_for):
    alice = client_for(org["alice"])
    first = start(alice)
    second = start(alice, day=NEXT)
    assert closed(first) == FORGOTTEN
    assert second.pk != first.pk and closed(second)[0] == "ACTIVE" and second.date == NEXT


def test_it_is_recorded_and_hr_and_admin_are_notified(org, client_for):
    session = start(client_for(org["alice"]))
    reconcile(at(0, 1, NEXT))
    log = AuditLog.objects.get(action="OVERTIME_AUTO_STOPPED")
    assert log.actor is None and log.metadata["reason"] == "DAY_END_CUTOFF"
    assert log.metadata["duration_seconds"] == FORGOTTEN[3]
    notes = Notification.objects.filter(type="OVERTIME_AUTO_STOPPED", entity_id=str(session.pk))
    assert set(notes.values_list("recipient_id", flat=True)) == {
        org["alice"].user_id, org["hr"].user_id, org["super_admin"].user_id}
    message = notes.get(recipient=org["hr"].user).message
    assert "11:59 PM on 03 Mar 2025" in message and "3h 59m" in message
    row = client_for(org["hr"]).get(f"/api/attendance/overtime/{session.pk}/").data
    assert (row["status"], row["end_reason"], row["duration_seconds"]) == (FORGOTTEN[0], FORGOTTEN[1], FORGOTTEN[3])


def test_hr_who_forgets_gets_the_employee_notice_only(org, client_for):
    start(client_for(org["hr"]))
    reconcile(at(0, 1, NEXT))
    assert Notification.objects.get(type="OVERTIME_AUTO_STOPPED", recipient=org["hr"].user).title.startswith("Your ")


@pytest.mark.parametrize("name", ["America/New_York", "Asia/Tokyo", "UTC"])
def test_the_configured_company_timezone_decides(org, client_for, configure, name):
    configure(timezone=name)
    tz = ZoneInfo(name)
    session = start(client_for(org["alice"]), tz=tz)
    reconcile(at(23, 58, tz=tz))
    assert closed(session)[0] == "ACTIVE"
    reconcile(at(6, 0, NEXT, tz=tz))
    assert closed(session) == ("AUTO_STOPPED", "DAY_END_CUTOFF", at(23, 59, tz=tz), 3 * 3600 + 59 * 60)


def test_clock_change_day_counts_real_time(org, client_for, configure):
    """New York, 2025-11-02: 01:00-02:00 happens twice. Overtime 00:30-23:59 is 24 h 29 min long."""
    configure(timezone="America/New_York")
    tz, day = ZoneInfo("America/New_York"), datetime.date(2025, 11, 2)
    alice = client_for(org["alice"])
    call(alice, "post", "check-in/", at(0, 5, day, tz=tz))
    call(alice, "post", "check-out/", at(0, 20, day, tz=tz))
    assert call(alice, "post", "overtime/request/", at(0, 30, day, tz=tz), DECLARATION).status_code == 201
    reconcile(at(3, 0, day + datetime.timedelta(days=1), tz=tz))
    assert OvertimeSession.objects.get().duration_seconds == (24 * 60 + 29) * 60


def test_with_the_inactivity_limit_on_the_earlier_end_wins(org, client_for, configure):
    session = start(client_for(org["alice"]))
    late = start(client_for(org["bob"]), at(23, 45))
    configure(inactivity_timeout_minutes=30)  # after the idle test day, which it would check out
    reconcile(at(9, 0, NEXT))
    assert closed(session) == ("AUTO_STOPPED", "OVERTIME_INACTIVITY_TIMEOUT", at(20, 30), 1800)
    reconcile(at(9, 0, NEXT))
    assert closed(late) == ("AUTO_STOPPED", "DAY_END_CUTOFF", at(23, 59), 14 * 60)


def sync(client, moment, occurred, kind="OVERTIME_END"):
    event = {"id": str(uuid.uuid4()), "type": kind, "occurred_at": occurred.isoformat()}
    res = call(client, "post", "sync/", moment, {"events": [event]})
    assert res.status_code == 200, res.data
    return res.data["results"][0]["status"]


def test_an_offline_end_synchronised_after_midnight_keeps_its_real_time(org, client_for):
    alice = client_for(org["alice"])
    session = start(alice)
    reconcile(at(0, 1, NEXT))
    assert sync(alice, at(8, 0, NEXT), at(22)) == "APPLIED"
    assert closed(session) == ("COMPLETED", "MANUAL", at(22), 7200)
    correction = Notification.objects.get(type="OVERTIME_COMPLETED", recipient=org["hr"].user)
    assert "corrected" in correction.title and "2h 00m" in correction.message
    assert AuditLog.objects.get(action="OVERTIME_COMPLETED").metadata["replaced_automatic_end"]
    reconcile(at(8, 2, NEXT))
    assert closed(session)[3] == 7200


def test_an_offline_end_from_the_next_day_cannot_extend_it(org, client_for):
    alice = client_for(org["alice"])
    session = start(alice)
    assert sync(alice, at(8, 0, NEXT), at(7, 0, NEXT)) == "APPLIED"  # not closed yet: closed at 23:59
    assert closed(session) == FORGOTTEN
    assert sync(alice, at(8, 5, NEXT), at(7, 30, NEXT)) == "CONFLICT"
    assert closed(session) == FORGOTTEN


def test_payroll_is_not_affected_by_forgotten_overtime(org, client_for):
    """Payslips come from the salary structure; overtime pay is not part of the system. The
    recorded duration HR uses is the corrected one, and the payslip totals do not move."""
    base = PayComponent.objects.create(name="Test Base", code="TBASE", kind="EARNING")
    for who in ("alice", "bob"):
        structure = SalaryStructure.objects.create(employee=org[who], effective_from=datetime.date(2025, 1, 1))
        SalaryStructureItem.objects.create(structure=structure, component=base, amount=Decimal("1000.00"))
    session = start(client_for(org["alice"]))
    reconcile(at(9, 0, NEXT))
    hr = client_for(org["hr"])
    run = hr.post("/api/payroll/runs/", {"year": 2025, "month": 3}, format="json").data["id"]
    assert hr.post(f"/api/payroll/runs/{run}/generate/").status_code == 200
    pay = dict(Payslip.objects.filter(run_id=run).values_list("employee_id", "net_pay"))
    assert pay[org["alice"].pk] == pay[org["bob"].pk] == Decimal("1000.00")
    assert hr.get(f"/api/attendance/overtime/{session.pk}/").data["duration_seconds"] == FORGOTTEN[3]
