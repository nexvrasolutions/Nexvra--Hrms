from django.db import migrations


def forwards(apps, schema_editor):
    from apps.performance.badges import INITIAL

    BadgeCategory = apps.get_model("performance", "BadgeCategory")
    for code, name, description, criteria in INITIAL:
        BadgeCategory.objects.get_or_create(
            code=code, defaults={"name": name, "description": description, "criteria": criteria}
        )


class Migration(migrations.Migration):
    dependencies = [("performance", "0001_initial")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
