from django.db import migrations, models


def forwards(apps, schema_editor):
    # Owner decision (2026-12-26): leaving the company disables the sign-in. Runs once; it can be
    # switched off again in Settings. Accounts of people who left earlier are not touched.
    apps.get_model("organization", "CompanySettings").objects.update(deactivate_user_on_exit=True)


class Migration(migrations.Migration):
    dependencies = [("organization", "0007_inactivity_check_out_off")]
    operations = [
        migrations.AlterField(
            model_name="companysettings",
            name="deactivate_user_on_exit",
            field=models.BooleanField(default=True, help_text="Recommended: disable the sign-in on exit."),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
