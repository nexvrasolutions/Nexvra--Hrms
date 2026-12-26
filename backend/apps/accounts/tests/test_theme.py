import pytest

from apps.accounts.models import User
from conftest import PASSWORD

pytestmark = pytest.mark.django_db
URL = "/api/auth/preferences/"


def test_theme_is_saved_per_person_and_survives_a_new_login(org, client_for, anon):
    alice, bob = client_for(org["alice"]), client_for(org["bob"])
    assert alice.get("/api/auth/me/").data["theme"] == "system"
    assert alice.patch(URL, {"theme": "dark"}, format="json").status_code == 200
    assert bob.patch(URL, {"theme": "light"}, format="json").status_code == 200
    alice.post("/api/auth/logout/")
    res = anon.post("/api/auth/login/", {"email": org["alice"].user.email, "password": PASSWORD}, format="json")
    assert res.data["theme"] == "dark"
    assert bob.get("/api/auth/session/").data["user"]["theme"] == "light"


@pytest.mark.parametrize("body", [{"theme": "neon"}, {"theme": ""}, {}])
def test_only_known_themes(org, client_for, body):
    assert client_for(org["alice"]).patch(URL, body, format="json").status_code == 400


def test_preferences_change_nothing_else_and_need_a_login(org, client_for, anon):
    alice = client_for(org["alice"])
    alice.patch(URL, {"theme": "light", "email": "x@example.test", "is_staff": True, "id": org["bob"].user_id},
                format="json")
    user = User.objects.get(pk=org["alice"].user_id)
    assert user.theme == "light" and user.email == org["alice"].user.email and not user.is_staff
    assert User.objects.get(pk=org["bob"].user_id).theme == "system"
    assert anon.patch(URL, {"theme": "dark"}, format="json").status_code in (401, 403)
