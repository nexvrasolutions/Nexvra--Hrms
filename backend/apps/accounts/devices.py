"""Signed-in devices and the optional "Remember this device" sign-in.

Every sign-in has a `LoginDevice` row and its session carries the row's id, so one device can be
signed out on the server at once (apps.core.middleware.DeviceSessionMiddleware).

A remembered device also holds a refresh credential, `<public id>.<secret>`, in an HttpOnly cookie:

* the server stores only a SHA-256 hash of the secret, which is 256 random bits;
* it is used in one place, GET /api/auth/session/, to open a new session when the old one is gone;
* it is replaced on every use, and about once a day while the person is signed in;
* an already replaced secret shown again means the cookie was copied: the device is signed out and
  a security event is raised. REUSE_GRACE covers tabs that load at the same moment;
* it ends after `REMEMBER_DEVICE_DAYS` (counted from the password sign-in), after
  `REMEMBER_DEVICE_IDLE_DAYS` without use, on sign-out, revocation, password change, deactivation
  or employee exit.
"""

import datetime
import hashlib
import secrets
import uuid

from django.conf import settings
from django.contrib.auth import login
from django.contrib.sessions.models import Session
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework import exceptions, status

from apps.audit import services as audit
from apps.core.request import client_ip, user_agent

from .models import LoginDevice

SESSION_KEY = "_device"
AUTH_AT_KEY = "_auth_at"
COOKIE = "nexvra_device"
REUSE_GRACE = datetime.timedelta(seconds=60)
ROTATE_AFTER = datetime.timedelta(days=1)
# Browsers shorten longer cookies to 400 days. The cookie is re-sent at every rotation, so a longer
# policy still works as long as the device is used.
MAX_COOKIE_AGE = datetime.timedelta(days=400)


