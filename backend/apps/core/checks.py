"""Deployment checks (`manage.py check --deploy`) for Nexvra-specific settings."""

from django.conf import settings
from django.core.checks import Tags, Warning, register

# Shorter idle limits sign people out during a normal working day (meetings, lunch, reading).
MIN_SESSION_SECONDS = 8 * 60 * 60
LONG_REMEMBER_DAYS = 400


@register(Tags.security, deploy=True)
def nexvra_deploy_checks(app_configs, **kwargs):
    issues = []
    if "console" in settings.EMAIL_BACKEND or "locmem" in settings.EMAIL_BACKEND:
        issues.append(
            Warning(
                "Emails are not delivered (EMAIL_BACKEND is the console/locmem backend).",
                hint="Set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend and the EMAIL_* variables.",
                id="nexvra.W001",
            )
        )
    backup = settings.BACKUP_DIR.resolve()
    for public in (settings.STATIC_ROOT, settings.PRIVATE_MEDIA_ROOT):
        public = public.resolve()
        if backup == public or public in backup.parents:
            issues.append(
                Warning(
                    f"BACKUP_DIR ({backup}) is inside {public}.",
                    hint="Keep backups outside static/media directories.",
                    id="nexvra.W002",
                )
            )
    if not settings.FRONTEND_URL.startswith("https://"):
        issues.append(
            Warning(
                "FRONTEND_URL is not https:// - links in password-reset and account emails will be insecure.",
                hint="Set FRONTEND_URL=https://<your-domain>.",
                id="nexvra.W003",
            )
        )
    if settings.SESSION_COOKIE_AGE < MIN_SESSION_SECONDS:
        issues.append(
            Warning(
                f"SESSION_COOKIE_AGE is {settings.SESSION_COOKIE_AGE} seconds: users are signed out after "
                f"{settings.SESSION_COOKIE_AGE // 60} minutes without use.",
                hint="Remove SESSION_COOKIE_AGE from the environment (default: 30 days) or set at least 28800.",
                id="nexvra.W004",
            )
        )
    if settings.REMEMBER_DEVICE_DAYS > LONG_REMEMBER_DAYS:
        issues.append(
            Warning(
                f"REMEMBER_DEVICE_DAYS is {settings.REMEMBER_DEVICE_DAYS}: a lost or stolen device stays signed in "
                "until somebody signs it out.",
                hint="Read docs/remember-device.md. 365 or less is recommended.",
                id="nexvra.W005",
            )
        )
    return issues
