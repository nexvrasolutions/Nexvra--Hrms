"""Performance figures against hand-calculated examples (March 2025: 21 weekdays; UTC company time)."""

import datetime
import io
from unittest import mock

import pytest
from django.core.management import call_command
from openpyxl import load_workbook

from apps.attendance.models import AttendanceRecord, OvertimeSession
from apps.audit.models import AuditLog
from apps.leaves.models import LeaveRequest, LeaveType
from apps.organization.models import Department, Holiday
from apps.performance import badges, metrics, services
from apps.performance.models import BadgeAward, BadgeCategory, MonthlyReport
from apps.tasks.models import Task, TaskCategory, TaskTimeEntry

pytestmark = pytest.mark.django_db
D = datetime.date
MAR, APR1 = D(2025, 3, 1), datetime.datetime(2025, 4, 1, 6, tzinfo=datetime.UTC)
Q = {"year": 2025, "month": 3}


def at(day, hour, minute=0):
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=datetime.UTC)


def weekdays(start, end):
    days = [start + datetime.timedelta(days=i) for i in range((end - start).days + 1)]
    return [d for d in days if d.weekday() < 5]


@pytest.fixture(autouse=True)
def _rules(configure, db):
    configure(working_days=[0, 1, 2, 3, 4], work_start_time=datetime.time(9), work_end_time=datetime.time(18),
              late_grace_minutes=10)


@pytest.fixture
def now():
    """Company time: 1 April 2025, so March is finished. Call it to move the clock."""
    with mock.patch("django.utils.timezone.now", return_value=APR1) as clock:
        yield lambda moment: setattr(clock, "return_value", moment)


def attend(emp, day, start=(9, 0), end=(18, 0), **extra):
    return AttendanceRecord.objects.create(
        employee=emp, date=day, check_in=at(day, *start), check_out=at(day, *end) if end else None,
        is_late=start > (9, 10), **extra)


def leave(emp, start, end=None, half=None, status="APPROVED"):
    kind, _ = LeaveType.objects.get_or_create(name="Casual", code="CL")
    return LeaveRequest.objects.create(
        employee=emp, leave_type=kind, start_date=start, end_date=end or start, is_half_day=bool(half),
        half_day_period=half or "", days="0.5" if half else (end or start).toordinal() - start.toordinal() + 1,
        leave_year=2025, status=status)


def task(emp, created=None, done=None, due=None, review="", category=None, complexity="", minutes=None, title="T"):
    t = Task.objects.create(
        title=title, assigned_to=emp, due_date=due, category=category, complexity=complexity, review_status=review,
        status="COMPLETED" if done else "PENDING", completed_at=done, time_tracked=minutes is not None)
    Task.objects.filter(pk=t.pk).update(created_at=created or at(D(2025, 3, 3), 9))
    if minutes is not None:
        TaskTimeEntry.objects.create(task=t, employee=emp, started_at=done - datetime.timedelta(minutes=minutes),
                                     ended_at=done, end_reason="COMPLETED")
    return t


def figures(client, emp=None, **params):
    res = client.get("/api/performance/overview/", {**Q, **params})
    assert res.status_code == 200, res.data
    rows = {r["employee"]["id"]: r["figures"] for r in res.data["results"]}
    return rows[emp.pk] if emp else res.data


# --- monthly calculations --------------------------------------------------------------


