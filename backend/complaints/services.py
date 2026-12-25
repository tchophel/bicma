import datetime as dt
import logging

from django.conf import settings
from core import sms
from core.email import send_mail
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User, roles_with_base
from core import audit
from core import workflowconfig as wf
from core.models import NotificationLog, Priority
from core.notifications import notify

from .models import CaseMessage, Complaint, InternalStatus as S, OPEN_STATUSES, StatusHistory, next_reference

log = logging.getLogger(__name__)


class WorkflowError(Exception):
    """A requested change is not allowed by the workflow."""

    def __init__(self, detail, field=None):
        super().__init__(detail)
        self.detail = detail
        self.field = field


# ---------------------------------------------------------------- timelines
def add_working_days(start, days):
    """Add working days (Monday to Friday)."""
    cur = start
    left = int(days)
    while left > 0:
        cur += dt.timedelta(days=1)
        if cur.weekday() < 5:
            left -= 1
    return cur


def apply_priority(complaint, priority):
    """Record the priority and the response / resolution due dates (counted from receipt)."""
    complaint.priority = priority
    if priority:
        base = complaint.created_at or timezone.now()
        complaint.response_due_at = add_working_days(base, priority.response_days)
        complaint.resolution_due_at = add_working_days(base, priority.resolution_days)
    else:
        complaint.response_due_at = complaint.resolution_due_at = None


def _pause(complaint, now):
    if complaint.paused_at is None:
        complaint.paused_at = now


def _resume(complaint, now):
    """Clock was paused (Awaiting information): push the due dates out by the paused time."""
    if complaint.paused_at is not None:
        gap = now - complaint.paused_at
        for f in ("response_due_at", "resolution_due_at"):
            if getattr(complaint, f):
                setattr(complaint, f, getattr(complaint, f) + gap)
        complaint.paused_at = None


# ---------------------------------------------------------------- email
class _Safe(dict):
    def __missing__(self, key):
        return ""


DEFAULT_TEMPLATES = {
    "acknowledgement": ("Complaint received", "complainant", "Your complaint {subject} has been received.\n\nReference number: {reference}\nTrack it at: {tracking_url}\n\nBICMA"),
    "status_change": ("Update on complaint {reference}", "complainant", "The status of your complaint {reference} is now: {status}.\n\n{message}\n\nTrack it at: {tracking_url}\n\nBICMA"),
    "info_request": ("Information needed for complaint {reference}", "complainant", "BICMA needs more information to continue with complaint {reference}:\n\n{message}\n\nReply at: {tracking_url}\n\nBICMA"),
    "resolution": ("Complaint {reference} resolved", "complainant", "Your complaint {reference} has been resolved.\n\n{message}\n\nBICMA"),
    "closure": ("Complaint {reference} closed", "complainant", "Your complaint {reference} has been closed.\n\n{message}\n\nBICMA"),
    "not_within_mandate": ("Complaint {reference}: outside BICMA jurisdiction", "complainant", "Your complaint {reference} is outside BICMA's jurisdiction and has been closed.\n\n{message}\n\nBICMA"),
    "stakeholder_review": ("Complaint {reference}: BICMA initial review", "provider", "BICMA has completed an initial review of complaint {reference} concerning {category}.\n\n{message}\n\nPlease respond to BICMA.\n\nBICMA"),
    "assignment": ("Complaint {reference} assigned to you", "officer", "Complaint {reference} ({subject}) has been assigned to you."),
    "referral": ("Complaint {reference} referred to your division", "division_head", "Complaint {reference} ({subject}) has been referred to {division} for review and assignment.\n\n{message}"),
    "returned": ("Complaint {reference} returned to Division Head", "division_head", "Complaint {reference} ({subject}) has been returned by the assigned officer for reassignment or direction.\n\nReason: {message}"),
    "resolution_submitted": ("Complaint {reference}: resolution awaiting approval", "division_head", "A resolution for complaint {reference} ({subject}) has been submitted for your approval."),
    "resolution_rejected": ("Complaint {reference}: resolution returned", "officer", "The resolution for complaint {reference} ({subject}) was returned for further work.\n\n{message}"),
    "approval_requested": ("Complaint {reference}: resolution awaiting your approval", "supervisor", "The investigating officer has submitted findings for complaint {reference} ({subject}) for supervisor approval."),
    "management_rejected": ("Complaint {reference}: returned by supervisor", "division_head", "The Supervisor did not accept the findings for complaint {reference} ({subject}). Please decide: send it back to the investigating officer or assign another officer.\n\nReason: {message}"),
    "followup_added": ("Complaint {reference}: complainant added information", "officer", "The complainant has added more information or documents to complaint {reference} ({subject}). Open the case to read it."),
    "info_reply": ("Complaint {reference}: complainant replied", "officer", "The complainant has replied to the information request on complaint {reference} ({subject})."),
}


