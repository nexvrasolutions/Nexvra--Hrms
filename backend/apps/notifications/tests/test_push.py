"""Web Push: registration, preferences, delivery and failure handling.

Delivery is exercised through the real `notify()` path with `pywebpush.webpush` replaced by a
recorder - the push service itself is the only thing outside our control.
"""

import pytest
from django.core.cache import cache

from apps.notifications import push
from apps.notifications.models import Notification, NotificationPreference, PushSubscription
from apps.notifications.services import notify

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"
KEYS = {"p256dh": "BOrn0examplekey", "auth": "authsecret"}


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def vapid(settings):
    settings.VAPID_PUBLIC_KEY = "public-key"
    settings.VAPID_PRIVATE_KEY = "private-key"
    settings.VAPID_SUBJECT = "mailto:hr@example.test"
    return settings


@pytest.fixture
def sent(monkeypatch):
    """Records every delivery attempt instead of calling the push service."""
    calls = []

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, timeout):
        calls.append({"endpoint": subscription_info["endpoint"], "data": data, "keys": subscription_info["keys"]})

    import pywebpush

    monkeypatch.setattr(pywebpush, "webpush", fake_webpush)
    return calls


def subscribe(client, endpoint=ENDPOINT, keys=KEYS):
    return client.post("/api/notifications/push/subscribe/", {"endpoint": endpoint, "keys": keys}, format="json")


def test_push_state_is_disabled_without_vapid_keys(client_for, make_employee):
    client = client_for(make_employee())
    response = client.get("/api/notifications/push/")

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["public_key"] == ""
    assert body["subscribed"] == 0
    # Nothing secret is ever returned.
    assert "private" not in str(body).lower()


def test_subscribe_stores_the_device_but_never_returns_it(client_for, make_employee, vapid):
    employee = make_employee()
    client = client_for(employee)

    response = subscribe(client)

    assert response.status_code == 201
    assert response.json()["subscribed"] == 1
    assert "endpoint" not in response.json()
    subscription = PushSubscription.objects.get()
    assert subscription.user == employee.user
    assert subscription.p256dh == KEYS["p256dh"]


def test_subscribe_is_idempotent_per_endpoint(client_for, make_employee, vapid):
    client = client_for(make_employee())

    assert subscribe(client).status_code == 201
    assert subscribe(client).status_code == 201

    assert PushSubscription.objects.count() == 1


def test_only_known_push_services_are_accepted(client_for, make_employee, vapid):
    client = client_for(make_employee())

    # An internal address would turn the server into an SSRF proxy.
    for endpoint in (
        "https://169.254.169.254/latest/meta-data/",
        "http://fcm.googleapis.com/fcm/send/x",
        "https://evil.example.com/push",
    ):
        response = subscribe(client, endpoint=endpoint)
        assert response.status_code == 400, endpoint
    assert PushSubscription.objects.count() == 0


def test_unsubscribe_removes_only_own_device(client_for, make_employee, vapid):
    owner = client_for(make_employee())
    other = client_for(make_employee())
    subscribe(owner)

    assert other.post("/api/notifications/push/unsubscribe/", {"endpoint": ENDPOINT}, format="json").status_code == 200
    assert PushSubscription.objects.count() == 1  # untouched

    assert owner.post("/api/notifications/push/unsubscribe/", {"endpoint": ENDPOINT}, format="json").status_code == 200
    assert PushSubscription.objects.count() == 0


def test_preferences_can_mute_types_but_never_security(client_for, make_employee):
    client = client_for(make_employee())

    response = client.patch(
        "/api/notifications/preferences/",
        {"push_enabled": True, "muted_types": ["TASK_RESPONSE", "PASSWORD_CHANGED"]},
        format="json",
    )

    assert response.status_code == 200
    assert response.json()["muted_types"] == ["TASK_RESPONSE"]
    assert NotificationPreference.objects.get().muted_types == ["TASK_RESPONSE"]


