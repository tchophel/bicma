from django.db import migrations

# The Administrator role gets every permission in the list. Saved changes that switched some off are replaced (a person can still switch
# any of them off again on the Roles & permissions screen afterwards).
CODES = ["register_complaint", "triage", "assign", "refer", "not_in_mandate", "start", "save_findings", "request_info", "return", "resume", "resolve",
         "message", "note", "stakeholder_review", "mgmt_approve", "send_back", "send_to_management", "approve", "reject", "reopen", "view_reports", "export_reports"]


def grant(apps, schema_editor):
    RolePermission = apps.get_model("accounts", "RolePermission")
    for code in CODES:
        RolePermission.objects.update_or_create(role="super_admin", code=code, defaults={"allowed": True})


class Migration(migrations.Migration):
    dependencies = [("accounts", "0017_staff_dates")]
    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
