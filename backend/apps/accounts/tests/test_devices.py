""""Remember this device": a rotating credential that opens a new session when the old one is gone,
signed-in devices that can be revoked one by one, and the password check before sensitive changes."""

import datetime
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.db import connection
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework.test import APIClient

from apps.accounts import devices
from apps.accounts.models import LoginDevice, Role
from apps.audit.models import AuditLog
from apps.core.checks import nexvra_deploy_checks
from apps.security.models import SecurityEvent
from conftest import PASSWORD

pytestmark = pytest.mark.django_db

START = datetime.datetime(2026, 10, 6, 4, 0, tzinfo=datetime.UTC)
DAY = 24 * 60 * 60
NEW_PASSWORD = "An0ther-strong-pass!"
# Read at import: what a deployment gets when nothing is configured.
DEFAULTS = (django_settings.REMEMBER_DEVICE_DAYS, django_settings.REMEMBER_DEVICE_IDLE_DAYS)


@pytest.fixture(autouse=True)
def _policy(settings):
    settings.SESSION_COOKIE_AGE = 30 * DAY
    settings.REMEMBER_DEVICE_DAYS = 365
    settings.REMEMBER_DEVICE_IDLE_DAYS = 90
    settings.REAUTH_SECONDS = 15 * 60


def after(**delta):
    return START + datetime.timedelta(**delta)


def call(client, method, path, moment=START, data=None):
    cache.clear()  # throttles count real seconds, not frozen ones
    with mock.patch("django.utils.timezone.now", return_value=moment):
        return getattr(client, method)(path, data or {}, format="json")


def sign_in(who, remember=True, moment=START, client=None, password=PASSWORD):
    client = client or APIClient()
    body = {"email": who.user.email, "password": password, "remember_device": remember}
    res = call(client, "post", "/api/auth/login/", moment, body)
    assert res.status_code == 200, res.data
    return client


def session(client, moment=START):
    return call(client, "get", "/api/auth/session/", moment)


def signed_in(client, moment=START):
    return call(client, "get", "/api/auth/me/", moment).status_code == 200


def reopened(client):
    """The browser after its session has gone: only the device cookie is left."""
    fresh = APIClient()
    fresh.cookies[devices.COOKIE] = client.cookies[devices.COOKIE].value
    return fresh


def test_the_default_policy_is_one_year_and_90_idle_days():
    assert DEFAULTS == (365, 90)


# --- Credential --------------------------------------------------------------------------------


def test_the_credential_is_an_http_only_cookie_and_only_its_hash_is_stored(org):
    client = sign_in(org["alice"])
    cookie = client.cookies[devices.COOKIE]
    assert cookie["httponly"] and cookie["samesite"] == "Lax" and cookie["max-age"] == 90 * DAY
    secret = cookie.value.split(".", 1)[1]
    assert len(secret) >= 43  # 256 bits
    with connection.cursor() as cursor:
        cursor.execute("SELECT row_to_json(d)::text FROM accounts_logindevice d")
        assert secret not in cursor.fetchone()[0]
    # Nor is it in any answer or in the audit log.
    for path in ("/api/auth/session/", "/api/auth/devices/", "/api/auth/me/"):
        body = call(client, "get", path).content.decode()
        assert secret not in body and "token" not in body and "public_id" not in body
    assert not any(secret in str(log.metadata) for log in AuditLog.objects.all())


def test_the_cookie_is_secure_in_production(org, settings):
    settings.SESSION_COOKIE_SECURE = True
    assert sign_in(org["alice"]).cookies[devices.COOKIE]["secure"]


def test_without_the_tick_nothing_is_remembered(org):
    client = sign_in(org["alice"], remember=False)
    assert devices.COOKIE not in client.cookies
    assert session(client, after(days=29)).data["authenticated"] is True
    assert session(client, after(days=31)).data["authenticated"] is False


def test_remembered_device_signs_in_again_after_a_browser_restart(org):
    client = sign_in(org["alice"])
    browser = reopened(client)
    res = session(browser, after(days=60))
    assert res.data["authenticated"] is True and res.data["user"]["email"] == org["alice"].user.email
    assert res["Cache-Control"] == "no-store"
    assert signed_in(browser, after(days=60))
    assert AuditLog.objects.filter(action="DEVICE_SESSION_RESTORED", actor=org["alice"].user).count() == 1
    # Only that one address accepts the credential.
    assert not signed_in(reopened(browser), after(days=60))


def test_the_credential_is_replaced_on_every_use(org):
    client = sign_in(org["alice"])
    first = client.cookies[devices.COOKIE].value
    browser = reopened(client)
    session(browser, after(days=40))
    second = browser.cookies[devices.COOKIE].value
    assert second != first and second.split(".")[0] == first.split(".")[0]
    again = reopened(browser)
    assert session(again, after(days=80)).data["authenticated"] is True