def test_a_month_calculated_by_hand(org, client_for, now):
    alice = org["alice"]
    Holiday.objects.create(date=D(2025, 3, 14), name="Holi")
    Holiday.objects.create(date=D(2025, 3, 31), name="Optional day", is_optional=True)
    leave(alice, D(2025, 3, 10), D(2025, 3, 11))
    leave(alice, D(2025, 3, 12), half="FIRST")
    leave(alice, D(2025, 3, 17), status="PENDING")
    leave(alice, D(2025, 3, 18), status="REJECTED")
    skip = {D(2025, 3, 10), D(2025, 3, 11), D(2025, 3, 14), D(2025, 3, 17), D(2025, 3, 18)}
    for d in weekdays(MAR, D(2025, 3, 31)):
        if d in skip:
            continue
        start = {D(2025, 3, 4): (9, 30), D(2025, 3, 12): (14, 0), D(2025, 3, 5): (9, 10)}.get(d, (9, 0))
        attend(alice, d, start, {D(2025, 3, 6): (16, 0)}.get(d, (18, 0)),
               total_break_seconds=3600 if d == D(2025, 3, 3) else 0)
    attend(alice, D(2025, 3, 8), (10, 0), (12, 0))  # Saturday: extra, never late or early
    f = figures(client_for(org["super_admin"]), alice)
    assert f["scheduled_days"] == 20  # 21 weekdays - 1 holiday (the optional one does not count)
    assert (f["present_days"], f["extra_days"], f["absent_days"], f["leave_days"]) == (17, 1, 2, 2.5)
    assert (f["late_arrivals"], f["early_departures"]) == (1, 1)  # half-day leave morning is excused
    # 16 weekdays: 13 x 9h, minus 1 h break; 8.5 h; 4 h; 7 h; + Saturday 2 h
    assert f["worked_minutes"] == (12 * 9 * 60 + 8 * 60) + 510 + 240 + (8 * 60 + 50) + 420 + 120 - 9 * 60
    assert f["attendance_rate"] == round(100 * 16 / 18, 1)
    assert f["punctuality_rate"] == round(100 * 15 / 16, 1)


def test_without_working_days_absence_is_unknown_not_zero(org, client_for, configure, now):
    configure(working_days=None, work_end_time=None, late_grace_minutes=None)
    attend(org["alice"], D(2025, 3, 3))
    data = figures(client_for(org["hr"]))
    f = next(r["figures"] for r in data["results"] if r["employee"]["id"] == org["alice"].pk)
    assert data["rules"] == {"working_days": False, "late": False, "early": False}
    for key in ("scheduled_days", "absent_days", "late_arrivals", "early_departures", "attendance_rate",
                "punctuality_rate", "score"):
        assert f[key] is None, key
    assert f["present_days"] == 1


def test_days_before_the_system_was_used_or_the_person_joined_are_not_absences(org, client_for, make_employee, now):
    attend(org["alice"], D(2025, 3, 24))  # first record in the company
    new = make_employee(joining_date=D(2025, 3, 27))
    rows = client_for(org["hr"])
    assert figures(rows, org["alice"])["absent_days"] == 5
    assert figures(rows, new)["absent_days"] == 3 and figures(rows, new)["scheduled_days"] == 3


def test_a_forgotten_check_out_has_no_invented_hours(org, client_for, now):
    attend(org["alice"], D(2025, 3, 3), end=None)
    f = figures(client_for(org["hr"]), org["alice"])
    assert (f["worked_minutes"], f["missing_check_outs"], f["present_days"], f["early_departures"]) == (0, 1, 1, 0)


def test_overtime_is_totalled_and_never_counted_twice(org, client_for, now):
    alice, d = org["alice"], D(2025, 3, 3)
    attend(alice, d)
    for start, end in ((18, 20), (21, 22)):
        OvertimeSession.objects.create(employee=alice, date=d, started_at=at(d, start), ended_at=at(d, end),
                                       duration_seconds=(end - start) * 3600, status="COMPLETED")
    OvertimeSession.objects.create(employee=alice, date=d, status="REJECTED")
    hr = client_for(org["hr"])
    f = figures(hr, alice)
    assert (f["overtime_sessions"], f["overtime_minutes"], f["worked_minutes"]) == (2, 180, 540)
    # HR corrects the check-out to 19:00: that hour is attendance now, not overtime as well.
    AttendanceRecord.objects.update(check_out=at(d, 19))
    f = figures(hr, alice)
    assert (f["overtime_minutes"], f["worked_minutes"]) == (120, 600)