def test_a_notification_is_pushed_to_every_device(
    client_for, make_employee, vapid, sent, django_capture_on_commit_callbacks
):
    employee = make_employee()
    client = client_for(employee)
    subscribe(client)
    subscribe(client, endpoint="https://updates.push.services.mozilla.com/wpush/v2/xyz")

    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "New task", "Do the thing", obj=None)

    assert len(sent) == 2
    assert {call["endpoint"] for call in sent} == {ENDPOINT, "https://updates.push.services.mozilla.com/wpush/v2/xyz"}
    assert "New task" in sent[0]["data"]


def test_push_is_skipped_when_disabled_or_muted(
    client_for, make_employee, vapid, sent, django_capture_on_commit_callbacks
):
    employee = make_employee()
    client = client_for(employee)
    subscribe(client)

    client.patch("/api/notifications/preferences/", {"push_enabled": False}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "Hidden", "", obj=None)
    assert sent == []

    client.patch(
        "/api/notifications/preferences/", {"push_enabled": True, "muted_types": ["TASK_REMINDER"]}, format="json"
    )
    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_REMINDER, "Muted", "", obj=None)
    assert sent == []

    # A security notification ignores the mute list.
    client.patch("/api/notifications/preferences/", {"muted_types": ["PASSWORD_CHANGED"]}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.PASSWORD_CHANGED, "Password changed", "", obj=None)
    assert len(sent) == 1


def test_the_same_event_is_not_pushed_twice(client_for, make_employee, vapid, sent, django_capture_on_commit_callbacks):
    employee = make_employee()
    subscribe(client_for(employee))

    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "New task", "", obj=None)
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "New task", "", obj=None)

    assert len(sent) == 1


def test_an_expired_subscription_is_deleted(
    client_for, make_employee, vapid, monkeypatch, django_capture_on_commit_callbacks
):
    from pywebpush import WebPushException

    employee = make_employee()
    subscribe(client_for(employee))

    class Response:
        status_code = 410

    def gone(*args, **kwargs):
        raise WebPushException("Gone", response=Response())

    import pywebpush

    monkeypatch.setattr(pywebpush, "webpush", gone)

    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "New task", "", obj=None)

    assert PushSubscription.objects.count() == 0


def test_a_provider_error_never_breaks_the_notification(
    client_for, make_employee, vapid, monkeypatch, django_capture_on_commit_callbacks
):
    employee = make_employee()
    subscribe(client_for(employee))

    def boom(*args, **kwargs):
        raise OSError("network down")

    import pywebpush

    monkeypatch.setattr(pywebpush, "webpush", boom)

    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "Still stored", "", obj=None)

    # The in-app notification is unaffected, and the failure is counted for retry.
    assert Notification.objects.filter(recipient=employee.user, title="Still stored").exists()
    assert PushSubscription.objects.get().failure_count == 1


def test_push_payload_links_to_the_entity(client_for, make_employee, vapid, sent, django_capture_on_commit_callbacks):
    from apps.tasks.models import Task

    employee = make_employee()
    subscribe(client_for(employee))
    task = Task.objects.create(title="Linked task", assigned_to=employee)

    with django_capture_on_commit_callbacks(execute=True):
        notify([employee.user], Notification.Type.TASK_ASSIGNED, "New task", "", obj=task)

    import json

    payload = json.loads(sent[0]["data"])
    assert payload["url"] == f"/tasks?task={task.pk}"


def test_the_private_key_may_be_pasted_with_escaped_newlines(settings):
    settings.VAPID_PUBLIC_KEY = "public-key"
    settings.VAPID_PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\\nMIGexample\\n-----END PRIVATE KEY-----\\n"

    keys = push.vapid()

    assert keys["private_key"].count("\n") == 3
    assert push.enabled() is True


def test_endpoint_allowlist_accepts_each_known_service():
    for endpoint in (
        "https://fcm.googleapis.com/fcm/send/1",
        "https://updates.push.services.mozilla.com/wpush/v2/1",
        "https://wns2-par02p.notify.windows.com/w/?token=1",
        "https://web.push.apple.com/QG1",
    ):
        assert push.endpoint_allowed(endpoint), endpoint
    assert not push.endpoint_allowed("https://fcm.googleapis.com.evil.test/x")
    assert not push.endpoint_allowed("not a url")
