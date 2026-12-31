from django.db import migrations, models


def forwards(apps, schema_editor):
    # Until now only HR assigned tasks directly; the rest came from a colleague's approved request.
    apps.get_model("tasks", "Task").objects.filter(source_request__isnull=False).update(needs_validation=True)


class Migration(migrations.Migration):
    dependencies = [("tasks", "0004_categories_review_timing")]
    operations = [
        migrations.AddField(
            model_name="task",
            name="needs_validation",
            field=models.BooleanField(
                default=False,
                help_text="Assigned by a colleague: counts for performance only after HR or the manager reviewed it.",
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