def render_template(event, complaint, message=""):
    if event not in DEFAULT_TEMPLATES:
        return None, None
    subject, _, body = DEFAULT_TEMPLATES[event]
    values = _Safe(
        reference=complaint.reference, subject=complaint.subject, status=complaint.get_internal_status_display(),
        category=complaint.category.name if complaint.category else "", provider=complaint.provider.name if complaint.provider else complaint.platform,
        message=message, division=complaint.division.name if complaint.division else "",
        officer=(complaint.assigned_to.get_full_name() or complaint.assigned_to.email) if complaint.assigned_to else "",
        tracking_url=tracking_url(complaint, with_token=(event == "info_request")),
    )
    return subject.format_map(values)[:300], body.format_map(values)


# --- Secure link in the "information needed" email -------------------------------------------------
# The link opens the Track page with the complaint shown read-only and a reply box (text + documents), so the
# complainant does not have to retype anything. Only the person who got the email has the token.
REPLY_TOKEN_SALT = "complaints.track-reply"
REPLY_TOKEN_DAYS = 30


ENC_TOKEN_PREFIX = "e1."


def make_reply_token(complaint):
    """An opaque, tamper-proof access token. Its contents (the complaint and the time it was made) are encrypted with AES-SIV
    under the field-encryption key, so nobody can read the complaint's internal ID out of it, and any change makes it invalid."""
    import base64
    import json
    import time
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV
    from core.fields import get_key
    body = json.dumps({"c": str(complaint.pk), "t": int(time.time())}, separators=(",", ":")).encode()
    return ENC_TOKEN_PREFIX + base64.urlsafe_b64encode(AESSIV(get_key()).encrypt(body, [REPLY_TOKEN_SALT.encode()])).decode().rstrip("=")


def check_reply_token(complaint, token):
    import base64
    import json
    import time
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV
    from django.core import signing
    from core.fields import get_key
    if not token:
        return False
    token = str(token)
    if token.startswith(ENC_TOKEN_PREFIX):
        try:
            raw = token[len(ENC_TOKEN_PREFIX):]
            data = json.loads(AESSIV(get_key()).decrypt(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), [REPLY_TOKEN_SALT.encode()]))
            return data.get("c") == str(complaint.pk) and 0 <= time.time() - int(data.get("t", 0)) <= REPLY_TOKEN_DAYS * 86400
        except Exception:  # not valid ciphertext, or altered
            return False
    try:  # links already sent by email before tokens were encrypted keep working until they expire
        data = signing.loads(token, salt=REPLY_TOKEN_SALT, max_age=REPLY_TOKEN_DAYS * 86400)
    except signing.BadSignature:
        return False
    return data.get("c") == str(complaint.pk)


# --- Track session: after the emailed code, the browser keeps a protected cookie instead of handling a token ------------------
# The cookie is HttpOnly (page scripts cannot read it), is not kept in browser storage and never appears in a request body or
# a link. Its contents (which complaints this browser opened, and when) are encrypted and tamper-proof like the token above.
TRACK_COOKIE = "bicma_track"
TRACK_SESSION_HOURS = 12


def _track_seal(ids):
    import base64
    import json
    import time
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV
    from core.fields import get_key
    body = json.dumps({"i": sorted(ids), "t": int(time.time())}, separators=(",", ":")).encode()
    return ENC_TOKEN_PREFIX + base64.urlsafe_b64encode(AESSIV(get_key()).encrypt(body, [TRACK_COOKIE.encode()])).decode().rstrip("=")