def test_two_tabs_opening_together_both_work(org):
    client = sign_in(org["alice"])
    tab1, tab2 = reopened(client), reopened(client)
    assert session(tab1, after(days=40)).data["authenticated"] is True
    res = session(tab2, after(days=40, seconds=5))
    assert res.data["authenticated"] is True
    assert devices.COOKIE not in res.cookies  # keeps the one the first tab received
    assert signed_in(tab1, after(days=40, seconds=9)) and signed_in(tab2, after(days=40, seconds=9))


def test_a_copied_credential_signs_the_device_out_everywhere(org):
    victim = sign_in(org["alice"])
    thief = reopened(victim)
    assert session(thief, after(days=40)).data["authenticated"] is True
    # The real browser shows the replaced credential: the copy is discovered.
    assert session(reopened(victim), after(days=41)).data["authenticated"] is False
    assert not signed_in(thief, after(days=41))
    assert session(reopened(thief), after(days=41)).data["authenticated"] is False
    event = SecurityEvent.objects.get(kind="DEVICE_TOKEN_REUSED")
    assert event.user == org["alice"].user and event.risk_level == "HIGH"
    assert LoginDevice.objects.get().revoke_reason == "REUSED"


@pytest.mark.parametrize("value", ["", "x", "a.b", "00000000-0000-0000-0000-000000000000.x"])
def test_invalid_credentials_are_refused_and_removed(org, value):
    client = APIClient()
    client.cookies[devices.COOKIE] = value
    res = session(client)
    assert res.status_code == 200 and res.data["authenticated"] is False
    assert res.cookies[devices.COOKIE].value == ""


def test_guessing_does_not_sign_the_real_device_out(org):
    client = sign_in(org["alice"])
    guess = APIClient()
    guess.cookies[devices.COOKIE] = client.cookies[devices.COOKIE].value.split(".")[0] + ".wrong"
    assert session(guess, after(days=1)).data["authenticated"] is False
    assert session(reopened(client), after(days=40)).data["authenticated"] is True


def test_daily_use_renews_the_credential_and_repairs_a_lost_one(org):
    client = sign_in(org["alice"])
    first = client.cookies[devices.COOKIE].value
    session(client, after(hours=5))
    assert client.cookies[devices.COOKIE].value == first
    session(client, after(days=2))
    second = client.cookies[devices.COOKIE].value
    assert second != first
    # An answer that never arrived: the browser still has the old one, but it is signed in.
    client.cookies[devices.COOKIE] = first
    session(client, after(days=2, minutes=5))
    assert client.cookies[devices.COOKIE].value not in (first, second)
    assert session(reopened(client), after(days=60)).data["authenticated"] is True


# --- How long ------------------------------------------------------------------------------------


def test_the_password_is_needed_again_after_the_period_even_with_daily_use(org, settings):
    settings.REMEMBER_DEVICE_DAYS = 60
    client = sign_in(org["alice"])
    for day in range(0, 60, 20):
        assert signed_in(client, after(days=day))
    assert signed_in(client, after(days=59, hours=23))
    assert not signed_in(client, after(days=60, minutes=1))
    assert session(client, after(days=60, minutes=2)).data["authenticated"] is False


def test_an_unused_device_is_forgotten(org):
    client = sign_in(org["alice"])
    assert session(reopened(client), after(days=91)).data["authenticated"] is False


def test_ten_years_work_when_configured_and_the_deploy_check_warns(org, settings):
    settings.REMEMBER_DEVICE_DAYS = 3650
    client = sign_in(org["alice"])
    for day in range(80, 3650, 80):  # each time only the device cookie is left
        client = reopened(client)
        res = session(client, after(days=day))
        assert res.data["authenticated"] is True, day
        assert res.cookies[devices.COOKIE]["max-age"] <= 400 * DAY
    assert session(reopened(client), after(days=3651)).data["authenticated"] is False
    assert "nexvra.W005" in [w.id for w in nexvra_deploy_checks(None)]
    settings.REMEMBER_DEVICE_DAYS = 365
    assert "nexvra.W005" not in [w.id for w in nexvra_deploy_checks(None)]


def test_a_shorter_policy_applies_to_devices_already_remembered(org, settings):
    client = sign_in(org["alice"])
    settings.REMEMBER_DEVICE_DAYS = 10
    assert signed_in(client, after(days=9))
    assert not signed_in(client, after(days=11))
    assert session(reopened(client), after(days=11)).data["authenticated"] is False


def test_the_feature_can_be_switched_off(org, settings):
    settings.REMEMBER_DEVICE_DAYS = 0
    client = sign_in(org["alice"], remember=True)
    assert devices.COOKIE not in client.cookies
    assert session(client).data["remember_device_days"] == 0


