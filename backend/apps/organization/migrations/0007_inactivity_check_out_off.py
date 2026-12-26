import django.core.validators
from django.db import migrations, models


def forwards(apps, schema_editor):
    # Owner decision (2026-12-26): nobody is checked out for being inactive on the website.
    # Runs once; HR can set a limit again in Settings. Attendance records are not touched.
    apps.get_model("organization", "CompanySettings").objects.update(inactivity_timeout_minutes=None)


class Migration(migrations.Migration):
    dependencies = [("organization", "0006_dual_attendance_verification")]
    operations = [
        migrations.AlterField(
            model_name="companysettings",
            name="inactivity_timeout_minutes",
            field=models.PositiveSmallIntegerField(
                blank=True,
                default=None,
                help_text="Automatic check-out / overtime stop after this much inactivity. Empty = off (owner policy).",
                null=True,
                validators=[
                    django.core.validators.MinValueValidator(5),
                    django.core.validators.MaxValueValidator(480),
                ],
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
