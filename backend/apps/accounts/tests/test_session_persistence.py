"""Nobody is signed out after 30 minutes: the login session outlives the 30-minute attendance
inactivity rule, is renewed by use, survives a browser refresh, and ends on explicit sign-out."""

import datetime
from importlib import import_module
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.attendance.models import AttendanceRecord
from apps.core.checks import nexvra_deploy_checks
from conftest import PASSWORD

pytestmark = pytest.mark.django_db

COOKIE = "nexvra_session"
THIRTY_DAYS = 30 * 24 * 60 * 60
# Read at import, before the conftest fixture lengthens sessions for the other tests.
CONFIGURED_AGE = django_settings.SESSION_COOKIE_AGE
START = datetime.datetime(2026, 10, 6, 4, 0, tzinfo=datetime.UTC)
ROLES = {"super_admin": "SUPER_ADMIN", "hr": "HR_ADMIN", "manager": "MANAGER", "alice": "EMPLOYEE"}


@pytest.fixture(autouse=True)
def _default_session_age(settings):
    settings.SESSION_COOKIE_AGE = THIRTY_DAYS
    settings.SESSION_RENEW_SECONDS = 5 * 60


def after(**delta):
    return START + datetime.timedelta(**delta)


def call(client, method, path, moment, data=None):
    cache.clear()  # throttles count real seconds, not frozen ones
    with mock.patch("django.utils.timezone.now", return_value=moment):
        return getattr(client, method)(path, data or {}, format="json")


def sign_in(who, moment=START):
    client = APIClient()
    res = call(client, "post", "/api/auth/login/", moment, {"email": who.user.email, "password": PASSWORD})
    assert res.status_code == 200, res.data
    return client


def with_cookie(value):
    client = APIClient()
    client.cookies[COOKIE] = value
    return client


def key_of(client):
    return client.cookies[COOKIE].value


def test_the_configured_session_limit_is_30_days():
    assert CONFIGURED_AGE == THIRTY_DAYS


@pytest.mark.parametrize("person", ROLES)
def test_every_role_stays_signed_in_beyond_30_minutes_with_its_own_permissions(org, person):
    client = sign_in(org[person])
    for moment in (after(minutes=29), after(minutes=31), after(hours=3), after(days=2)):
        me = call(client, "get", "/api/auth/me/", moment)
        assert me.status_code == 200, f"signed out at {moment}"
        assert me.data["role"]["code"] == ROLES[person]
    audit = call(client, "get", "/api/audit-logs/", after(days=2))
    assert audit.status_code == (200 if person == "super_admin" else 403)
    # Being refused an action is not being signed out.
    assert call(client, "get", "/api/auth/me/", after(days=2)).status_code == 200


def test_a_tab_left_open_without_any_use_is_still_signed_in(org):
    client = sign_in(org["alice"])
    for minute in range(1, 91, 5):  # only the timers of an unattended page
        assert call(client, "get", "/api/notifications/updates/", after(minutes=minute)).status_code == 200
    assert call(client, "get", "/api/auth/me/", after(minutes=91)).status_code == 200


def test_the_30_minute_inactivity_check_out_does_not_end_the_login_session(org, configure):
    """The reported "logout": attendance is checked out after 30 idle minutes, the login is not."""
    configure(inactivity_timeout_minutes=30)
    alice = sign_in(org["alice"])
    assert call(alice, "post", "/api/attendance/check-in/", after(minutes=1)).status_code == 201
    idle = {"idle_seconds": 1860, "activity": [], "observed_seconds": 1900}
    res = call(alice, "post", "/api/attendance/heartbeat/", after(minutes=33), idle)
    assert res.data["changed"] is True
    assert AttendanceRecord.objects.get(employee=org["alice"]).checkout_reason == "INACTIVITY_TIMEOUT"
    session = call(alice, "get", "/api/auth/session/", after(minutes=34))
    assert session.data["authenticated"] is True
    assert call(alice, "get", "/api/tasks/", after(minutes=34)).status_code == 200


def test_use_renews_the_session_and_reissues_the_cookie(org):
    client = sign_in(org["alice"])
    res = call(client, "get", "/api/auth/me/", after(days=20))
    cookie = res.cookies[COOKIE]
    assert cookie["max-age"] == THIRTY_DAYS and cookie["httponly"] and cookie["samesite"] == "Lax"
    assert Session.objects.get(pk=key_of(client)).expire_date == after(days=50)
    # Past the original 30 days, inside the renewed ones.
    assert call(client, "get", "/api/auth/me/", after(days=45)).status_code == 200


def test_browser_refresh_keeps_the_user_signed_in(org):
    """A reload keeps only the cookie: the page asks /session/ who is signed in."""
    key = key_of(sign_in(org["hr"]))
    for minutes in (0, 31, 240):
        res = call(with_cookie(key), "get", "/api/auth/session/", after(minutes=minutes))
        assert res.data["authenticated"] is True
        assert res.data["user"]["role"]["code"] == "HR_ADMIN"


@pytest.mark.parametrize("person", ROLES)
def test_sign_out_invalidates_the_session_on_the_server(org, person):
    client = sign_in(org[person])
    key = key_of(client)
    assert call(client, "post", "/api/auth/logout/", after(minutes=5)).status_code == 204
    assert not Session.objects.filter(pk=key).exists()
    replay = with_cookie(key)  # a copy of the old cookie is worthless
    assert call(replay, "get", "/api/auth/me/", after(minutes=6)).status_code == 401
    assert call(replay, "get", "/api/auth/session/", after(minutes=6)).data["authenticated"] is False


def test_a_request_in_flight_during_sign_out_cannot_revive_the_session(org):
    client = sign_in(org["alice"], timezone.now())
    key = key_of(client)
    in_flight = import_module(django_settings.SESSION_ENGINE).SessionStore(key)
    in_flight["_renewed_at"] = 1  # loaded before the sign-out, saved after it
    assert client.post("/api/auth/logout/").status_code == 204
    with pytest.raises(UpdateError):
        in_flight.save()
    assert not Session.objects.filter(pk=key).exists()


def test_sign_out_ends_only_this_device(org):
    laptop, phone = sign_in(org["alice"]), sign_in(org["alice"])
    call(laptop, "post", "/api/auth/logout/", after(minutes=1))
    assert call(phone, "get", "/api/auth/me/", after(minutes=2)).status_code == 200


def test_expired_session_is_refused(org):
    client = sign_in(org["alice"])
    assert call(client, "get", "/api/auth/me/", after(days=30, minutes=1)).status_code == 401
    assert call(client, "get", "/api/employees/", after(days=30, minutes=1)).status_code == 401


@pytest.mark.parametrize("value", ["", "garbage", "a" * 32, "../../etc/passwd"])
def test_invalid_session_cookies_are_refused(org, value):
    assert call(with_cookie(value), "get", "/api/auth/me/", START).status_code == 401
    assert call(with_cookie(value), "get", "/api/auth/session/", START).data["authenticated"] is False


def test_signing_in_never_keeps_a_session_key_chosen_beforehand(org):
    client = with_cookie("a" * 32)
    call(client, "post", "/api/auth/login/", START, {"email": org["alice"].user.email, "password": PASSWORD})
    assert key_of(client) != "a" * 32


def test_deploy_check_warns_about_a_short_session(settings):
    settings.SESSION_COOKIE_AGE = 30 * 60
    assert "nexvra.W004" in [w.id for w in nexvra_deploy_checks(None)]
    settings.SESSION_COOKIE_AGE = 8 * 60 * 60
    assert "nexvra.W004" not in [w.id for w in nexvra_deploy_checks(None)]
