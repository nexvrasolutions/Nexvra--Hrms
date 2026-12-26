from django.urls import path

from . import views

urlpatterns = [
    path("csrf/", views.CsrfView.as_view(), name="auth-csrf"),
    path("login/", views.LoginView.as_view(), name="auth-login"),
    path("logout/", views.LogoutView.as_view(), name="auth-logout"),
    path("me/", views.MeView.as_view(), name="auth-me"),
    path("preferences/", views.PreferencesView.as_view(), name="auth-preferences"),
    path("session/", views.SessionView.as_view(), name="auth-session"),
    path("reauthenticate/", views.ReauthenticateView.as_view(), name="auth-reauthenticate"),
    path("devices/", views.DeviceViewSet.as_view({"get": "list"}), name="auth-devices"),
    path(
        "devices/revoke-others/",
        views.DeviceViewSet.as_view({"post": "revoke_others"}),
        name="auth-devices-revoke-others",
    ),
    path("devices/<int:pk>/revoke/", views.DeviceViewSet.as_view({"post": "revoke"}), name="auth-device-revoke"),
    path("change-password/", views.ChangePasswordView.as_view(), name="auth-change-password"),
    path("password-reset/", views.PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path("password-reset/confirm/", views.PasswordResetConfirmView.as_view(), name="auth-password-reset-confirm"),
]
