"""Role permissions. An Administrator can change them on the Roles & permissions screen; this file holds the
catalogue and the defaults used until a change is saved. Division scoping and ownership rules stay in code."""
from .models import Role

CATALOG = [
    # (code, label, group)
    ("register_complaint", "Register complaints received by phone, letter, walk-in or email", "Registration"),
    ("triage", "Confirm category, priority and triage", "Triage"),
    ("assign", "Assign or reassign an officer", "Triage"),
    ("refer", "Refer to another division", "Triage"),
    ("not_in_mandate", "Close as not within BICMA jurisdiction", "Triage"),
    ("start", "Start an investigation", "Investigation"),
    ("save_findings", "Record findings, action taken and recommendation", "Investigation"),
    ("request_info", "Request information from the complainant", "Investigation"),
    ("return", "Return a case to the Division Head with a reason", "Investigation"),
    ("resume", "Resume after waiting for information", "Investigation"),
    ("resolve", "Propose a resolution", "Investigation"),
    ("message", "Send public messages to the complainant", "Communication"),
    ("note", "Add internal notes", "Communication"),
    ("stakeholder_review", "Send the notice to the provider", "Communication"),
    ("mgmt_approve", "Accept or reject a resolution submitted for supervisor approval", "Decision"),
    ("send_back", "Send a case returned by supervisor back to the officer", "Decision"),
    ("send_to_management", "Send submitted findings to the Supervisor for approval", "Decision"),
    ("approve", "Approve a resolution and close the case", "Decision"),
    ("reject", "Return a resolution to the officer", "Decision"),
    ("reopen", "Reopen a closed case", "Decision"),
    ("view_reports", "View reports", "Reports"),
    ("export_reports", "Export reports (CSV, Excel, PDF)", "Reports"),
]
CODES = [c for c, _, _ in CATALOG]

_OFFICER = {"register_complaint", "triage", "start", "save_findings", "request_info", "resume", "return", "resolve", "message", "note", "view_reports"}
DEFAULTS = {
    Role.INVESTIGATOR: set(_OFFICER),
    Role.FOCAL: _OFFICER | {"assign", "refer", "not_in_mandate", "stakeholder_review", "send_back", "send_to_management", "approve", "reject", "reopen", "export_reports"},
    Role.SUPER_ADMIN: set(CODES),  # the Administrator can do everything in the list: register, triage, assign, investigate, decide, reports
    Role.SUPERVISOR: {"view_reports", "export_reports", "mgmt_approve"},
}


def role_perms(role):
    """Effective permission codes for a role code: the defaults of its base role, overridden by saved changes."""
    from .models import RoleDef, RolePermission
    base = role if role in DEFAULTS else RoleDef.objects.filter(code=role).values_list("base", flat=True).first()
    perms = set(DEFAULTS.get(base, set()))
    for row in RolePermission.objects.filter(role=role):
        (perms.add if row.allowed else perms.discard)(row.code)
    return perms


def has_perm(user, code):
    return bool(user and user.is_authenticated and user.is_active and code in role_perms(user.role))