def test_task_figures(org, client_for, now):
    alice, d = org["alice"], D(2025, 3, 5)
    attend(alice, d)
    cat = TaskCategory.objects.create(name="Support")
    task(alice, done=at(d, 11), due=at(d, 12), review="APPROVED", category=cat, complexity="HIGH", minutes=60)
    task(alice, done=at(d, 11, 30), due=at(d, 10), review="NEEDS_IMPROVEMENT", category=cat, complexity="LOW",
         minutes=60)
    task(alice, done=at(d, 15))  # no timing
    task(alice, due=at(D(2025, 3, 20), 9))  # overdue at the end of March
    task(alice, due=at(D(2025, 4, 10), 9))  # pending
    task(alice, created=at(D(2025, 2, 3), 9), done=at(D(2025, 2, 4), 9))  # closed before March
    cancelled = task(alice)
    Task.objects.filter(pk=cancelled.pk).update(status="CANCELLED", cancelled_at=at(d, 9))
    f = figures(client_for(org["hr"]), alice)
    assert (f["tasks_assigned"], f["tasks_completed"], f["tasks_pending"], f["tasks_overdue"]) == (5, 3, 2, 1)
    assert (f["tasks_timed"], f["avg_task_seconds"]) == (2, 3600)
    assert f["task_minutes"] == 90  # 10:00-11:00 and 10:30-11:30 overlap
    assert f["completion_rate"] == round(100 * 6 / 8, 1)  # weights 3+1+2 done, 2 overdue
    assert f["on_time_rate"] == round(100 * 3 / 6, 1)
    assert f["quality_rate"] == 75.0
    data = figures(client_for(org["hr"]), category=cat.pk)
    assert data["totals"]["tasks_completed"] == 2 and len(data["categories"]) == 1


def test_a_past_month_shows_tasks_as_they_stood_then(org, client_for, now):
    attend(org["alice"], D(2025, 3, 3))
    task(org["alice"], due=at(D(2025, 3, 20), 9), done=at(D(2025, 4, 1), 5))
    f = figures(client_for(org["hr"]), org["alice"])
    assert (f["tasks_completed"], f["tasks_pending"], f["tasks_overdue"]) == (0, 1, 1)


def test_month_boundaries_use_company_time(org, client_for, configure, now):
    configure(timezone="Asia/Kolkata")
    attend(org["alice"], D(2025, 3, 3))
    task(org["alice"], done=at(D(2025, 3, 31), 19))  # 1 April, 00:30 in India
    hr = client_for(org["hr"])
    assert figures(hr, org["alice"])["tasks_completed"] == 0
    assert figures(hr, org["alice"], month=4)["tasks_completed"] == 1


# --- dashboard filters and access ------------------------------------------------------


def test_overview_filters_departments_and_series(org, client_for, now):
    for who, days in (("alice", 2), ("bob", 1), ("carol", 1)):
        for d in weekdays(D(2025, 3, 3), D(2025, 3, 31))[:days]:
            attend(org[who], d)
    admin = client_for(org["super_admin"])
    data = figures(admin)
    assert data["employees"] == 7 and data["totals"]["present_days"] == 4
    names = [d["department"] and d["department"]["name"] for d in data["departments"]]
    assert names == ["Engineering", None] and data["departments"][0]["present_days"] == 3
    assert figures(admin, department=org["department"].pk)["employees"] == 3
    assert figures(admin, designation=org["designation"].pk)["employees"] == 2
    assert figures(admin, employee=org["bob"].pk)["totals"]["worked_minutes"] == 540
    ranged = admin.get("/api/performance/overview/", {
        "date_from": "2025-03-03", "date_to": "2025-03-04", "granularity": "week"}).data
    assert len(ranged["attendance"]) == 1 and ranged["attendance"][0]["present"] == 4
    trend = admin.get("/api/performance/trends/", {**Q, "months": 3}).data["results"]
    assert [(t["year"], t["month"]) for t in trend] == [(2025, 3)]  # nothing before attendance began


@pytest.mark.parametrize("params", [
    {"month": 13}, {"year": "abc"}, {"department": "1 or 1=1"}, {"granularity": "hour"}, {"date_from": "2025-03-01"},
    {"date_from": "2025-03-05", "date_to": "2025-03-01"}, {"date_from": "2020-01-01", "date_to": "2025-03-01"},
])
def test_bad_filters_are_refused(org, client_for, params):
    assert client_for(org["hr"]).get("/api/performance/overview/", params).status_code == 400