def track_session_ids(request):
    """The complaint ids this browser has opened with an emailed code or link (empty if none, expired or altered)."""
    import base64
    import json
    import time
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV
    from core.fields import get_key
    raw = request.COOKIES.get(TRACK_COOKIE, "")
    if not raw.startswith(ENC_TOKEN_PREFIX):
        return set()
    try:
        raw = raw[len(ENC_TOKEN_PREFIX):]
        data = json.loads(AESSIV(get_key()).decrypt(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), [TRACK_COOKIE.encode()]))
        if not 0 <= time.time() - int(data.get("t", 0)) <= TRACK_SESSION_HOURS * 3600:
            return set()
        return {str(i) for i in data.get("i", [])}
    except Exception:
        return set()


def track_access(request, complaint, token=None):
    """Has this person opened this complaint: through the cookie from the emailed code, or the link token from an email."""
    return str(complaint.pk) in track_session_ids(request) or check_reply_token(complaint, token)


def remember_track_access(response, request, complaints):
    """Add these complaints to the browser's track-session cookie."""
    ids = track_session_ids(request) | {str(c.pk) for c in complaints}
    response.set_cookie(TRACK_COOKIE, _track_seal(ids), max_age=TRACK_SESSION_HOURS * 3600, httponly=True,
                        samesite="Lax", secure=not settings.DEBUG, path="/api/public/")
    return response


def tracking_url(complaint, with_token=False):
    from urllib.parse import urlencode
    params = {"ref": complaint.reference}
    if with_token:
        params["t"] = make_reply_token(complaint)
    return f"{settings.FRONTEND_URL.rstrip('/')}/track?{urlencode(params)}"


def email_users(complaint, event, users, message=""):
    """Email internal users (officer / Division Head) about a case event; each email is logged on the case."""
    for email in sorted({u.email for u in users if u and u.email and u.is_active}):
        send_event(complaint, event, email, message=message)


def division_heads(division_id):
    return User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True, division_id=division_id) if division_id else User.objects.none()


def deliver(entry):
    from core import logs
    entry.attempts += 1
    by_sms = "@" not in entry.recipient  # the recipient is a mobile number
    try:
        if by_sms:
            sms.send_sms(entry.recipient, entry.body, kind=entry.event, reference=entry.complaint.reference)
        else:
            send_mail(entry.subject, entry.body, settings.DEFAULT_FROM_EMAIL, [entry.recipient])
        entry.status, entry.sent_at, entry.error = "sent", timezone.now(), ""
    except Exception as exc:  # delivery problems must never break the workflow
        log.exception("Notification delivery failed")
        entry.status, entry.error = "failed", str(exc)[:300]
    entry.save()
    if not by_sms:  # send_sms writes the SMS log itself
        logs.email(entry.event, entry.recipient, entry.subject, entry.status == "sent", entry.error, entry.complaint.reference, notification=entry)
    return entry.status == "sent"


def send_event(complaint, event, recipient, message="", actor=None):
    """Create the NotificationLog row and try to send. Failures are retried by `retry_failed_emails`
    and the assigned officer is alerted in-app."""
    if not recipient:
        return None
    subject, body = render_template(event, complaint, message)
    if subject is None:
        return None
    if "@" not in recipient:  # SMS: a short text, not the email body
        body = f"BICMA: {subject}. {tracking_url(complaint, with_token=(event == 'info_request'))}"
    entry = NotificationLog.objects.create(complaint=complaint, event=event, recipient=recipient, subject=subject, body=body)
    if not deliver(entry) and complaint.assigned_to:
        notify([complaint.assigned_to], f"{'Email' if '@' in recipient else 'SMS'} for {complaint.reference} could not be delivered; follow up with the complainant.", f"/staff/complaints/{complaint.pk}")
    return entry


def complainant_address(complaint):
    """Where the complainant is told about the case: their email, else their mobile number when SMS is switched on."""
    return complaint.email or (complaint.phone if sms.enabled() else "")


# ---------------------------------------------------------------- creation
def route_division(category, area_type):
    """Division suggested for a category; coverage-style categories route by urban / rural."""
    if not category:
        return None
    if area_type == "urban" and category.urban_division_id:
        return category.urban_division
    if area_type == "rural" and category.rural_division_id:
        return category.rural_division
    return category.default_division


