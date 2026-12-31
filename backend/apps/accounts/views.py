from django.conf import settings
from django.contrib.auth import authenticate, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.db.models import Count, ProtectedError
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotAuthenticated, PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.core.authentication import SessionAuthentication
from apps.core.exceptions import Conflict
from apps.core.permissions import HasPermission
from apps.core.request import client_ip, user_agent
from apps.notifications.sms import send_sms
from apps.organization.models import CompanySettings
from apps.security import services as security_services

from . import devices, services
from .models import LoginDevice, Permission, Role, User
from .serializers import (
    ChangePasswordSerializer,
    LoginDeviceSerializer,
    LoginSerializer,
    MeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PermissionSerializer,
    PreferencesSerializer,
    ReauthenticateSerializer,
    RoleSerializer,
    UserSerializer,
)


def _me(user):
    user = User.objects.select_related("role", "employee__department", "employee__designation").get(pk=user.pk)
    return MeSerializer(user).data


def _welcome_wish(user):
    """Once-per-joining-event welcome: in-app flag plus an enqueued welcome SMS.

    Returned on the login response only when the employee's joining date matches the
    organization's current date and the greeting has not already been shown. SMS delivery is
    idempotent and never blocks login.
    """
    try:
        employee = user.employee
    except AttributeError:
        return None
    if not employee.is_current or not employee.joining_date:
        return None
    cs = CompanySettings.get_solo()
    today = cs.today()
    if employee.joining_date != today or employee.welcome_in_app_shown:
        return None
    wish = {
        "message": f"Welcome to Nexvra, {employee.full_name}! We're happy to have you on our team. "
        f"Wishing you a successful and wonderful journey with us!",
        "shown": True,
    }
    employee.welcome_in_app_shown = True
    employee.save(update_fields=["welcome_in_app_shown", "updated_at"])
    if not employee.welcome_sms_sent and employee.phone:
        send_sms(
            phone=employee.phone,
            body=wish["message"],
            purpose="WELCOME",
            reference=str(employee.pk),
        )
        employee.welcome_sms_sent = True
        employee.save(update_fields=["welcome_sms_sent", "updated_at"])
    return wish


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    """Sets the csrftoken cookie so the SPA can send X-CSRFToken on the login POST."""

    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"detail": "CSRF cookie set."})


class PreferencesView(APIView):
    """The signed-in person's own display preferences (theme)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(PreferencesSerializer(request.user).data)

    def patch(self, request):
        ser = PreferencesSerializer(request.user, data=request.data)
        ser.is_valid(raise_exception=True)
        User.objects.filter(pk=request.user.pk).update(**ser.validated_data)
        return Response(ser.validated_data)


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        email = data.validated_data["email"].strip().lower()
        ip = client_ip(request)
        ua = user_agent(request)
        user = authenticate(request, username=email, password=data.validated_data["password"])
        if user is None:
            security_services.detect_login(request, None, "failed", ip, ua)
            audit.record(request, "LOGIN_FAILED", metadata={"email": email}, actor=None)
            raise serializers.ValidationError({"non_field_errors": ["Invalid email or password."]})
        security_services.detect_login(request, user, "success", ip, ua)
        device, secret = devices.sign_in(request, user, data.validated_data["remember_device"])
        audit.record(
            request, "LOGIN", obj=user, actor=user, metadata={"device": device.pk, "remembered": device.remembered}
        )
        data = _me(user)
        welcome_wish = _welcome_wish(request.user)
        if welcome_wish is not None:
            data["welcome_wish"] = welcome_wish
        response = Response(data)
        if secret:
            devices.set_cookie(response, device, secret)
        elif devices.COOKIE in request.COOKIES:
            devices.delete_cookie(response)
        return response


class LogoutView(APIView):
    """Ends the session and forgets the device. Also works when the session has already expired but
    the device is still remembered; otherwise the next page load would sign the person in again."""

    permission_classes = [AllowAny]

    def post(self, request):
        if devices.COOKIE in request.COOKIES and not request.user.is_authenticated:
            SessionAuthentication().enforce_csrf(request)  # DRF checks it only for signed-in requests
        remembered = devices.sign_out_cookie(request)
        if request.user.is_authenticated:
            audit.record(request, "LOGOUT", obj=request.user)
            pk = request.session.get(devices.SESSION_KEY)
            devices.revoke(LoginDevice.objects.filter(pk=pk), "SIGNED_OUT", by=request.user)
            logout(request)
        elif remembered is not None:
            audit.record(request, "LOGOUT", obj=remembered.user, actor=remembered.user)
        else:
            raise NotAuthenticated
        response = Response(status=status.HTTP_204_NO_CONTENT)
        devices.delete_cookie(response)
        return response


class SessionView(APIView):
    """Session status for the SPA: always 200, so a logged-out visitor isn't an error. This is the
    only place a remembered device opens a new session."""

    permission_classes = [AllowAny]

    def get(self, request):
        if request.user.is_authenticated:
            response = self._answer(request.user)
            devices.refresh_cookie(request, response)
            return response
        restored = devices.restore(request)
        if restored is None:
            response = self._answer(None)
            if devices.COOKIE in request.COOKIES:
                devices.delete_cookie(response)
            return response
        user, device, secret = restored
        response = self._answer(user)
        if secret:
            devices.set_cookie(response, device, secret)
        return response

    def _answer(self, user):
        response = Response(
            {
                "authenticated": user is not None,
                "user": _me(user) if user is not None else None,
                "remember_device_days": settings.REMEMBER_DEVICE_DAYS,
            }
        )
        response["Cache-Control"] = "no-store"
        return response


class ReauthenticateView(APIView):
    """Confirm the password again before a sensitive administrative action."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = ReauthenticateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        if not request.user.check_password(ser.validated_data["password"]):
            audit.record(request, "REAUTHENTICATION_FAILED", obj=request.user)
            raise serializers.ValidationError({"password": ["The password is incorrect."]})
        devices.confirm_password(request)
        audit.record(request, "REAUTHENTICATED", obj=request.user)
        return Response({"detail": "Password confirmed."})