def test_visibility_per_role(org, client_for, now):
    Department.objects.filter(pk=org["department"].pk).update(head=org["other_manager"])
    people = lambda who: {r["employee"]["id"] for r in figures(client_for(org[who]))["results"]}  # noqa: E731
    pk = lambda *names: {org[n].pk for n in names}  # noqa: E731
    everyone = pk("super_admin", "hr", "manager", "other_manager", "alice", "bob", "carol")
    assert people("super_admin") == people("hr") == everyone
    assert people("manager") == pk("manager", "alice", "bob")
    # Heads Engineering (manager, alice, bob) and has carol as a direct report.
    assert people("other_manager") == pk("other_manager", "manager", "alice", "bob", "carol")


PATHS = ["", "streak/", "day/?date=2025-03-03", "report/?year=2025&month=3"]


@pytest.mark.parametrize("path", PATHS)
def test_an_employee_reaches_only_their_own_data(org, client_for, anon, now, path):
    alice = client_for(org["alice"])
    assert alice.get(f"/api/performance/employees/{org['alice'].pk}/{path}").status_code == 200
    assert alice.get(f"/api/performance/me/{path}").status_code == 200
    for other in ("bob", "manager", "hr"):
        assert alice.get(f"/api/performance/employees/{org[other].pk}/{path}").status_code == 404
    assert client_for(org["manager"]).get(f"/api/performance/employees/{org['carol'].pk}/{path}").status_code == 404
    assert client_for(org["manager"]).get(f"/api/performance/employees/{org['alice'].pk}/{path}").status_code == 200
    assert anon.get(f"/api/performance/employees/{org['alice'].pk}/{path}").status_code in (401, 403)


def test_employees_cannot_open_company_screens_or_change_anything(org, client_for):
    alice, manager, hr = (client_for(org[w]) for w in ("alice", "manager", "hr"))
    for url in ("overview/", "trends/", "monthly/", "monthly/?export=pdf", "categories/"):
        assert alice.get(f"/api/performance/{url}").status_code == 403, url
    for client in (alice, manager, hr):
        assert client.post("/api/performance/monthly/recalculate/", Q, format="json").status_code == 403
        assert client.post("/api/performance/categories/", {"name": "x", "criteria": []}, format="json"
                           ).status_code == 403


def test_a_managers_filter_cannot_widen_their_scope(org, client_for, now):
    attend(org["carol"], D(2025, 3, 3))
    manager = client_for(org["manager"])
    assert figures(manager, employee=org["carol"].pk)["results"] == []
    assert manager.get("/api/performance/monthly/", {**Q, "employee": org["carol"].pk}).data["results"] == []
    assert manager.get("/api/performance/monthly/", {**Q, "employee": org["carol"].pk, "export": "xlsx"}
                       ).status_code == 400


def test_no_confidential_fields_in_any_answer(org, client_for, now):
    attend(org["alice"], D(2025, 3, 3))
    manager = client_for(org["manager"])
    for url in ("overview/", "monthly/", f"employees/{org['alice'].pk}/", f"employees/{org['alice'].pk}/streak/"):
        body = str(manager.get(f"/api/performance/{url}", Q).data)
        for secret in ("+10000000001", "Private Road", org["alice"].user.email, "latitude"):
            assert secret not in body


# --- employee sheet --------------------------------------------------------------------


def test_sheet_and_day_detail(org, client_for, now):
    alice, d = org["alice"], D(2025, 3, 5)
    rec = attend(alice, d, (9, 30), (17, 0))
    rec.breaks.create(employee=alice, started_at=at(d, 13), ended_at=at(d, 13, 30), duration_seconds=1800,
                      status="COMPLETED")
    AttendanceRecord.objects.update(total_break_seconds=1800, checkout_reason="MANUAL")
    timed = task(alice, done=at(d, 14), minutes=90, title="Timed")
    task(alice, done=at(d, 15), title="Untimed")
    res = client_for(org["manager"]).get(f"/api/performance/employees/{alice.pk}/", Q)
    row = next(x for x in res.data["days"] if x["date"] == d)
    assert (row["check_in"], row["check_out"], row["worked_minutes"]) == (at(d, 9, 30), at(d, 17), 420)
    assert (row["late"], row["early_minutes"]) == (True, 60)
    tasks = {t["title"]: t for t in res.data["tasks"]}
    assert (tasks["Timed"]["recorded_seconds"], tasks["Timed"]["started_at"]) == (3600, at(d, 12, 30))
    assert (tasks["Untimed"]["time_status"], tasks["Untimed"]["recorded_seconds"]) == ("UNAVAILABLE", None)
    detail = client_for(org["manager"]).get(f"/api/performance/employees/{alice.pk}/day/", {"date": "2025-03-05"}).data
    assert [(e["kind"], e["started_at"].hour) for e in detail["events"]] == [("TASK", 12), ("BREAK", 13), ("TASK", 13)]
    assert detail["events"][0]["task"] == timed.pk
    assert client_for(org["alice"]).get("/api/performance/me/day/", {"date": "nonsense"}).status_code == 400