class ReauthenticationRequired(exceptions.APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "reauthentication_required"
    default_detail = "Confirm your password to continue."


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_stamp(user):
    """Changes with the password, so a credential issued before the change stops working."""
    return _hash(user.get_session_auth_hash())


def idle_limit():
    return max(
        datetime.timedelta(days=settings.REMEMBER_DEVICE_IDLE_DAYS),
        datetime.timedelta(seconds=settings.SESSION_COOKIE_AGE),
    )


def period_over(device, now):
    """A remembered device ends at the date it was given, or earlier when the policy was shortened."""
    if not device.remembered:
        return False
    return now >= min(device.expires_at, device.created_at + datetime.timedelta(days=settings.REMEMBER_DEVICE_DAYS))


def describe(agent):
    """"Chrome on Windows", from the user agent. Only a label; never used for a decision."""
    browsers = (("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("CriOS", "Chrome"), ("Safari", "Safari"))
    systems = (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
               ("Mac OS", "Mac"), ("CrOS", "ChromeOS"), ("Linux", "Linux"))
    browser = next((name for key, name in browsers if key in agent), "Unknown browser")
    system = next((name for key, name in systems if key in agent), "unknown system")
    return f"{browser} on {system}"


# --- Queries ---------------------------------------------------------------------------------


def active(user):
    """Devices that can still act for `user`."""
    now = timezone.now()
    session_alive = now - datetime.timedelta(seconds=settings.SESSION_COOKIE_AGE)
    return LoginDevice.objects.filter(user=user, revoked_at__isnull=True, stamp=password_stamp(user)).filter(
        Q(remembered=False, last_used_at__gt=session_alive)
        | Q(
            remembered=True,
            expires_at__gt=now,
            created_at__gt=now - datetime.timedelta(days=settings.REMEMBER_DEVICE_DAYS),
            last_used_at__gt=now - idle_limit(),
        )
    )


def for_session(request):
    """The device of the current session, or None for a session opened before devices existed."""
    pk = request.session.get(SESSION_KEY)
    return LoginDevice.objects.filter(pk=pk, user_id=request.user.pk).first() if pk else None


# --- Cookie ----------------------------------------------------------------------------------


def set_cookie(response, device, secret):
    now = timezone.now()
    age = min(device.expires_at - now, idle_limit(), MAX_COOKIE_AGE)
    response.set_cookie(
        COOKIE,
        f"{device.public_id}.{secret}",
        max_age=max(int(age.total_seconds()), 0),
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )


def delete_cookie(response):
    response.delete_cookie(COOKIE, samesite="Lax")


def _parse(request):
    public_id, _, secret = request.COOKIES.get(COOKIE, "").partition(".")
    try:
        return uuid.UUID(public_id), secret
    except ValueError:
        return None, ""


# --- Life cycle ------------------------------------------------------------------------------


def _new_secret(device, now):
    secret = secrets.token_urlsafe(32)
    device.previous_token_hash = device.token_hash
    device.token_hash = _hash(secret)
    device.rotated_at = now
    return secret


def _build(request, user, remembered):
    now = timezone.now()
    agent = user_agent(request)
    return LoginDevice(
        user=user,
        label=describe(agent),
        user_agent=agent,
        ip_address=client_ip(request),
        created_at=now,
        last_used_at=now,
        remembered=remembered,
        expires_at=now + datetime.timedelta(days=settings.REMEMBER_DEVICE_DAYS) if remembered else None,
        stamp=password_stamp(user),
    )


def sign_in(request, user, remember):
    """Open the session of a password sign-in. Returns (device, secret or None)."""
    previous = request.session.get(SESSION_KEY)
    login(request, user)
    with transaction.atomic():
        # This browser's earlier sign-in (whoever it was) is replaced, not kept beside the new one.
        earlier = _held_by(request)
        revoke(LoginDevice.objects.filter(Q(pk=previous) | Q(pk=earlier.pk if earlier else None)), "REPLACED")
        device = _build(request, user, remember and settings.REMEMBER_DEVICE_DAYS > 0)
        secret = _new_secret(device, timezone.now()) if device.remembered else None
        device.save()
    request.session[SESSION_KEY] = device.pk
    request.session[AUTH_AT_KEY] = int(timezone.now().timestamp())
    return device, secret


def adopt(request):
    """Give a session opened before devices existed its row, so that it can be listed and revoked.
    The session row is locked: two requests at once register one device."""
    with transaction.atomic():
        row = Session.objects.select_for_update().filter(pk=request.session.session_key).first()
        if row is None:
            return
        existing = row.get_decoded().get(SESSION_KEY)
        if existing is None:
            device = _build(request, request.user, remembered=False)
            device.save()
            existing = device.pk
        request.session[SESSION_KEY] = existing
        request.session.save()


def touch(request):
    """Record real use (called when the session is renewed, at most every few minutes)."""
    pk = request.session.get(SESSION_KEY)
    if pk is None:
        adopt(request)
        return
    agent = user_agent(request)
    LoginDevice.objects.filter(pk=pk).update(
        last_used_at=timezone.now(), ip_address=client_ip(request), user_agent=agent, label=describe(agent)
    )


def _held_by(request):
    """The remembered device whose current (or just replaced) secret this browser presents."""
    public_id, secret = _parse(request)
    device = LoginDevice.objects.filter(public_id=public_id).first() if public_id else None
    if device is None or not device.token_hash:
        return None
    given = _hash(secret)
    if constant_time_compare(given, device.token_hash) or constant_time_compare(given, device.previous_token_hash):
        return device
    return None


def restore(request):
    """Open a new session for a remembered device. Returns (user, device, new secret or None), or
    None when the credential is missing or no longer valid."""
    public_id, secret = _parse(request)
    if public_id is None:
        return None
    now = timezone.now()
    with transaction.atomic():
        device = (
            LoginDevice.objects.select_for_update(of=("self",)).select_related("user").filter(public_id=public_id)
            .first()
        )
        if device is None or not device.token_hash or not device.user.is_active:
            return None
        if not active(device.user).filter(pk=device.pk).exists():
            return None
        given = _hash(secret)
        fresh = None
        if constant_time_compare(given, device.token_hash):
            fresh = _new_secret(device, now)
        elif not constant_time_compare(given, device.previous_token_hash):
            return None
        elif now - device.rotated_at > REUSE_GRACE:
            _report_reuse(request, device)
            return None
        device.last_used_at = now
        device.ip_address = client_ip(request)
        device.save()
    login(request, device.user)
    request.session[SESSION_KEY] = device.pk  # no AUTH_AT_KEY: the password was not entered
    audit.record(request, "DEVICE_SESSION_RESTORED", obj=device, actor=device.user)
    return device.user, device, fresh


def _report_reuse(request, device):
    from apps.notifications.models import Notification
    from apps.notifications.services import notify
    from apps.security.models import SecurityEvent

    revoke(LoginDevice.objects.filter(pk=device.pk), "REUSED")
    SecurityEvent.objects.create(
        user=device.user,
        employee=getattr(device.user, "employee", None),
        kind=SecurityEvent.Kind.DEVICE_TOKEN_REUSED,
        risk_level=SecurityEvent.RiskLevel.HIGH,
        ip_address=client_ip(request),
        user_agent=user_agent(request),
        metadata={"device": device.pk, "label": device.label},
    )
    audit.record(request, "DEVICE_TOKEN_REUSED", obj=device, actor=None, metadata={"user": device.user_id})
    notify(
        [device.user],
        Notification.Type.GENERAL,
        f"A remembered device was signed out: {device.label}",
        "Its saved sign-in was used a second time, which can mean it was copied. Sign in again, and change "
        "your password if you did not expect this.",
        obj=device,
    )


def refresh_cookie(request, response):
    """Signed in on a remembered device: replace the credential about once a day, and repair a
    cookie that does not match (for example when an earlier answer never reached the browser)."""
    device = for_session(request)
    if device is None or not device.remembered:
        return
    now = timezone.now()
    with transaction.atomic():
        device = LoginDevice.objects.select_for_update().get(pk=device.pk)
        if device.revoked_at:
            return
        public_id, secret = _parse(request)
        matches = public_id == device.public_id and constant_time_compare(_hash(secret), device.token_hash)
        age = now - device.rotated_at
        # Within the grace period a mismatch is a tab that loaded together with this one.
        if age < REUSE_GRACE or (matches and age < ROTATE_AFTER):
            return
        fresh = _new_secret(device, now)
        device.save(update_fields=["token_hash", "previous_token_hash", "rotated_at"])
    set_cookie(response, device, fresh)


# --- Ending ----------------------------------------------------------------------------------


def revoke(queryset, reason, by=None):
    """Sign the devices out. Their sessions stop working with the next request."""
    return queryset.filter(revoked_at__isnull=True).update(
        revoked_at=timezone.now(), revoke_reason=reason, revoked_by=by, token_hash="", previous_token_hash=""
    )


def revoke_all(user, reason, by=None, keep=None):
    return revoke(LoginDevice.objects.filter(user=user).exclude(pk=keep), reason, by)


def sign_out_cookie(request):
    """Sign-out when the session has already ended: the remembered device must end too."""
    device = _held_by(request)
    if device is None:
        return None
    revoke(LoginDevice.objects.filter(pk=device.pk), "SIGNED_OUT", by=device.user)
    return device


def password_changed(request, user):
    """The person changed their own password: this device continues, all others are signed out."""
    current = request.session.get(SESSION_KEY)
    revoke_all(user, "PASSWORD_CHANGED", by=user, keep=current)
    LoginDevice.objects.filter(pk=current).update(stamp=password_stamp(user))
    confirm_password(request)


# --- Reauthentication ------------------------------------------------------------------------


def confirm_password(request):
    request.session[AUTH_AT_KEY] = int(timezone.now().timestamp())


def require_recent_password(request):
    """Sensitive administration needs the password typed on this device within the last
    REAUTH_SECONDS, so an unattended or remembered browser is not enough."""
    confirmed = request.session.get(AUTH_AT_KEY)
    if confirmed is None or timezone.now().timestamp() - confirmed > settings.REAUTH_SECONDS:
        raise ReauthenticationRequired