def _device_list(request, user):
    context = {"current": request.session.get(devices.SESSION_KEY)}
    return LoginDeviceSerializer(devices.active(user), many=True, context=context).data


def _revoke_device(request, user, pk, reason):
    device = get_object_or_404(devices.active(user), pk=pk)
    devices.revoke(LoginDevice.objects.filter(pk=device.pk), reason, by=request.user)
    audit.record(request, "DEVICE_REVOKED", obj=device, metadata={"user": user.pk, "label": device.label})
    if device.pk == request.session.get(devices.SESSION_KEY):
        logout(request)


class DeviceViewSet(viewsets.ViewSet):
    """The signed-in person's own devices."""

    permission_classes = [IsAuthenticated]
    lookup_value_regex = r"\d+"

    def list(self, request):
        return Response(_device_list(request, request.user))

    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        _revoke_device(request, request.user, pk, "SIGNED_OUT")
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["post"], url_path="revoke-others")
    def revoke_others(self, request):
        current = request.session.get(devices.SESSION_KEY)
        count = devices.revoke(devices.active(request.user).exclude(pk=current), "SIGNED_OUT", by=request.user)
        audit.record(request, "OTHER_DEVICES_REVOKED", obj=request.user, metadata={"count": count})
        return Response({"count": count})


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_me(request.user))


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        ser = ChangePasswordSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        user = request.user
        user.set_password(ser.validated_data["new_password"])
        user.save(update_fields=["password", "updated_at"])
        update_session_auth_hash(request, user)
        devices.password_changed(request, user)
        audit.record(request, "PASSWORD_CHANGED", obj=user)
        services.notify_password_changed(user, by_admin=False)
        return Response({"detail": "Password changed."})


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    def post(self, request):
        ser = PasswordResetRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = services.active_user_by_email(ser.validated_data["email"])
        if user is not None:
            services.send_password_setup_email(user, reset=True)
            audit.record(request, "PASSWORD_RESET_REQUESTED", obj=user, actor=None)
        # Same response whether or not the account exists (no enumeration).
        return Response({"detail": "If an account exists for this email, a reset link has been sent."})


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "password_reset"

    def post(self, request):
        ser = PasswordResetConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        invalid = serializers.ValidationError({"token": ["This reset link is invalid or has expired."]})
        try:
            uid = force_str(urlsafe_base64_decode(ser.validated_data["uid"]))
            user = User.objects.get(pk=uid, is_active=True)
        except (ValueError, TypeError, OverflowError, User.DoesNotExist):
            raise invalid from None
        if not default_token_generator.check_token(user, ser.validated_data["token"]):
            raise invalid
        validate_password(ser.validated_data["new_password"], user)
        user.set_password(ser.validated_data["new_password"])
        user.save(update_fields=["password", "updated_at"])
        devices.revoke_all(user, "PASSWORD_CHANGED")
        audit.record(request, "PASSWORD_RESET", obj=user, actor=user)
        services.notify_password_changed(user, by_admin=False)
        return Response({"detail": "Password has been reset. You can now log in."})


class PermissionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Permission.objects.all()
    serializer_class = PermissionSerializer
    permission_classes = [HasPermission]
    required_permissions = {"*": ("roles.view",)}
    pagination_class = None


class RoleViewSet(viewsets.ModelViewSet):
    serializer_class = RoleSerializer
    permission_classes = [HasPermission]
    required_permissions = {
        "list": ("roles.view", "users.manage", "employees.manage"),
        "retrieve": ("roles.view",),
        "*": ("roles.manage",),
    }
    pagination_class = None

    def get_queryset(self):
        return Role.objects.annotate(user_count=Count("users")).prefetch_related("permissions")

    def _audit_permissions(self, role, before):
        after = set(role.permissions.values_list("codename", flat=True))
        if before != after:
            audit.record(
                self.request,
                "ROLE_PERMISSIONS_CHANGED",
                obj=role,
                changes={"added": sorted(after - before), "removed": sorted(before - after)},
            )

    def perform_create(self, serializer):
        devices.require_recent_password(self.request)
        level = serializer.validated_data["level"]
        if level >= self.request.user.role.level:
            raise PermissionDenied("Custom roles must rank below your own role.")
        role = serializer.save(is_system=False)
        audit.record(self.request, "ROLE_CREATED", obj=role, metadata={"code": role.code})

    def perform_update(self, serializer):
        devices.require_recent_password(self.request)
        role = serializer.instance
        before = set(role.permissions.values_list("codename", flat=True))
        role = serializer.save()
        self._audit_permissions(role, before)

    def perform_destroy(self, role):
        devices.require_recent_password(self.request)
        if role.is_system:
            raise PermissionDenied("System roles cannot be deleted.")
        try:
            role.delete()
        except ProtectedError:
            raise Conflict("This role is assigned to users.") from None
        audit.record(self.request, "ROLE_DELETED", metadata={"code": role.code})


class UserViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                  mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """System user accounts (Super Admin). Users are deactivated, never deleted."""

    serializer_class = UserSerializer
    permission_classes = [HasPermission]
    required_permissions = {
        "list": ("users.view",),
        "retrieve": ("users.view",),
        "*": ("users.manage",),
    }
    search_fields = ["email", "username", "first_name", "last_name"]
    filterset_fields = ["is_active", "role__code"]
    ordering_fields = ["email", "first_name", "date_joined"]

    def get_queryset(self):
        return User.objects.select_related("role", "employee")

    @transaction.atomic
    def perform_create(self, serializer):
        devices.require_recent_password(self.request)
        services.assert_can_assign_role(self.request.user, serializer.validated_data["role"])
        password = serializer.validated_data.pop("password", "")
        user = User.objects.create_user(password=password or None, **serializer.validated_data)
        if not password:
            services.send_password_setup_email(user, reset=False)
        serializer.instance = user
        audit.record(self.request, "USER_CREATED", obj=user, metadata={"role": user.role.code})

    @transaction.atomic
    def perform_update(self, serializer):
        devices.require_recent_password(self.request)
        user = serializer.instance
        actor = self.request.user
        data = serializer.validated_data
        services.assert_can_edit_user(actor, user, data.get("role"), data.get("is_active"))
        fields = ["email", "username", "first_name", "last_name", "role", "is_active"]
        before = audit.snapshot(user, fields)
        password = data.pop("password", "")
        user = serializer.save()
        if password:
            user.set_password(password)
            user.save(update_fields=["password", "updated_at"])
            devices.revoke_all(user, "PASSWORD_CHANGED", by=actor)
        changes = audit.diff(before, audit.snapshot(user, fields))
        if password:
            changes["password"] = "set"  # nosec B105 - audit marker, not a password
            services.notify_password_changed(user, by_admin=True)
        audit.record(self.request, "USER_UPDATED", obj=user, changes=changes)

    @action(detail=True, methods=["get"])
    def devices(self, request, pk=None):
        """Where this person is signed in."""
        return Response(_device_list(request, self.get_object()))

    @action(detail=True, methods=["post"], url_path=r"devices/(?P<device_id>\d+)/revoke")
    def revoke_device(self, request, pk=None, device_id=None):
        user = self.get_object()
        if user.pk != request.user.pk:
            services.assert_can_manage_user(request.user, user)
        _revoke_device(request, user, device_id, "ADMIN")
        return Response(status=status.HTTP_204_NO_CONTENT)