# --- streaks ---------------------------------------------------------------------------


def streak(emp, cs):
    return metrics.streaks([emp], cs)[emp.pk]


def test_streak_rules(org, configure, now):
    cs, alice = configure(), org["alice"]
    Holiday.objects.create(date=D(2025, 3, 14), name="Holi")
    leave(alice, D(2025, 3, 10), D(2025, 3, 11))
    days = weekdays(D(2025, 3, 3), D(2025, 3, 31))
    for d in days:
        if d not in (D(2025, 3, 10), D(2025, 3, 11), D(2025, 3, 14), D(2025, 3, 20)):
            attend(alice, d)
    attend(alice, D(2025, 3, 15))  # Saturday adds nothing
    s = streak(alice, cs)
    # 3-7 (5), leave 10-11, 12-13 (2), holiday 14, 17-19 (3) = 10; absent on 20; 21, 24-28, 31 = 7
    assert (s["longest"], s["current"], s["current_since"]) == (10, 7, D(2025, 3, 21))
    assert [m["achieved_on"] for m in s["milestones"]] == [D(2025, 3, 13), *[None] * 4]
    # HR approves leave for the 20th afterwards: the history is recalculated.
    leave(alice, D(2025, 3, 20))
    s = streak(alice, cs)
    assert (s["longest"], s["current"], s["milestones"][1]["achieved_on"]) == (17, 17, D(2025, 3, 27))


def test_today_is_open_until_it_is_over(org, configure, now):
    cs, alice = configure(), org["alice"]
    attend(alice, D(2025, 3, 31))
    assert streak(alice, cs)["current"] == 1  # Tuesday 1 April, not checked in yet
    now(at(D(2025, 4, 2), 1))
    assert streak(alice, cs)["current"] == 0


def test_streak_follows_the_company_calendar_day(org, client_for, configure, now):
    configure(timezone="Asia/Kolkata")
    alice = client_for(org["alice"])
    now(at(D(2025, 3, 31), 19))  # 00:30 on 1 April in India
    assert alice.post("/api/attendance/check-in/", {}, format="json").status_code == 201
    assert alice.post("/api/attendance/check-in/", {}, format="json").status_code == 409  # no duplicate
    data = alice.get("/api/performance/me/streak/", {"year": 2025, "month": 4}).data["streak"]
    assert (data["current"], data["current_since"], data["today"]) == (1, D(2025, 4, 1), D(2025, 4, 1))
    assert data["calendar"][0]["attended"] and data["calendar"][1]["status"] == "PENDING"


def test_a_short_visit_on_approved_leave_does_not_break_the_streak(org, configure, now):
    cs, alice = configure(half_day_min_hours=4, full_day_min_hours=8), org["alice"]
    attend(alice, D(2025, 3, 27))
    attend(alice, D(2025, 3, 28), (9, 0), (10, 0), status="ABSENT")
    leave(alice, D(2025, 3, 28))
    attend(alice, D(2025, 3, 31))
    assert streak(alice, cs)["current"] == 2


def test_hundred_day_milestone(org, configure, now):
    cs, alice = configure(), org["alice"]
    days = weekdays(D(2024, 10, 1), D(2025, 3, 31))
    for d in days:
        attend(alice, d)
    s = streak(alice, cs)
    assert s["current"] == len(days) and s["next_milestone"] is None
    assert [m["achieved_on"] for m in s["milestones"]] == [days[n - 1] for n in (7, 15, 30, 60, 100)]


# --- badges ----------------------------------------------------------------------------