# --- Ending it -------------------------------------------------------------------------------------


def test_sign_out_forgets_the_device(org):
    client = sign_in(org["alice"])
    copy = reopened(client)
    assert call(client, "post", "/api/auth/logout/", after(minutes=5)).status_code == 204
    assert client.cookies[devices.COOKIE].value == ""
    assert session(copy, after(minutes=6)).data["authenticated"] is False


def test_sign_out_works_when_the_session_has_already_expired(org):
    browser = reopened(sign_in(org["alice"]))
    copy = reopened(browser)
    assert call(browser, "post", "/api/auth/logout/", after(days=40)).status_code == 204
    assert session(copy, after(days=40)).data["authenticated"] is False
    assert call(APIClient(), "post", "/api/auth/logout/").status_code == 401


def test_sign_out_with_only_the_device_cookie_needs_the_csrf_token(org):
    remembered = sign_in(org["alice"]).cookies[devices.COOKIE].value
    strict = APIClient(enforce_csrf_checks=True)
    strict.cookies[devices.COOKIE] = remembered
    assert call(strict, "post", "/api/auth/logout/").status_code == 403
    assert LoginDevice.objects.get().revoked_at is None


def test_changing_the_password_keeps_this_device_and_ends_the_others(org):
    laptop, phone = sign_in(org["alice"]), sign_in(org["alice"])
    body = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    assert call(laptop, "post", "/api/auth/change-password/", after(days=1), body).status_code == 200
    assert signed_in(laptop, after(days=1)) and not signed_in(phone, after(days=1))
    assert session(reopened(phone), after(days=1)).data["authenticated"] is False
    assert session(reopened(laptop), after(days=1)).data["authenticated"] is True


def test_password_reset_ends_every_device(org):
    user = org["alice"].user
    client = sign_in(org["alice"])
    user.refresh_from_db()  # the link also depends on the last sign-in
    body = {"uid": urlsafe_base64_encode(force_bytes(user.pk)), "new_password": NEW_PASSWORD}
    with mock.patch("django.utils.timezone.now", return_value=after(days=1)):
        body["token"] = default_token_generator.make_token(user)
    assert call(APIClient(), "post", "/api/auth/password-reset/confirm/", after(days=1), body).status_code == 200
    assert not signed_in(client, after(days=1))
    assert session(reopened(client), after(days=1)).data["authenticated"] is False


def test_a_password_set_outside_the_app_also_ends_remembered_devices(org):
    client = sign_in(org["alice"])
    org["alice"].user.set_password(NEW_PASSWORD)  # e.g. manage.py changepassword
    org["alice"].user.save()
    assert session(reopened(client)).data["authenticated"] is False


def test_password_set_by_an_administrator_ends_every_device(org):
    client, admin = sign_in(org["alice"]), sign_in(org["super_admin"])
    url = f"/api/users/{org['alice'].user_id}/"
    assert call(admin, "patch", url, START, {"password": NEW_PASSWORD}).status_code == 200
    assert not signed_in(client) and session(reopened(client)).data["authenticated"] is False


def test_suspension_ends_every_device_and_enabling_does_not_bring_them_back(org):
    remembered, plain = sign_in(org["alice"]), sign_in(org["alice"], remember=False)
    admin = sign_in(org["super_admin"])
    url = f"/api/users/{org['alice'].user_id}/"
    assert call(admin, "patch", url, START, {"is_active": False}).status_code == 200
    assert not signed_in(remembered) and not signed_in(plain)
    assert session(reopened(remembered)).data["authenticated"] is False
    assert call(admin, "patch", url, START, {"is_active": True}).status_code == 200
    assert not signed_in(remembered) and not signed_in(plain)
    assert session(reopened(remembered)).data["authenticated"] is False


@pytest.mark.parametrize("deactivate", [True, False])
def test_employee_exit_ends_every_device(org, configure, deactivate):
    configure(deactivate_user_on_exit=deactivate)
    client, hr = sign_in(org["alice"]), sign_in(org["hr"])
    body = {"employment_status": "EXITED", "exit_date": "2026-10-06"}
    assert call(hr, "patch", f"/api/employees/{org['alice'].pk}/", START, body).status_code == 200
    assert not signed_in(client) and session(reopened(client)).data["authenticated"] is False


def test_signing_in_as_somebody_else_replaces_the_remembered_person(org):
    browser = sign_in(org["alice"])
    sign_in(org["bob"], remember=False, client=browser)
    assert browser.cookies[devices.COOKIE].value == ""
    assert session(browser).data["user"]["email"] == org["bob"].user.email
    assert LoginDevice.objects.get(user=org["alice"].user).revoke_reason == "REPLACED"


# --- Device list -----------------------------------------------------------------------------------