@transaction.atomic
def create_complaint(data, *, channel, registered_by=None, request=None, draft=False, attachments=()):
    """Create a complaint with a unique, sequential reference number (drafts get a temporary one)."""
    data = dict(data)
    data.pop("confirm_duplicate", None)
    category = data.get("category")
    suggested = route_division(category, data.get("area_type")) or data.get("division")
    if not data.get("division"):
        data["division"] = suggested
    complaint = Complaint(
        **data, channel=channel, registered_by=registered_by, suggested_division=suggested,
        internal_status=S.DRAFT if draft else S.RECEIVED,
        reference=f"DRAFT-{timezone.now():%y%m%d%H%M%S%f}"[:40] if draft else next_reference(timezone.now(), data.get("division")),
    )
    complaint.save()
    if not draft:
        _on_registered(complaint, registered_by, request)
    else:
        audit.log(request, "complaint.draft_saved", actor=registered_by, entity_type="complaint", entity_id=complaint.pk)
    for att in attachments:
        att.complaint = complaint
        att.uploaded_by = registered_by
        att.visibility = CaseMessage.Visibility.INTERNAL if registered_by else CaseMessage.Visibility.PUBLIC
        att.save()
    return complaint


def _on_registered(complaint, registered_by, request):
    complaint.refresh_from_db()
    if complaint.category and complaint.category.default_priority_id:
        apply_priority(complaint, complaint.category.default_priority)
        complaint.save(update_fields=["priority", "response_due_at", "resolution_due_at"])
    StatusHistory.objects.create(
        complaint=complaint, previous_status="", new_status=S.RECEIVED, actor=registered_by,
        reason=f"Complaint registered via {complaint.channel}",
    )
    audit.log(
        request, "complaint.create", actor=registered_by, entity_type="complaint", entity_id=complaint.pk,
        detail={"reference": complaint.reference, "channel": complaint.channel},
    )
    if (not wf.enabled("triage") or wf.investigation_first()) and _auto_assign(complaint, request):
        if wf.enabled("triage"):  # officer first: the Division Head still confirms triage afterwards
            heads = User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True, division_id=complaint.division_id)
            notify(heads, f"New complaint {complaint.reference} went to {complaint.assigned_to.get_full_name() or complaint.assigned_to.email}; confirm triage", f"/staff/complaints/{complaint.pk}")
        send_event(complaint, "acknowledgement", complainant_address(complaint))
        _notify_admins_new(complaint, registered_by)
        return
    # triage queue alert for the division head(s)
    heads = User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True)
    if complaint.division_id:
        heads = heads.filter(division_id=complaint.division_id)
    if registered_by:
        heads = heads.exclude(pk=registered_by.pk)
    notify(heads, f"New complaint {complaint.reference} awaiting triage", f"/staff/complaints/{complaint.pk}")
    send_event(complaint, "acknowledgement", complainant_address(complaint))
    _notify_admins_new(complaint, registered_by)


def _notify_admins_new(complaint, registered_by=None):
    """Administrators can see every complaint, so each new one shows in their notifications too (no personal data in the text)."""
    admins = User.objects.filter(role__in=roles_with_base(Role.SUPER_ADMIN), is_active=True)
    if registered_by:
        admins = admins.exclude(pk=registered_by.pk)
    where = f" for {complaint.division.name}" if complaint.division_id else ""
    notify(admins, f"New complaint {complaint.reference} received{where}", f"/staff/complaints/{complaint.pk}")


def _auto_assign(complaint, request):
    """Workflow without triage: give the case to the division's Investigating Officer with the fewest open cases."""
    from django.db.models import Count, Q
    if not complaint.division_id:
        return False
    officer = (User.objects.filter(is_active=True, division_id=complaint.division_id, role__in=roles_with_base(Role.INVESTIGATOR))
               .annotate(open_cases=Count("assigned_complaints", filter=Q(assigned_complaints__internal_status__in=OPEN_STATUSES)))
               .order_by("open_cases", "email").first())
    if not officer:
        return False  # nobody to give it to: it waits in Received for the Division Head, as before
    if not complaint.priority_id:
        prio = Priority.objects.filter(is_active=True, name__iexact="Normal").first() or Priority.objects.filter(is_active=True).order_by("rank").first()
        if prio:
            apply_priority(complaint, prio)
    complaint.assigned_to = officer
    move(complaint, S.ASSIGNED, actor=None, reason="Sent directly to the Investigating Officer (workflow: officer first)", request=request, notify_complainant=False)
    notify([officer], f"Complaint {complaint.reference} assigned to you.", f"/staff/complaints/{complaint.pk}")
    email_users(complaint, "assignment", [officer])
    return True