def good_month(emp, reviews=6, category=None, year_month=MAR):
    end = metrics.month_bounds(year_month.year, year_month.month)[1]
    for d in weekdays(year_month, end):
        attend(emp, d)
    days = weekdays(year_month, end)
    for d in days[:reviews]:
        task(emp, created=at(d, 8), done=at(d, 11), due=at(d, 17), review="APPROVED", category=category)


def codes(emp, **q):
    return {b["code"] for b in services.build_month([emp], q.get("year", 2025), q.get("month", 3))[emp.pk]["badges"]}


def test_badges_need_quality_not_volume(org, now):
    alice, bob = org["alice"], org["bob"]
    good_month(alice)
    assert codes(alice) == {"top-performer", "punctual-employee"}
    # Bob works longer and closes far more tasks, but late and with poor reviews.
    for d in weekdays(MAR, D(2025, 3, 31)):
        attend(bob, d, (9, 30), (23, 0))
        for _ in range(3):
            task(bob, done=at(d, 20), due=at(d, 12), review="NEEDS_IMPROVEMENT")
    assert codes(bob) == set()


def test_leave_and_holidays_do_not_cost_a_badge(org, now):
    alice = org["alice"]
    good_month(alice)
    AttendanceRecord.objects.filter(date__range=(D(2025, 3, 17), D(2025, 3, 21))).delete()
    assert "punctual-employee" not in codes(alice)
    leave(alice, D(2025, 3, 17), D(2025, 3, 20))
    Holiday.objects.create(date=D(2025, 3, 21), name="Holiday")
    assert codes(alice) == {"top-performer", "punctual-employee"}


def test_specialist_and_fast_executor(org, now):
    alice, bob, cat = org["alice"], org["bob"], TaskCategory.objects.create(name="Support")
    good_month(alice, reviews=8, category=cat)
    assert "task-specialist" in codes(alice) and "fast-executor" not in codes(alice)  # nothing timed
    for d in weekdays(MAR, D(2025, 3, 31))[:8]:
        attend(bob, d)
        task(bob, done=at(d, 16), minutes=120, category=cat)
        task(alice, done=at(d, 16), due=at(d, 17), minutes=30, category=cat, review="APPROVED")
    assert "fast-executor" in codes(alice) and "fast-executor" not in codes(bob)


def test_improving_and_consistent(org, now):
    alice = org["alice"]
    for m in (1, 2, 3):
        good_month(alice, year_month=D(2025, m, 1))
    assert "consistent-performer" in codes(alice) and "consistent-performer" not in codes(alice, month=2)
    Task.objects.filter(completed_at__month=2).update(review_status="NEEDS_IMPROVEMENT")
    earned = codes(alice)
    assert "improving-performer" in earned and "consistent-performer" in earned


def test_no_data_never_earns_a_badge():
    assert badges.evaluate([{"metric": "quality_rate", "op": "min", "value": 0}], {"quality_rate": None})[0] is False
    assert badges.evaluate([], {})[0] is False


def test_criteria_are_editable_validated_and_audited(org, client_for, now):
    admin, hr = client_for(org["super_admin"]), client_for(org["hr"])
    listing = hr.get("/api/performance/categories/").data
    assert [c["name"] for c in listing["results"]] == [
        "Top Performer", "Consistent Performer", "Fast Executor", "Punctual Employee", "Task Specialist",
        "Improving Performer"]
    assert "worked_minutes" not in {m["key"] for m in listing["metrics"]}
    url = f"/api/performance/categories/{BadgeCategory.objects.get(code='punctual-employee').pk}/"
    count = {"metric": "tasks_completed", "op": "min", "value": 50}
    for bad in ([], [count], [{"metric": "worked_minutes", "op": "min", "value": 1}], [{"metric": "score"}],
                [{"metric": "score", "op": "min", "value": "90"}], "x",
                [{"metric": "score", "op": "min", "value": 1}] * 2):
        assert admin.patch(url, {"criteria": bad}, format="json").status_code == 400, bad
    new = [{"metric": "punctuality_rate", "op": "min", "value": 99}]
    assert hr.patch(url, {"criteria": new}, format="json").status_code == 403
    assert admin.patch(url, {"criteria": new, "code": "hacked"}, format="json").data["code"] == "punctual-employee"
    assert AuditLog.objects.get(action="BADGE_CATEGORY_UPDATED").changes["criteria"][1] == new
    res = admin.post("/api/performance/categories/", {"name": "Star", "criteria": new}, format="json")
    assert res.status_code == 201 and res.data["code"] == "star"