def test_people_see_and_sign_out_their_own_devices(org):
    laptop, phone = sign_in(org["alice"]), sign_in(org["alice"], remember=False)
    call(phone, "get", "/api/auth/me/", after(hours=3))
    rows = call(laptop, "get", "/api/auth/devices/", after(hours=3)).data
    assert [(r["remembered"], r["is_current"]) for r in rows] in (
        [(False, False), (True, True)], [(True, True), (False, False)])
    other = next(r for r in rows if not r["is_current"])
    assert other["last_used_at"].startswith("2026-10-06T07:00") or "12:30" in other["last_used_at"]
    # Not for anybody else.
    assert call(sign_in(org["bob"]), "post", f"/api/auth/devices/{other['id']}/revoke/").status_code == 404
    assert signed_in(phone, after(hours=3))
    assert call(laptop, "post", f"/api/auth/devices/{other['id']}/revoke/", after(hours=3)).status_code == 204
    assert not signed_in(phone, after(hours=3)) and signed_in(laptop, after(hours=3))
    assert AuditLog.objects.filter(action="DEVICE_REVOKED").exists()


def test_sign_out_all_other_devices(org):
    here, others = sign_in(org["alice"]), [sign_in(org["alice"]) for _ in range(2)]
    assert call(here, "post", "/api/auth/devices/revoke-others/").data["count"] == 2
    assert signed_in(here) and not any(signed_in(c) for c in others)
    assert len(call(here, "get", "/api/auth/devices/").data) == 1


def test_only_an_administrator_can_see_and_revoke_other_peoples_devices(org):
    alice = sign_in(org["alice"])
    url = f"/api/users/{org['alice'].user_id}/devices/"
    for who in ("bob", "manager", "hr"):
        assert call(sign_in(org[who]), "get", url).status_code == 403
    admin = sign_in(org["super_admin"])
    device = call(admin, "get", url).data[0]
    assert call(admin, "post", f"{url}{device['id']}/revoke/").status_code == 204
    assert not signed_in(alice) and session(reopened(alice)).data["authenticated"] is False
    log = AuditLog.objects.get(action="DEVICE_REVOKED")
    assert log.actor == org["super_admin"].user and log.metadata["user"] == org["alice"].user_id


def test_a_session_from_before_this_feature_continues_and_becomes_a_listed_device(org):
    client = APIClient()
    client.force_login(org["alice"].user)
    assert "_device" not in client.session
    assert client.get("/api/auth/me/").status_code == 200
    rows = client.get("/api/auth/devices/").data
    assert len(rows) == 1 and rows[0]["is_current"] and not rows[0]["remembered"]
    assert LoginDevice.objects.count() == 1 and Session.objects.count() == 1


# --- Password check before sensitive changes ---------------------------------------------------------


def test_sensitive_administration_needs_a_recent_password(org):
    admin = sign_in(org["super_admin"])
    user_url, late = f"/api/users/{org['bob'].user_id}/", after(minutes=20)
    role = Role.objects.get(code="EMPLOYEE")
    attempts = [
        ("patch", user_url, {"role": "MANAGER"}),
        ("post", "/api/users/", {"email": "new@example.test", "first_name": "N", "role": "EMPLOYEE"}),
        ("patch", f"/api/roles/{role.pk}/", {"permissions": []}),
        ("patch", f"/api/employees/{org['bob'].pk}/", {"role": "MANAGER"}),
        ("patch", f"/api/employees/{org['bob'].pk}/", {"employment_status": "EXITED", "exit_date": "2026-10-06"}),
    ]
    for method, url, body in attempts:
        res = call(admin, method, url, late, body)
        assert (res.status_code, res.data["error"]["code"]) == (403, "reauthentication_required"), url
    org["bob"].refresh_from_db()
    assert org["bob"].user.role.code == "EMPLOYEE" and org["bob"].employment_status == "ACTIVE"
    # Ordinary work goes on without a question.
    assert call(admin, "patch", f"/api/employees/{org['bob'].pk}/", late, {"phone": "+100"}).status_code == 200

    wrong = call(admin, "post", "/api/auth/reauthenticate/", late, {"password": "wrong"})
    assert wrong.status_code == 400 and "password" in wrong.data["error"]["fields"]
    assert call(admin, "patch", user_url, late, {"role": "MANAGER"}).status_code == 403
    assert call(admin, "post", "/api/auth/reauthenticate/", late, {"password": PASSWORD}).status_code == 200
    assert call(admin, "patch", user_url, late, {"role": "MANAGER"}).status_code == 200


def test_a_remembered_sign_in_does_not_count_as_a_password(org):
    browser = reopened(sign_in(org["super_admin"]))
    session(browser, after(minutes=1))
    res = call(browser, "patch", f"/api/users/{org['bob'].user_id}/", after(minutes=1), {"role": "MANAGER"})
    assert res.data["error"]["code"] == "reauthentication_required"
