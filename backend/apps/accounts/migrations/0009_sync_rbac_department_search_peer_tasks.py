from django.db import migrations


def forwards(apps, schema_editor):
    from apps.accounts.rbac import sync_rbac

    # Grants the new codes to the system roles that hold them by default:
    #   employees.view_department  -> EMPLOYEE, MANAGER, HR_ADMIN, SUPER_ADMIN
    #   tasks.assign_peer          -> EMPLOYEE, MANAGER, HR_ADMIN, SUPER_ADMIN
    #   tasks.approve_team         -> MANAGER, HR_ADMIN, SUPER_ADMIN
    # Existing role customisations are preserved: sync_rbac only adds codes that are new.
    sync_rbac(apps.get_model("accounts", "Permission"), apps.get_model("accounts", "Role"))


class Migration(migrations.Migration):
    dependencies = [("accounts", "0008_sync_rbac_meetings_resume")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