# --- monthly reports -------------------------------------------------------------------


def test_reports_are_created_once_after_the_month_ends(org, client_for, now):
    good_month(org["alice"])
    now(at(D(2025, 3, 31), 23))
    call_command("reconcile_attendance", "--quiet")
    assert not MonthlyReport.objects.exists()
    now(at(D(2025, 4, 1), 0, 1))
    call_command("reconcile_attendance", "--quiet")
    assert MonthlyReport.objects.filter(**Q).count() == 7
    before = list(MonthlyReport.objects.order_by("pk").values())
    now(APR1)
    call_command("generate_monthly_reports")
    assert list(MonthlyReport.objects.order_by("pk").values()) == before
    award = BadgeAward.objects.get(employee=org["alice"], category__code="top-performer")
    assert (award.year, award.month) == (2025, 3) and all(e["met"] for e in award.evidence)


def test_missed_months_are_caught_up(org, now):
    for m in (1, 2, 3):
        attend(org["alice"], weekdays(D(2025, m, 1), D(2025, m, 28))[0])
    assert services.generate_due() == 21
    assert services.generate_due() == 0


def test_a_problem_with_reports_never_stops_the_attendance_job(org, now):
    with mock.patch("apps.attendance.management.commands.reconcile_attendance.generate_due", side_effect=ValueError):
        call_command("reconcile_attendance")


def test_a_final_report_does_not_change_until_recalculated(org, client_for, now):
    alice = org["alice"]
    good_month(alice)
    services.generate_due()
    AttendanceRecord.objects.filter(employee=alice).update(is_late=True)
    admin = client_for(org["super_admin"])
    report = lambda: admin.get("/api/performance/monthly/", {**Q, "employee": alice.pk}).data["results"][0]  # noqa: E731
    assert (report()["status"], report()["figures"]["late_arrivals"]) == ("FINAL", 0)
    res = admin.post("/api/performance/monthly/recalculate/", {**Q, "employee": alice.pk}, format="json")
    assert res.data == {"employees": 1}
    assert report()["figures"]["late_arrivals"] == 21
    # History is kept: the badge is revoked, not deleted, and comes back when earned again.
    award = BadgeAward.objects.get(employee=alice, category__code="punctual-employee")
    assert award.revoked_at is not None
    assert AuditLog.objects.filter(action="PERFORMANCE_REPORTS_RECALCULATED").count() == 1
    AttendanceRecord.objects.filter(employee=alice).update(is_late=False)
    admin.post("/api/performance/monthly/recalculate/", Q, format="json")
    award.refresh_from_db()
    assert award.revoked_at is None
    assert BadgeAward.objects.filter(employee=alice, category__code="punctual-employee").count() == 1
    assert admin.post("/api/performance/monthly/recalculate/", {"year": 2025, "month": 4}, format="json"
                      ).status_code == 409


def test_report_contents_and_comparison(org, client_for, now):
    alice = org["alice"]
    for d in weekdays(D(2025, 2, 3), D(2025, 2, 28))[:18]:
        attend(alice, d, (9, 30))
    good_month(alice)
    r = client_for(org["hr"]).get("/api/performance/monthly/", {**Q, "department": org["department"].pk}).data
    assert not MonthlyReport.objects.exists() and r["finished"] is True
    assert len(r["results"]) == 3 and r["departments"][0]["employees"] == 3
    mine = next(x for x in r["results"] if x["employee"]["id"] == alice.pk)
    assert mine["status"] == "PROVISIONAL"
    assert mine["previous"]["figures"]["present_days"] == 18
    assert mine["previous"]["changes"]["present_days"] == 3
    assert mine["previous"]["changes"]["late_arrivals"] == -18
    # A milestone belongs to the month in which it was first reached: February, not again in March.
    february = client_for(org["hr"]).get("/api/performance/monthly/", {"year": 2025, "month": 2, "employee": alice.pk})
    assert february.data["results"][0]["streak"]["milestones"] == [7, 15]
    assert (mine["streak"]["current"], mine["streak"]["longest"], mine["streak"]["milestones"]) == (21, 21, [])


