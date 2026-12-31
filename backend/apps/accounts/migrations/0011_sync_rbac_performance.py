from django.db import migrations


def forwards(apps, schema_editor):
    from apps.accounts.rbac import sync_rbac

    # New codes only: performance.view_team (Manager, HR Admin), performance.view_all (HR Admin),
    # performance.manage (Super Admin). Existing role customisations are preserved.
    sync_rbac(apps.get_model("accounts", "Permission"), apps.get_model("accounts", "Role"))


class Migration(migrations.Migration):
    dependencies = [("accounts", "0010_user_theme")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
