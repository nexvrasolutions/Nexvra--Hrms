from django.db import migrations


def forwards(apps, schema_editor):
    from apps.accounts.rbac import sync_rbac

    # New code only: tasks.assign (all four system roles). Role customisations are preserved.
    sync_rbac(apps.get_model("accounts", "Permission"), apps.get_model("accounts", "Role"))


class Migration(migrations.Migration):
    dependencies = [("accounts", "0012_logindevice")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