def test_reports_keep_the_department_of_their_month(org, client_for, now):
    good_month(org["alice"])
    services.generate_due()
    other = Department.objects.create(name="Sales", code="SAL")
    type(org["alice"]).objects.filter(pk=org["alice"].pk).update(department=other)
    hr = client_for(org["hr"])
    ids = lambda dept: {r["employee"]["id"] for r in  # noqa: E731
                        hr.get("/api/performance/monthly/", {**Q, "department": dept.pk}).data["results"]}
    assert org["alice"].pk in ids(org["department"]) and org["alice"].pk not in ids(other)


# --- files -----------------------------------------------------------------------------


def test_excel_matches_the_records(org, client_for, now):
    alice = org["alice"]
    type(alice.user).objects.filter(pk=alice.user_id).update(first_name="=HYPERLINK(1)")
    good_month(alice)
    task(alice, title="=cmd|' /C calc'!A0")
    res = client_for(org["super_admin"]).get("/api/performance/monthly/", {**Q, "export": "xlsx"})
    assert res.status_code == 200 and "attachment" in res["Content-Disposition"]
    book = load_workbook(io.BytesIO(res.content))
    assert book.sheetnames == ["Employees", "Departments"]
    head, *rows = book["Employees"].values
    row = dict(zip(head, next(r for r in rows if r[0] == alice.employee_code), strict=True))
    assert (row["Present days"], row["Absent days"], row["Total working hours"]) == (21, 0, 189)
    assert row["Average recorded work time per task (hours)"] == "n/a" and "Top Performer" in row["Badges"]
    assert len(rows) == 7 and len(list(book["Departments"].values)) == 3
    single = client_for(alice).get("/api/performance/me/report/", {**Q, "export": "xlsx"})
    book = load_workbook(io.BytesIO(single.content))
    assert book.sheetnames == ["Employees", "Departments", "Days", "Tasks"]
    for sheet in book:
        assert all(cell.data_type != "f" for line in sheet.iter_rows() for cell in line)
    assert AuditLog.objects.filter(action="PERFORMANCE_REPORT_EXPORTED").count() == 2


def test_pdf_files(org, client_for, now):
    good_month(org["alice"])
    org["alice"].user.last_name = "<b>&Test"
    org["alice"].user.save()
    for client, url in ((client_for(org["super_admin"]), "monthly/"), (client_for(org["alice"]), "me/report/")):
        res = client.get(f"/api/performance/{url}", {**Q, "export": "pdf"})
        assert res.status_code == 200 and res["Content-Type"] == "application/pdf"
        assert res.content.startswith(b"%PDF-") and res.content.rstrip().endswith(b"%%EOF")
    assert client_for(org["hr"]).get("/api/performance/monthly/", {**Q, "export": "exe"}).status_code == 400
    assert client_for(org["hr"]).get("/api/performance/monthly/", {"year": 2025, "month": 9, "export": "pdf"}
                                     ).status_code == 400


def test_reading_changes_no_records(org, client_for, now):
    good_month(org["alice"])
    tables = (AttendanceRecord, OvertimeSession, Task, TaskTimeEntry, LeaveRequest)
    before = [list(m.objects.order_by("pk").values()) for m in tables]
    admin = client_for(org["super_admin"])
    for url in ("overview/", "trends/", "monthly/", f"employees/{org['alice'].pk}/"):
        assert admin.get(f"/api/performance/{url}", Q).status_code == 200
    services.generate_due()
    assert [list(m.objects.order_by("pk").values()) for m in tables] == before


def test_queries_do_not_grow_with_the_number_of_employees(org, client_for, make_employee, now,
                                                          django_assert_max_num_queries):
    for _ in range(15):
        emp = make_employee(department=org["department"])
        attend(emp, D(2025, 3, 3))
        task(emp, done=at(D(2025, 3, 3), 11), minutes=30)
    client = client_for(org["super_admin"])
    with django_assert_max_num_queries(40):
        client.get("/api/performance/overview/", Q)
    with django_assert_max_num_queries(90):
        client.get("/api/performance/monthly/", Q)
