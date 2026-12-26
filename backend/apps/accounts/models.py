import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.functional import cached_property

from apps.core.models import TimeStampedModel

from . import rbac, usernames


class Permission(models.Model):
    codename = models.CharField(max_length=64, unique=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["codename"]

    def __str__(self):
        return self.codename


class Role(TimeStampedModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=64, unique=True)
    level = models.PositiveSmallIntegerField(help_text="Higher level outranks lower; used to prevent escalation.")
    is_system = models.BooleanField(default=False)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="roles")

    class Meta:
        ordering = ["-level", "name"]

    def __str__(self):
        return self.name

    @property
    def is_super_admin(self):
        return self.code == rbac.SUPER_ADMIN


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, email, password, **extra):
        if not email:
            raise ValueError("Email is required.")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        if not user.username:
            user.username = usernames.generate_unique(self.model, user.email)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        if "role" not in extra and "role_id" not in extra:
            extra["role"] = Role.objects.get(code=rbac.EMPLOYEE)
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra["role"] = Role.objects.get(code=rbac.SUPER_ADMIN)
        extra["is_staff"] = True
        extra["is_superuser"] = True
        return self._create(email, password, **extra)

    def get_by_natural_key(self, email):
        return self.get(email__iexact=email)


class User(AbstractBaseUser, PermissionsMixin):
    class Theme(models.TextChoices):
        LIGHT = "light", "Light"
        DARK = "dark", "Dark"
        SYSTEM = "system", "System default"

    email = models.EmailField(max_length=254, unique=True)
    username = models.CharField(
        max_length=usernames.USERNAME_MAX_LENGTH,
        unique=True,
        null=True,
        blank=True,
        validators=[usernames.validate_username],
        help_text="Public @handle used to find people. Relationships use the internal id, never this.",
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="users")
    theme = models.CharField(
        max_length=6, choices=Theme.choices, default=Theme.SYSTEM, help_text="Display theme, per person."
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False, help_text="Can log into the Django admin (dev only).")
    date_joined = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["first_name"]

    class Meta:
        ordering = ["first_name", "last_name"]
        constraints = [models.UniqueConstraint(Lower("email"), name="user_email_ci_unique")]

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        self.username = usernames.normalize(self.username) or None
        super().save(*args, **kwargs)
        if not self.is_active:
            # Suspended: signed out everywhere, and still signed out if the account is enabled again.
            from . import devices

            devices.revoke_all(self, "ACCOUNT_DISABLED")

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @cached_property
    def permission_codes(self):
        if not self.is_active or self.role_id is None:
            return frozenset()
        if self.role.is_super_admin:
            return frozenset(Permission.objects.values_list("codename", flat=True))
        return frozenset(self.role.permissions.values_list("codename", flat=True))

    def has_permission(self, code):
        return code in self.permission_codes

    @property
    def is_super_admin(self):
        return self.role_id is not None and self.role.is_super_admin

    def can_manage_role(self, role):
        """Escalation guard: only roles strictly below the actor's own level."""
        if self.is_super_admin:
            return True
        return role.level < self.role.level


class LoginDevice(models.Model):
    """One browser a person signed in with (see devices.py). Rows are kept after they end."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="login_devices")
    label = models.CharField(max_length=80)
    user_agent = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(default=timezone.now)
    remembered = models.BooleanField(default=False)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Remembered devices only.")
    # Hashes of the refresh credential; the credential itself is never stored.
    token_hash = models.CharField(max_length=64, blank=True)
    previous_token_hash = models.CharField(max_length=64, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)
    stamp = models.CharField(max_length=64, help_text="Changes with the password.")
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revoke_reason = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["-last_used_at", "-id"]
        indexes = [models.Index(fields=["user", "revoked_at"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(remembered=False) | models.Q(expires_at__isnull=False),
                name="login_device_remembered_expires",
            )
        ]

    def __str__(self):
        return f"{self.user_id} {self.label}"
