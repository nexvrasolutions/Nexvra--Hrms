"""Web Push delivery (VAPID).

Design notes:

* Push is an *addition*, never a replacement: notifications are always stored and the app keeps
  polling, so a user with push disabled (or a browser without support) loses nothing.
* A push endpoint is a capability URL. Registrations are therefore validated against the known
  push services (this also blocks using the server as an SSRF proxy) and are never echoed back
  or logged.
* Failures are isolated: one broken device can never fail the request that triggered the
  notification. Expired endpoints (404/410) are deleted; other failures are counted and retried
  on the next notification.
* Spam guard: the same event is pushed at most once per COALESCE_SECONDS per device, which
  matters for collapsed message alerts.
"""

import hashlib
import json
import logging

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .models import Notification, NotificationPreference, PushSubscription

logger = logging.getLogger(__name__)

COALESCE_SECONDS = 120
MAX_SUBSCRIPTIONS_PER_USER = 10
REQUEST_TIMEOUT_SECONDS = 5

# Endpoints are handed to the push service by the browser; only these services are accepted.
ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "notify.windows.com",
    "web.push.apple.com",
    "push.apple.com",
)

# Security notifications are always pushed: muting them would hide a compromise.
ALWAYS_PUSHED = frozenset({Notification.Type.PASSWORD_CHANGED})


def vapid():
    public_key = getattr(settings, "VAPID_PUBLIC_KEY", "") or ""
    private_key = getattr(settings, "VAPID_PRIVATE_KEY", "") or ""
    subject = getattr(settings, "VAPID_SUBJECT", "") or "mailto:hr@example.com"
    # systemd EnvironmentFile values cannot span lines, so operators usually paste the PEM
    # with literal \n escapes; accept both that form and a real multi-line key.
    return {"public_key": public_key, "private_key": private_key.replace("\\n", "\n"), "subject": subject}


def enabled():
    keys = vapid()
    return bool(keys["public_key"] and keys["private_key"])


def endpoint_allowed(endpoint):
    """Only the well-known push services may be registered (prevents SSRF and junk rows)."""
    try:
        from urllib.parse import urlparse

        parsed = urlparse(endpoint)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host == allowed or host.endswith(f".{allowed}") for allowed in ALLOWED_PUSH_HOSTS)


def muteable_types():
    return [value for value in Notification.Type.values if value not in ALWAYS_PUSHED]


def state_for(user):
    """What the app needs to render the push settings: no secrets, no endpoints."""
    preference = NotificationPreference.for_user(user)
    muted = [value for value in preference.muted_types if value in Notification.Type.values]
    return {
        "enabled": enabled(),
        "public_key": vapid()["public_key"] if enabled() else "",
        "subscribed": PushSubscription.objects.filter(user=user).count(),
        "push_enabled": preference.push_enabled,
        "muted_types": muted,
        "muteable_types": muteable_types(),
        "always_pushed": sorted(ALWAYS_PUSHED),
    }


def subscribe(user, endpoint, p256dh, auth, user_agent=""):
    """Create or refresh this device's subscription. Idempotent per endpoint."""
    subscription, created = PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": user,
            "p256dh": p256dh,
            "auth": auth,
            "user_agent": (user_agent or "")[:300],
            "failure_count": 0,
        },
    )
    # A device that re-subscribes must not keep an old, broken registration.
    stale = PushSubscription.objects.filter(user=user).order_by("-created_at")[MAX_SUBSCRIPTIONS_PER_USER:]
    if stale:
        PushSubscription.objects.filter(pk__in=[row.pk for row in stale]).delete()
    return subscription, created


def unsubscribe(user, endpoint):
    deleted, _ = PushSubscription.objects.filter(user=user, endpoint=endpoint).delete()
    return bool(deleted)


def build_payload(title, message, url):
    return {"title": title[:120], "body": (message or "")[:300], "url": url, "tag": "nexvra-hrms"}


def _deliver(subscription, payload):
    """Send to one device. Returns True on success. Never raises."""
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:  # pragma: no cover - dependency present in production
        logger.warning("Web push skipped: pywebpush is not installed")
        return False

    keys = vapid()
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=json.dumps(payload),
            vapid_private_key=keys["private_key"],
            vapid_claims={"sub": keys["subject"]},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            # The browser dropped this subscription: forget it.
            subscription.delete()
        else:
            PushSubscription.objects.filter(pk=subscription.pk).update(
                last_failure_at=timezone.now(), failure_count=subscription.failure_count + 1
            )
            logger.warning("Web push delivery failed (status=%s)", status)
        return False
    except Exception:  # network errors, bad keys, provider hiccups
        PushSubscription.objects.filter(pk=subscription.pk).update(
            last_failure_at=timezone.now(), failure_count=subscription.failure_count + 1
        )
        logger.warning("Web push delivery failed (transport error)")
        return False
    PushSubscription.objects.filter(pk=subscription.pk).update(last_success_at=timezone.now())
    return True


def push_to_users(users, type, title, message="", url="/notifications"):
    """Push one event to every device of every recipient that wants it.

    Returns the number of successful deliveries. Safe to call outside a request.
    """
    if not enabled():
        return 0
    payload = build_payload(title, message, url or "/notifications")
    delivered = 0
    for user in users:
        if user is None or not user.is_active:
            continue
        preference = NotificationPreference.for_user(user)
        if not preference.push_enabled:
            continue
        if type in preference.muted_types and type not in ALWAYS_PUSHED:
            continue
        # One push per event per user, even if the same thing fires twice (double click, retry).
        digest = hashlib.sha1(f"{user.pk}:{type}:{title}".encode()).hexdigest()
        if not cache.add(f"push:{digest}", 1, COALESCE_SECONDS):
            continue
        for subscription in PushSubscription.objects.filter(user=user):
            if _deliver(subscription, payload):
                delivered += 1
    return delivered