@transaction.atomic
def register_draft(complaint, *, actor, request=None):
    """Turn a draft into a formally registered complaint."""
    complaint = Complaint.objects.select_for_update().get(pk=complaint.pk)
    if complaint.internal_status != S.DRAFT:
        raise WorkflowError("Only a draft can be registered.")
    complaint.internal_status = S.RECEIVED
    complaint.reference = next_reference(timezone.now(), complaint.division)
    complaint.created_at = timezone.now()
    complaint.save(update_fields=["internal_status", "reference", "created_at"])
    _on_registered(complaint, actor, request)
    return complaint


# ---------------------------------------------------------------- workflow
ALLOWED = {
    S.RECEIVED: {S.TRIAGE, S.ASSIGNED, S.REFERRED, S.NOT_WITHIN_MANDATE},
    S.TRIAGE: {S.ASSIGNED, S.REFERRED, S.NOT_WITHIN_MANDATE},
    S.REFERRED: {S.ASSIGNED, S.REFERRED, S.NOT_WITHIN_MANDATE},
    S.ASSIGNED: {S.INVESTIGATING, S.ASSIGNED, S.REFERRED, S.NOT_WITHIN_MANDATE, S.TRIAGE},
    S.INVESTIGATING: {S.AWAITING_INFORMATION, S.SUBMITTED, S.ASSIGNED, S.REFERRED, S.TRIAGE},
    S.SUBMITTED: {S.RESOLVED, S.INVESTIGATING, S.PENDING_APPROVAL},
    S.PENDING_APPROVAL: {S.RESOLVED, S.MANAGEMENT_REJECTED},
    S.MANAGEMENT_REJECTED: {S.INVESTIGATING, S.ASSIGNED},
    S.AWAITING_INFORMATION: {S.INVESTIGATING, S.TRIAGE},
    S.RESOLVED: {S.CLOSED, S.INVESTIGATING},
    S.CLOSED: {S.INVESTIGATING, S.TRIAGE},  # reopen only
    S.NOT_WITHIN_MANDATE: set(),
    S.DRAFT: set(),
}

# What the complainant is emailed about, per new status.
_STATUS_EMAIL = {S.AWAITING_INFORMATION: "info_request", S.CLOSED: "closure", S.NOT_WITHIN_MANDATE: "not_within_mandate"}


def move(complaint, new_status, *, actor, reason="", request=None, public_message="", notify_complainant=True):
    """The single place status changes happen. Caller holds a row lock inside a transaction."""
    old = complaint.internal_status
    if new_status not in ALLOWED.get(old, set()):
        raise WorkflowError(f"A complaint that is {complaint.get_internal_status_display()} cannot move to {S(new_status).label}.")
    now = timezone.now()
    complaint.internal_status = new_status
    complaint.version += 1
    if new_status == S.AWAITING_INFORMATION:
        _pause(complaint, now)
    elif old == S.AWAITING_INFORMATION:
        _resume(complaint, now)
    if actor and complaint.first_response_at is None and new_status not in (S.RECEIVED,):
        complaint.first_response_at = now
    if new_status == S.RESOLVED:
        complaint.resolved_at = now
    if new_status == S.CLOSED:
        complaint.closed_at = now
    if old == S.CLOSED:
        complaint.closed_at = None
    complaint.save()
    StatusHistory.objects.create(complaint=complaint, previous_status=old, new_status=new_status, actor=actor, reason=reason[:500])
    audit.log(request, "complaint.status", actor=actor, entity_type="complaint", entity_id=complaint.pk,
              detail={"from": old, "to": new_status})
    if notify_complainant:
        event = _STATUS_EMAIL.get(new_status)
        if event is None and new_status not in (S.RECEIVED, S.TRIAGE, S.REFERRED):
            event = "status_change"
        if new_status in (S.SUBMITTED, S.RESOLVED, S.PENDING_APPROVAL, S.MANAGEMENT_REJECTED):
            event = None  # internal steps: the complainant hears nothing until the Division Head closes the case
        if event:
            send_event(complaint, event, complainant_address(complaint), message=public_message or reason, actor=actor)
    return complaint


def add_message(complaint, *, author, body, visibility, kind=CaseMessage.Kind.NOTE):
    return CaseMessage.objects.create(complaint=complaint, author=author, body=body, visibility=visibility, kind=kind)


def alert_officers(complaint, message, *, include_head=True):
    users = []
    if complaint.assigned_to and complaint.assigned_to.is_active:
        users.append(complaint.assigned_to)
    if include_head and complaint.division_id:
        users += list(User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True, division_id=complaint.division_id))
    notify({u.pk: u for u in users}.values(), message, f"/staff/complaints/{complaint.pk}")


def find_duplicates(data, exclude=None):
    """Open complaints with the same complainant (CID / phone / email) and provider, and a similar subject."""
    from django.db.models import Q
    who = Q()
    for f in ("cid", "phone", "email"):
        if data.get(f):
            who |= Q(**{f: data[f]})
    if not who:
        return Complaint.objects.none()
    qs = Complaint.objects.filter(who, internal_status__in=[s for s in S.values if s not in ("closed", "not_within_mandate", "draft")])
    provider = data.get("provider")
    if provider:
        qs = qs.filter(provider=provider)
    elif data.get("platform"):
        qs = qs.filter(platform__iexact=data["platform"])
    words = {w.lower() for w in (data.get("subject") or "").split() if len(w) > 3}
    out = [c for c in qs[:50] if words & {w.lower() for w in c.subject.split() if len(w) > 3}] if words else list(qs[:5])
    return out[:5]


SIMILAR_DAYS = 90


def _similar_qs(category_id, provider_id=None, platform="", subcategory_id=None, exclude=None, days=SIMILAR_DAYS, dzongkhag_id=None):
    from datetime import timedelta
    from django.utils import timezone
    if not category_id:
        return Complaint.objects.none()
    qs = (Complaint.objects.filter(category_id=category_id, created_at__gte=timezone.now() - timedelta(days=days))
          .exclude(internal_status__in=[S.DRAFT, S.NOT_WITHIN_MANDATE]))
    if exclude is not None:
        qs = qs.exclude(pk=exclude)
    if dzongkhag_id:
        qs = qs.filter(dzongkhag_id=dzongkhag_id)  # only people in the same Dzongkhag
    if provider_id:
        return qs.filter(provider_id=provider_id)
    if platform:
        return qs.filter(platform__iexact=platform)
    if subcategory_id:
        return qs.filter(subcategory_id=subcategory_id)
    return Complaint.objects.none()


def similar_count(category_id, provider_id=None, platform="", subcategory_id=None, exclude=None, days=SIMILAR_DAYS):
    """How many people recently complained about the same issue: same category and the same provider (or platform;
    without either, the same sub-category), in the last `days` days, anywhere in BICMA."""
    return _similar_qs(category_id, provider_id, platform, subcategory_id, exclude, days).count()


NOT_A_TOPIC = {"remedy", "language", "voting_method", "show"}


def _topics(category_id, qs, limit=3):
    """What the others complained about, from the ticked options and chosen answers of the category's questions (fixed lists,
    never the text people typed, which could identify them)."""
    from collections import Counter
    from core.formspecs import spec_for
    from core.models import Category
    cat = Category.objects.filter(pk=category_id).select_related("default_division").first()
    from core.formspecs import custom_fields_for
    spec = spec_for(cat) if cat else None
    fields = (spec["fields"] if spec else []) + (custom_fields_for(cat) if cat else [])
    keys = {f["key"]: set(f.get("options") or []) for f in fields if f.get("type") in ("select", "checks") and f["key"] not in NOT_A_TOPIC}
    if not keys:
        return []
    seen = Counter()
    for details in qs.values_list("details", flat=True)[:300]:
        for key, options in keys.items():
            val = (details or {}).get(key)
            for item in (val if isinstance(val, list) else [val]):
                if isinstance(item, str) and item in options and not item.lower().startswith("other"):
                    seen[item] += 1
    return [{"label": k, "count": n} for k, n in seen.most_common(limit)]


def similar_summary(category_id, provider_id=None, platform="", subcategory_id=None, exclude=None, days=SIMILAR_DAYS, dzongkhag_id=None):
    """A short, non-identifying summary shown to the public about people in the SAME Dzongkhag with the same issue: how many, what
    they complained about (from fixed answer lists), how long ago the latest was and how many are resolved. Never subjects, names
    or contact details, because those are free text written by people."""
    from django.utils import timezone
    qs = _similar_qs(category_id, provider_id, platform, subcategory_id, exclude, days, dzongkhag_id)
    n = qs.count()
    if not n:
        return {"similar": 0, "days": days}
    latest = qs.order_by("-created_at").values_list("created_at", flat=True).first()
    resolved = qs.filter(internal_status__in=[S.RESOLVED, S.CLOSED]).count()
    first = qs.select_related("category", "provider", "dzongkhag").first()
    return {"similar": n, "days": days, "latest_days_ago": max(0, (timezone.now() - latest).days), "resolved": resolved, "in_progress": n - resolved,
            "about": first.category.name if first and first.category else "", "provider": (first.provider.name if first and first.provider_id else (platform or "")),
            "dzongkhag": first.dzongkhag.name if dzongkhag_id and first and first.dzongkhag else "", "topics": _topics(category_id, qs)}


def similar_total(complaint, days=SIMILAR_DAYS):
    """The same count for a complaint that already exists (it is not counted against itself)."""
    return similar_count(complaint.category_id, complaint.provider_id, complaint.platform, complaint.subcategory_id, exclude=complaint.pk, days=days)


def similar_summary_for(complaint, days=SIMILAR_DAYS):
    return similar_summary(complaint.category_id, complaint.provider_id, complaint.platform, complaint.subcategory_id, exclude=complaint.pk, days=days,
                           dzongkhag_id=complaint.dzongkhag_id)


def similar_in_division(complaint, user):
    """Other open cases in the same division that look like this one: same category, then the same
    provider (or platform) and sub-category rank higher. Anyone in the division is told a similar case exists
    (so officers do not duplicate work); confidential cases are never shown."""
    if not complaint.category_id or not complaint.division_id:
        return []
    qs = (Complaint.objects.exclude(pk=complaint.pk).filter(confidential_case=False)
          .filter(division_id=complaint.division_id, category_id=complaint.category_id)
          .exclude(internal_status__in=[S.DRAFT, S.NOT_WITHIN_MANDATE]).select_related("assigned_to", "outcome"))
    ranked = []
    for o in qs.order_by("-created_at")[:100]:
        score, why = 0, ["same category"]
        if complaint.subcategory_id and o.subcategory_id == complaint.subcategory_id:
            score += 1; why.append("same sub-category")
        if (complaint.provider_id and o.provider_id == complaint.provider_id) or (
                complaint.platform and o.platform and o.platform.lower() == complaint.platform.lower()):
            score += 2; why.append("same provider")
        if complaint.dzongkhag_id and o.dzongkhag_id == complaint.dzongkhag_id:
            score += 1; why.append("same dzongkhag")
        if score >= 2:  # category alone is too loose
            ranked.append((score, o, why))
    ranked.sort(key=lambda t: -t[0])
    return ranked[:5]


def recurring_for(complaint):
    """Same category + provider + location, excluding the complaint itself."""
    qs = Complaint.objects.exclude(pk=complaint.pk).exclude(internal_status=S.DRAFT)
    if complaint.category_id:
        qs = qs.filter(category_id=complaint.category_id)
    else:
        return Complaint.objects.none()
    if complaint.provider_id:
        qs = qs.filter(provider_id=complaint.provider_id)
    elif complaint.platform:
        qs = qs.filter(platform__iexact=complaint.platform)
    else:
        return Complaint.objects.none()
    if complaint.dzongkhag_id:
        qs = qs.filter(dzongkhag_id=complaint.dzongkhag_id)
    return qs
