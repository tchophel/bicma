import re
import secrets

from django.conf import settings
from django.utils.crypto import salted_hmac
from django.db import transaction
from django.db.models import Count, Exists, OuterRef
from django.http import FileResponse, Http404
import datetime as dt
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Division, Role, User, roles_with_base
from accounts.perms import has_perm
from core import sms
from core import audit, captcha, quota
from core.models import Category, Outcome, Priority
from core import formspecs
from core.pagination import ComplaintPagination
from core.utils import parse_uuid
from core.notifications import notify

from . import services
from .filters import apply_filters
from .models import Attachment, CaseMessage, Channel, Complaint, ComplaintViewed, FollowUp, FollowUpFile, InternalStatus as S
from .serializers import (
    ComplaintCreateSerializer, ComplaintDetailSerializer, ComplaintListSerializer, MessageSerializer,
    PublicTrackSerializer, validate_uploads,
)
from .services import WorkflowError
from .workflow import allowed_actions

GENERIC_TRACK_ERROR = "No complaint matches that reference number."


def _files(request):
    """Uploaded files: the general `files` plus one list per requested document (`doc__<slot>`)."""
    out = validate_uploads(request.FILES.getlist("files"))
    for key in request.FILES:
        if key.startswith("doc__"):
            for att in validate_uploads(request.FILES.getlist(key)):
                att.slot = key[5:][:60]
                out.append(att)
    return out


def _slots(request):
    return {k[5:] for k in request.FILES if k.startswith("doc__") and request.FILES.getlist(k)}


def _check_photos(spec, files):
    """Documents the form marks as photos must be images."""
    from rest_framework.exceptions import ValidationError
    for dct in (spec or {}).get("docs", []):
        if dct.get("image"):
            for a in files:
                if a.slot == dct["key"] and a.original_name.rsplit(".", 1)[-1].lower() not in ("jpg", "jpeg", "png"):
                    raise ValidationError({f"doc__{dct['key']}": ["Attach a photo (JPG or PNG)."]})


def _flat(data):
    """QueryDict -> plain dict (multipart forms send lists of one)."""
    flat = {k: (v[-1] if isinstance(v, list) else v) for k, v in (data.lists() if hasattr(data, "lists") else data.items())}
    if isinstance(flat.get("details"), str):  # multipart forms send the category answers as one JSON string
        import json
        try:
            flat["details"] = json.loads(flat["details"] or "{}")
        except ValueError:
            flat["details"] = {}
    return flat


def _identity_wait(data):
    """Limit complaints per CID, email and phone, whatever address they come from. Returns seconds to wait, 0 if allowed."""
    identities = {"cid": str(data.get("cid") or "").strip(), "email": str(data.get("email") or "").strip().lower(),
                  "phone": _digits(data.get("phone"))}
    for kind, value in identities.items():
        if not value:
            continue
        who = salted_hmac("bicma.identity", f"{kind}:{value}", algorithm="sha256").hexdigest()  # no personal data stored
        for limit, seconds in settings.PUBLIC_IDENTITY_QUOTAS:
            wait = quota.take(f"id:{seconds}:{who}", limit, seconds)
            if wait:
                return wait
    return 0


CAPTCHA_COOKIE = "captcha_bind"


def _duplicate_wait(data):
    """Refuse the same text over and over, whoever sends it. Very short texts are left alone."""
    text = " ".join(f"{data.get('subject') or ''} {data.get('description') or ''} {data.get('details') or ''}".lower().split())
    if len(text) < 30:
        return 0
    return quota.take("dup:" + salted_hmac("bicma.duplicate", text, algorithm="sha256").hexdigest(), *settings.PUBLIC_DUPLICATE_QUOTA)


def _watch_velocity():
    limit, seconds = settings.PUBLIC_VELOCITY_ALERT
    if quota.take("velocity", limit, seconds) and not quota.take("velocity:alerted", 1, seconds):
        admins = User.objects.filter(role__in=roles_with_base(Role.SUPER_ADMIN), is_active=True)
        notify(admins, f"Unusual volume: more than {limit} complaints from the public form within an hour. Check for spam.", "/staff/complaints")


class PublicSubmitView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_scope = "public_submit"

    def post(self, request):
        data = _flat(request.data)
        if data.get("fax_number"):  # honeypot
            return Response({"detail": "Rejected."}, status=status.HTTP_400_BAD_REQUEST)
        ser = ComplaintCreateSerializer(data=data, context={"offline": False, "present_slots": _slots(request)})
        ser.is_valid(raise_exception=True)
        files = _files(request)
        _check_photos(formspecs.spec_for(ser.validated_data.get("category")), files)
        # Checked after field validation so a typo elsewhere does not burn the user's CAPTCHA.
        if not captcha.verify(data.get("captcha_token"), data.get("captcha_answer"), request.COOKIES.get(CAPTCHA_COOKIE, "")):
            return Response({"captcha_answer": ["The characters do not match. Please try again."]}, status=status.HTTP_400_BAD_REQUEST)
        if _duplicate_wait(ser.validated_data):
            return Response({"detail": "This complaint has already been received. Track it with the reference number you were given."},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        wait = _identity_wait(ser.validated_data)
        if wait:
            return Response({"detail": "Too many complaints have been sent with these contact details. Please try again later."},
                            status=status.HTTP_429_TOO_MANY_REQUESTS, headers={"Retry-After": str(wait)})
        complaint = services.create_complaint(ser.validated_data, channel=Channel.PORTAL, request=request, attachments=files)
        _watch_velocity()
        return Response({"reference": complaint.reference, **services.similar_summary_for(complaint)}, status=status.HTTP_201_CREATED)


class PublicCidLookupView(APIView):
    """Fills the complainant's name from BCRS. Returns the name only, and is tightly rate limited because it
    reveals who a CID belongs to."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "cid_lookup"

    def post(self, request):
        from core import bcrs
        cid = str(request.data.get("cid", "")).strip()
        if not re.fullmatch(r"\d{11}", cid):
            return Response({"cid": ["The CID must be 11 digits."]}, status=400)
        try:
            found = bcrs.lookup(cid)
        except bcrs.NotConfigured:
            return Response({"detail": "CID lookup is not available."}, status=503)
        except Exception:
            return Response({"detail": "The citizen registry could not be reached. Enter the name by hand."}, status=502)
        if found is None:
            return Response({"detail": "No record found for this CID."}, status=404)
        return Response({k: found[k] for k in ("first_name", "middle_name", "last_name", "full_name")})


class PublicScanView(APIView):
    """Checks chosen files right away (type, size and the safety scan) so the form can show each file's result before the
    complaint is submitted. Nothing is stored. The same checks run again on submit."""

    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser]
    throttle_scope = "upload_scan"

    def post(self, request):
        out = []
        for f in request.FILES.getlist("files")[:10]:
            try:
                validate_uploads([f])
                out.append({"name": f.name, "ok": True, "reason": ""})
            except serializers.ValidationError as exc:
                msg = str((exc.detail.get("files") or ["It cannot be uploaded."])[0])
                msg = msg.split(": ", 1)[1] if ": " in msg else msg
                msg = msg.replace(" Please upload a clean copy.", "")
                msg = msg.split("blocked because ", 1)[1] if "blocked because " in msg else msg
                msg = msg.strip().rstrip(".")
                out.append({"name": f.name, "ok": False, "reason": msg[:1].upper() + msg[1:]})
        return Response({"results": out})


class PublicSimilarView(APIView):
    """Shown while the form is being filled in: how many people recently reported the same issue. A number only."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "similar"

    def get(self, request):
        q = request.query_params
        category, provider, sub = parse_uuid(q.get("category")), parse_uuid(q.get("provider")), parse_uuid(q.get("subcategory"))
        response = Response(services.similar_summary(category, provider, (q.get("platform") or "").strip()[:150], sub, dzongkhag_id=parse_uuid(q.get("dzongkhag"))))
        response["Cache-Control"] = "no-store"
        return response


class PublicStatsView(APIView):
    """Home page numbers: how many complaints BICMA has received, resolved and still has pending. Counts only, no personal data."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        from django.core.cache import cache
        data = cache.get("public_stats")
        if data is None:
            counts = {r["internal_status"]: r["n"] for r in Complaint.objects.exclude(internal_status=S.DRAFT).values("internal_status").annotate(n=Count("id"))}
            total = sum(counts.values())
            resolved = counts.get(S.RESOLVED, 0) + counts.get(S.CLOSED, 0)
            outside = counts.get(S.NOT_WITHIN_MANDATE, 0)
            now = timezone.now()
            received = Complaint.objects.exclude(internal_status=S.DRAFT)
            done = list(Complaint.objects.filter(resolved_at__isnull=False).values_list("created_at", "resolved_at"))
            avg_days = round(sum((r - c).total_seconds() for c, r in done) / len(done) / 86400, 1) if done else None
            data = {"total": total, "resolved": resolved, "pending": total - resolved - outside, "not_within_mandate": outside,
                    "this_month": received.filter(created_at__year=now.year, created_at__month=now.month).count(),
                    "last_7_days": received.filter(created_at__gte=now - dt.timedelta(days=7)).count(),
                    "avg_days_to_resolve": avg_days}
            cache.set("public_stats", data, 300)
        response = Response(data)
        response["Cache-Control"] = "public, max-age=300"
        return response


class PublicCaptchaView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "captcha"

    def get(self, request):
        binder = request.COOKIES.get(CAPTCHA_COOKIE) or secrets.token_urlsafe(18)  # kept, so two open tabs both work
        c = captcha.new_challenge(binder)
        response = Response({"token": c.token, "image": c.image})
        response.set_cookie(CAPTCHA_COOKIE, binder, max_age=captcha.MAX_AGE, httponly=True, samesite="Strict", secure=not settings.DEBUG)
        response["Cache-Control"] = "no-store"
        return response


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))[-8:]


def _verified(complaint, contact):
    contact = str(contact or "").strip()
    if not contact:
        return False
    if "@" in contact:
        return bool(complaint.email) and complaint.email.lower() == contact.lower()
    return bool(complaint.phone) and len(_digits(contact)) == 8 and _digits(contact) == _digits(complaint.phone)


def _public_file(f):
    return {"id": str(f.pk), "name": f.original_name, "size": f.size, "kind": "followup" if isinstance(f, FollowUpFile) else "attachment"}


def _submitted_details(c):
    """What the complainant submitted, shown read-only on the Track page once they are verified."""
    pairs = [
        ("Category", c.category.name if c.category_id else ""),
        ("Name", c.complainant_name),
        ("Title", c.subject),
        ("Service provider / media house", c.provider.name if c.provider_id else c.platform),
        ("Medium of publication", c.medium_of_publication),
        ("Nature of complaint", c.nature_of_complaint),
        ("Location", ", ".join(x for x in (c.location_detail or c.locality, c.gewog.name if c.gewog_id else "", c.dzongkhag.name if c.dzongkhag_id else "") if x)),
        ("Location of the issue", ", ".join(x for x in (c.issue_location_detail, c.issue_gewog.name if c.issue_gewog_id else "", c.issue_dzongkhag.name if c.issue_dzongkhag_id else "") if x)),
        ("Description", c.description),
        ("Remedy sought", c.remedy_sought),
    ]
    attachments = list(c.attachments.filter(visibility=CaseMessage.Visibility.PUBLIC, message__isnull=True))
    docs = [a.original_name for a in attachments]
    return {"fields": [{"label": k, "value": v} for k, v in pairs if v], "documents": docs, "document_files": [_public_file(a) for a in attachments]}


class PublicTrackView(APIView):
    """Reference alone returns the public status. Adding the contact email/phone used on the complaint also
    returns public messages and lets the complainant reply."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "track"

    def post(self, request):
        ref = str(request.data.get("reference", "")).strip().upper()
        complaint = Complaint.objects.exclude(internal_status=S.DRAFT).filter(reference=ref).first()
        if complaint is None:
            return Response({"detail": GENERIC_TRACK_ERROR}, status=status.HTTP_404_NOT_FOUND)
        data = dict(PublicTrackSerializer(complaint).data)
        contact = request.data.get("contact")
        token = request.data.get("token")
        by_link = bool(token) and services.check_reply_token(complaint, token)
        data["verified"] = _verified(complaint, contact) or by_link or services.track_access(request, complaint)
        if contact and not data["verified"]:
            return Response({"detail": "These contact details do not match the complaint."}, status=status.HTTP_400_BAD_REQUEST)
        if token and not by_link:  # a link token that is wrong or expired is refused, even if this browser has opened the complaint before
            return Response({"detail": "This link has expired or is not valid. Enter your reference number to see the status."},
                            status=status.HTTP_400_BAD_REQUEST)
        if data["verified"]:
            data["details"] = _submitted_details(complaint)
            msgs = complaint.messages.filter(visibility=CaseMessage.Visibility.PUBLIC).select_related("author").prefetch_related("attachments")
            data["messages"] = [
                {"kind": m.kind, "body": m.body, "from": "Complainant" if m.author_id is None else "BICMA", "created_at": m.created_at}
                for m in msgs
            ]
            data["can_reply"] = complaint.internal_status == S.AWAITING_INFORMATION
        response = Response(data)
        if by_link:  # the emailed link counts as the code: from here the browser holds a protected cookie, not the token
            services.remember_track_access(response, request, [complaint])
        return response


TRACK_OTP_MINUTES = 10
TRACK_OTP_MAX_TRIES = 5
TRACK_OTP_RESEND_SECONDS = 60
TRACK_OTP_SENT = ("If we found a complaint for that reference number or CID, a 6-digit code has been sent to the email address "
                  "on it, or by SMS if it has no email address. The code is valid for 10 minutes.")


def _find_for_otp(identifier):
    """The complaint a Track code is for: by reference, or (for an 11-digit CID) the latest one we can send it to."""
    ident = str(identifier or "").strip()
    qs = Complaint.objects.exclude(internal_status=S.DRAFT)
    if re.fullmatch(r"\d{11}", ident):
        with_address = qs.filter(cid=ident).order_by("-created_at")
        if sms.enabled():
            return with_address.exclude(email="", phone="").first()
        return with_address.exclude(email="").first()
    return qs.filter(reference=ident.upper()).first()


class PublicTrackOtpView(APIView):
    """Step 1 of tracking: email a 6-digit code to the address on the complaint. The answer is the same whether or not
    a complaint exists, so this cannot be used to discover which references or CIDs are in the system."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "track_otp"

    def post(self, request):
        from datetime import timedelta
        import secrets
        from django.contrib.auth.hashers import make_password
        from core.email import send_mail
        from django.conf import settings
        from core import logs
        from .models import TrackCode
        complaint = _find_for_otp(request.data.get("identifier"))
        if complaint is not None and services.complainant_address(complaint):
            prior = TrackCode.objects.filter(complaint=complaint).first()
            if prior and (timezone.now() - prior.created_at).total_seconds() < TRACK_OTP_RESEND_SECONDS:
                return Response({"detail": TRACK_OTP_SENT})  # resend cooldown: keep the code already sent
            code = f"{secrets.randbelow(10 ** 6):06d}"
            TrackCode.objects.update_or_create(complaint=complaint, defaults={
                "code_hash": make_password(code), "expires_at": timezone.now() + timedelta(minutes=TRACK_OTP_MINUTES), "attempts": 0})
            subject = "Your BICMA complaint tracking code"
            if not complaint.email:
                try:
                    sms.send_sms(complaint.phone, f"BICMA code for complaint {complaint.reference}: {code}. Valid {TRACK_OTP_MINUTES} minutes. Never share it.",
                                 kind="track_otp", reference=complaint.reference, secret=True)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("Track code SMS delivery failed")
                return Response({"detail": TRACK_OTP_SENT})
            try:
                send_mail(subject,
                          f"Your code to track complaint {complaint.reference} is:\n\n    {code}\n\nIt expires in {TRACK_OTP_MINUTES} minutes "
                          "and can be used once. Never share it with anyone. If you did not ask for it, you can ignore this email.\n\nBICMA",
                          settings.DEFAULT_FROM_EMAIL, [complaint.email], verification_code=code)
                logs.email("track_otp", complaint.email, subject, True, "", complaint.reference)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).exception("Track code email delivery failed")
                logs.email("track_otp", complaint.email, subject, False, str(exc)[:300], complaint.reference)
        return Response({"detail": TRACK_OTP_SENT})


class PublicTrackOtpVerifyView(APIView):
    """Step 2: the emailed code. Returns the complaints it opens and sets a protected (HttpOnly) cookie that lets this browser
    see them in full: the page never handles a token."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "track_otp_verify"

    def post(self, request):
        from django.contrib.auth.hashers import check_password
        from .models import TrackCode
        code = str(request.data.get("code", "")).strip()
        bad = Response({"detail": "That code is incorrect or has expired. Request a new code."}, status=status.HTTP_400_BAD_REQUEST)
        if not re.fullmatch(r"\d{6}", code):
            return Response({"code": ["Enter the 6-digit code."]}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            complaint = _find_for_otp(request.data.get("identifier"))
            row = TrackCode.objects.select_for_update().filter(complaint=complaint).first() if complaint else None
            if row is None or row.expires_at < timezone.now():
                if row is not None:
                    row.delete()
                return bad
            if not check_password(code, row.code_hash):
                row.attempts += 1
                if row.attempts >= TRACK_OTP_MAX_TRIES:
                    row.delete()  # too many wrong guesses: this code is dead
                else:
                    row.save(update_fields=["attempts"])
                return bad
            row.delete()  # one use only
        # Everything filed with the same email and CID is opened too, so one code covers all of the person's complaints.
        mine = [complaint]
        if complaint.cid:
            mine += list(Complaint.objects.exclude(internal_status=S.DRAFT).exclude(pk=complaint.pk)
                         .filter(cid=complaint.cid, email__iexact=complaint.email,
                                 # a code sent by SMS only proves the phone number, so match on that too
                                 **({} if complaint.email else {"phone": complaint.phone}))
                         .order_by("-created_at")[:20])
        response = Response({"complaints": [{"reference": c.reference} for c in mine]})
        return services.remember_track_access(response, request, mine)  # a protected cookie, not a token the page has to carry


FOLLOWUP_PAGE = 10
FOLLOWUP_CLOSED = (S.DRAFT, S.CLOSED, S.NOT_WITHIN_MANDATE)


def _followup_complaint(request, data):
    """The complaint a follow-up call is about, only for someone who opened it with the emailed code or link."""
    ref = str(data.get("reference", "")).strip().upper()
    complaint = Complaint.objects.exclude(internal_status=S.DRAFT).filter(reference=ref).first()
    if complaint is None or not services.track_access(request, complaint, data.get("token")):
        return None
    return complaint


def _followup_json(f):
    return {"id": str(f.pk), "body": f.body, "created_at": f.created_at, "files": [x.original_name for x in f.files.all()], "document_files": [_public_file(x) for x in f.files.all()]}


class PublicTrackDocumentView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "track"

    def get(self, request, kind, file_id):
        complaint = _followup_complaint(request, request.query_params)
        if complaint is None:
            raise Http404
        if kind == "attachment":
            document = complaint.attachments.filter(pk=file_id, visibility=CaseMessage.Visibility.PUBLIC).first()
        elif kind == "followup":
            document = FollowUpFile.objects.filter(pk=file_id, followup__complaint=complaint).first()
        else:
            raise Http404
        if document is None:
            raise Http404
        # Only passive formats may render inline; other formats download.
        safe_types = {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp"}
        content_type = document.content_type if document.content_type in safe_types else "application/octet-stream"
        try:
            response = FileResponse(document.file.open("rb"), as_attachment=content_type not in safe_types,
                                    filename=document.original_name, content_type=content_type)
        except FileNotFoundError:
            raise Http404
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        response["Referrer-Policy"] = "no-referrer"
        response["Content-Security-Policy"] = "sandbox"
        return response


class PublicFollowUpView(APIView):
    """Additional information from the complainant: a list (newest first, ten at a time) and a way to add one."""

    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_scope = "track"

    def post(self, request):
        data = _flat(request.data)
        complaint = _followup_complaint(request, data)
        if complaint is None:
            return Response({"detail": "This link has expired or is not valid. Enter your reference number again."}, status=status.HTTP_400_BAD_REQUEST)
        if data.get("action") == "list":
            try:
                offset = max(0, int(data.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            qs = complaint.follow_ups.prefetch_related("files")
            return Response({"total": qs.count(), "open": complaint.internal_status not in FOLLOWUP_CLOSED,
                             "items": [_followup_json(f) for f in qs[offset:offset + FOLLOWUP_PAGE]]})
        body = str(data.get("message", "")).strip()
        files = _files(request)
        if not body and not files:
            return Response({"message": ["Write something or attach a document."]}, status=status.HTTP_400_BAD_REQUEST)
        if len(body) > 5000:
            return Response({"message": ["Use at most 5,000 characters."]}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            complaint = Complaint.objects.select_for_update().get(pk=complaint.pk)
            if complaint.internal_status in FOLLOWUP_CLOSED:
                return Response({"detail": "This complaint is closed, so no more information can be added."}, status=status.HTTP_400_BAD_REQUEST)
            if complaint.follow_ups.count() >= FollowUp.MAX_PER_COMPLAINT:
                return Response({"detail": f"You have reached the limit of {FollowUp.MAX_PER_COMPLAINT} additions. Contact BICMA for anything further."},
                                status=status.HTTP_400_BAD_REQUEST)
            fu = FollowUp.objects.create(complaint=complaint, body=body)
            for att in files:
                FollowUpFile.objects.create(followup=fu, file=att.file.file, original_name=att.original_name, size=att.size, content_type=att.content_type)
            services.alert_officers(complaint, f"Complainant added information on {complaint.reference}.")
            if complaint.assigned_to_id:
                services.email_users(complaint, "followup_added", [complaint.assigned_to])
        return Response({"detail": "Your information has been added."}, status=status.HTTP_201_CREATED)


class PublicReplyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_scope = "track"

    def post(self, request):
        data = _flat(request.data)
        ref = str(data.get("reference", "")).strip().upper()
        body = str(data.get("message", "")).strip()
        complaint = Complaint.objects.exclude(internal_status=S.DRAFT).filter(reference=ref).first()
        if complaint is None or not (_verified(complaint, data.get("contact")) or services.track_access(request, complaint, data.get("token"))):
            return Response({"detail": "These contact details do not match the complaint."}, status=status.HTTP_400_BAD_REQUEST)
        if not body or len(body) > 10000:
            return Response({"message": ["Enter your reply (up to 10,000 characters)."]}, status=status.HTTP_400_BAD_REQUEST)
        files = _files(request)
        with transaction.atomic():
            complaint = Complaint.objects.select_for_update().get(pk=complaint.pk)
            if complaint.internal_status != S.AWAITING_INFORMATION:
                return Response({"detail": "BICMA has not asked for more information on this complaint."}, status=status.HTTP_400_BAD_REQUEST)
            msg = services.add_message(complaint, author=None, body=body, visibility="public", kind=CaseMessage.Kind.REPLY)
            for att in files:
                att.complaint, att.message, att.visibility = complaint, msg, "public"
                att.save()
            services.move(complaint, S.INVESTIGATING, actor=None, reason="Complainant replied to the information request",
                          request=request, notify_complainant=False)
            services.alert_officers(complaint, f"Complainant replied on {complaint.reference}.")
            if complaint.assigned_to_id:
                services.email_users(complaint, "info_reply", [complaint.assigned_to])
        return Response({"detail": "Your reply has been sent to BICMA."}, status=status.HTTP_201_CREATED)


def _date_or_none(value, field):
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat(str(value))
    except ValueError:
        raise WorkflowError("Enter a valid date (YYYY-MM-DD).", field)
    if d > timezone.localdate():
        raise WorkflowError("The date cannot be in the future.", field)
    return d


def _pk(value):
    return parse_uuid(value)


def _bad(detail, field=None, code=400):
    return Response({field: [detail]} if field else {"detail": detail}, status=code)


# Types the case page may show in place (`?view=1`). Everything else is only ever downloaded. The type is taken from the
# file extension, never from what the uploader claimed, and images are served sandboxed.
INLINE_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "pdf": "application/pdf",
                "txt": "text/plain; charset=utf-8", "csv": "text/plain; charset=utf-8"}


def _file_response(request, fieldfile, name):
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    viewing = request.query_params.get("view") == "1"
    if viewing and ext == "docx":
        from django.http import HttpResponse
        from core import docview
        try:
            page = docview.docx_to_html(fieldfile)
        except docview.Unreadable:
            page = '<!doctype html><meta charset="utf-8"><body style="font:15px system-ui;padding:24px;color:#555"><p>This document cannot be previewed. It may be damaged.</p></body>'
        resp = HttpResponse(page, content_type="text/html; charset=utf-8")
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"  # nothing in it can run
        resp["X-Frame-Options"] = "SAMEORIGIN"
        return resp
    inline = viewing and ext in INLINE_TYPES
    resp = FileResponse(fieldfile.open("rb"), as_attachment=not inline, filename=name, content_type=INLINE_TYPES[ext] if inline else None)
    resp["X-Content-Type-Options"] = "nosniff"
    if inline:
        if ext != "pdf":
            resp["Content-Security-Policy"] = "sandbox"  # (Chrome's PDF viewer does not run inside a sandbox)
        resp["X-Frame-Options"] = "SAMEORIGIN"  # so the preview dialog can show a PDF
    return resp


class ComplaintViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    pagination_class = ComplaintPagination

    def get_queryset(self):
        qs = Complaint.objects.visible_to(self.request.user).select_related(
            "category", "subcategory", "division", "assigned_to", "registered_by", "dzongkhag", "provider",
            "provider_type", "priority", "outcome", "suggested_division",
        )
        qs = apply_filters(qs, self.request.query_params, self.request.user)
        if self.action == "list":  # lets the register highlight complaints this person has not opened yet
            qs = qs.annotate(viewed=Exists(ComplaintViewed.objects.filter(complaint=OuterRef("pk"), user=self.request.user)))
        if self.request.query_params.get("scope") == "triage":
            qs = qs.order_by("created_at")  # oldest first
        if self.request.query_params.get("unviewed") in ("1", "true"):
            qs = qs.exclude(viewed_by__user=self.request.user)  # for the badge on "All complaints"
        return qs

    def get_serializer_class(self):
        return ComplaintDetailSerializer if self.action == "retrieve" else ComplaintListSerializer

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "request": self.request}

    def retrieve(self, request, *args, **kwargs):
        resp = super().retrieve(request, *args, **kwargs)
        ComplaintViewed.objects.get_or_create(complaint_id=kwargs["pk"], user=request.user)
        audit.log(request, "complaint.view", entity_type="complaint", entity_id=kwargs["pk"])
        return resp

    # ------------------------------------------------------------ registration
    def create(self, request, *args, **kwargs):
        """Registration of complaints received by phone, letter, walk-in or email (or saving a draft)."""
        if not has_perm(request.user, "register_complaint"):
            return _bad("Your role is not permitted to register complaints.", code=403)
        data = _flat(request.data)
        channel = data.get("channel")
        from core.models import ReceivingChannel
        if channel == Channel.PORTAL or not ReceivingChannel.objects.filter(code=channel, is_active=True).exists():
            return _bad("Select the channel the complaint was received through.", "channel")
        draft = str(data.get("draft", "")).lower() in ("1", "true", "yes")
        ser = ComplaintCreateSerializer(data=data, context={"offline": True, "draft": draft, "present_slots": _slots(request)})
        ser.is_valid(raise_exception=True)
        vd = ser.validated_data
        if not draft:
            _check_photos(formspecs.spec_for(vd.get("category")), _files(request))
        if not vd.get("date_received"):
            vd["date_received"] = timezone.localdate()
        if not draft and not vd.get("confirm_duplicate"):
            dups = services.find_duplicates(vd)
            if dups:
                return Response({"detail": "A similar open complaint already exists.", "duplicates": [
                    {"id": str(d.pk), "reference": d.reference, "subject": d.subject} for d in dups]}, status=status.HTTP_409_CONFLICT)
        complaint = services.create_complaint(vd, channel=channel, registered_by=request.user, request=request,
                                              draft=draft, attachments=_files(request))
        return Response(ComplaintDetailSerializer(complaint, context={"request": request}).data, status=status.HTTP_201_CREATED)

    # ------------------------------------------------------------ workflow
    def _run(self, request, name, fn):
        """Lock the case, check the action is allowed for this user and state, run it."""
        with transaction.atomic():
            c = Complaint.objects.select_for_update().get(pk=self.get_object().pk)
            if not allowed_actions(request.user, c).get(name):
                return _bad("You cannot do this to this complaint in its current state.", code=403)
            try:
                result = fn(c)
            except WorkflowError as e:
                return _bad(e.detail, e.field)
            if isinstance(result, Response):
                return result
        c.refresh_from_db()
        return Response(ComplaintDetailSerializer(c, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def triage(self, request, pk=None):
        d = request.data

        def run(c):
            cat = Category.objects.filter(pk=_pk(d.get("category")), is_active=True).first() if d.get("category") else c.category
            if not cat:
                raise WorkflowError("Select a category.", "category")
            c.category = cat
            if d.get("subcategory"):
                sub = cat.subcategories.filter(pk=_pk(d["subcategory"]), is_active=True).first()
                if not sub:
                    raise WorkflowError("Subcategory does not belong to the category.", "subcategory")
                c.subcategory = sub
            if d.get("division"):
                div = Division.objects.filter(pk=_pk(d["division"]), is_active=True).first()
                if not div:
                    raise WorkflowError("Select a valid division.", "division")
                if div.pk != c.division_id and request.user.base_role not in (Role.SUPER_ADMIN, Role.FOCAL):
                    raise WorkflowError("Only a Division Head can change the division; use Refer.", "division")
                c.division = div
            prio = Priority.objects.filter(pk=_pk(d.get("priority")), is_active=True).first()
            if not prio:
                raise WorkflowError("Select a priority.", "priority")
            services.apply_priority(c, prio)
            c.confidential_case = str(d.get("confidential_case", c.confidential_case)).lower() in ("1", "true")
            if c.internal_status == S.RECEIVED:
                services.move(c, S.TRIAGE, actor=request.user, reason="Triage started", request=request, notify_complainant=False)
            else:
                c.save()
            audit.log(request, "complaint.triage", entity_type="complaint", entity_id=c.pk, detail={"priority": prio.name})
        return self._run(request, "triage", run)

    @action(detail=True, methods=["get"], url_path="officers")
    def officers(self, request, pk=None):
        c = self.get_object()
        users = User.objects.filter(is_active=True, division_id=c.division_id, role__in=roles_with_base(Role.INVESTIGATOR))
        return Response([{"id": str(u.pk), "name": u.get_full_name() or u.email, "role": u.role_name} for u in users])

    @action(detail=True, methods=["get"], url_path="team")
    def team(self, request, pk=None):
        """Who is on this case in its division: the Division Head(s) (full access already), the assigned officer, and every
        other registered Investigating Officer, flagged `joined` when they were added to help."""
        c = self.get_object()
        person = lambda u, role: {"id": str(u.pk), "name": u.get_full_name() or u.email, "role": role}
        base = User.objects.filter(is_active=True, division_id=c.division_id)
        joined = set(c.joined_officers.values_list("pk", flat=True))
        heads = [person(u, u.role_name) for u in base.filter(role__in=roles_with_base(Role.FOCAL))]
        others = [{**person(u, u.role_name), "joined": u.pk in joined}
                  for u in base.filter(role__in=roles_with_base(Role.INVESTIGATOR)).exclude(pk=c.assigned_to_id)]
        # Officers from every division, so the Division Head can bring in help from elsewhere. Own division first.
        divisions = []
        for d in Division.objects.filter(is_active=True).order_by("name"):
            people = User.objects.filter(is_active=True, division_id=d.pk, role__in=roles_with_base(Role.INVESTIGATOR)).exclude(pk=c.assigned_to_id).order_by("first_name", "last_name", "email")
            if people:
                divisions.append({"id": str(d.pk), "name": d.name, "own": d.pk == c.division_id,
                                  "officers": [{**person(u, u.role_name), "joined": u.pk in joined} for u in people]})
        divisions.sort(key=lambda d: not d["own"])
        return Response({"heads": heads, "assigned": person(c.assigned_to, c.assigned_to.role_name) if c.assigned_to_id else None,
                         "officers": others, "divisions": divisions})

    @action(detail=True, methods=["post"])
    def _assign_to_officer(self, request, name, reason_default):
        d = request.data

        def run(c):
            officer = User.objects.filter(pk=_pk(d.get("assigned_to")), is_active=True, division_id=c.division_id,
                                          role__in=roles_with_base(Role.INVESTIGATOR)).first() if d.get("assigned_to") else None
            if not officer:
                raise WorkflowError("Select an Investigating Officer of this division.", "assigned_to")
            reason = str(d.get("reason", "")).strip()
            if c.assigned_to_id and not reason:
                raise WorkflowError("A reason is required to reassign.", "reason")
            if not c.priority_id:
                # No priority asked for here: use the one sent (if any), else "Normal", else the lowest-ranked active one.
                prio = (Priority.objects.filter(pk=_pk(d.get("priority")), is_active=True).first()
                        or Priority.objects.filter(is_active=True, name__iexact="Normal").first()
                        or Priority.objects.filter(is_active=True).order_by("rank").first())
                if not prio:
                    raise WorkflowError("No priority is configured. Ask an administrator to add one.", "priority")
                services.apply_priority(c, prio)
            c.assigned_to = officer
            c.joined_officers.remove(officer)
            if str(d.get("confidential_case", "")).lower() in ("1", "true"):
                c.confidential_case = True
            services.move(c, S.ASSIGNED, actor=request.user, reason=reason or reason_default, request=request, notify_complainant=False)
            notify([officer], f"Complaint {c.reference} assigned to you.", f"/staff/complaints/{c.pk}")
            services.email_users(c, "assignment", [officer])
        return self._run(request, name, run)

    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        return self._assign_to_officer(request, "assign", "Assigned to officer")

    @action(detail=True, methods=["post"])
    def join(self, request, pk=None):
        def run(c):
            raw_ids = request.data.get("officers")
            if not isinstance(raw_ids, list) or len(raw_ids) > 20:
                raise WorkflowError("Select up to 20 officers.", "officers")
            ids = {_pk(value) for value in raw_ids}
            if None in ids:
                raise WorkflowError("Select valid officers.", "officers")
            officers = list(User.objects.filter(pk__in=ids, is_active=True, division__isnull=False,
                                               role__in=roles_with_base(Role.INVESTIGATOR)))  # any division
            if len(officers) != len(ids) or c.assigned_to_id in ids:
                raise WorkflowError("Select Investigating Officers other than the assigned officer.", "officers")
            previous = set(c.joined_officers.values_list("pk", flat=True))
            c.joined_officers.set(officers)
            c.save()
            added = [u for u in officers if u.pk not in previous]
            if added:
                notify(added, f"You have joined complaint {c.reference} to assist the assigned officer.", f"/staff/complaints/{c.pk}")
            audit.log(request, "complaint.join_officers", entity_type="complaint", entity_id=c.pk,
                      detail={"officers": [str(u.pk) for u in officers], "divisions": sorted({u.division.name for u in officers})})
        return self._run(request, "join", run)

    @action(detail=True, methods=["post"])
    def refer(self, request, pk=None):
        d = request.data

        def run(c):
            reason = str(d.get("reason", "")).strip()
            target = Division.objects.filter(pk=_pk(d.get("division")), is_active=True).first()
            if not target or target.pk == c.division_id:
                raise WorkflowError("Select a different division to refer to.", "division")
            if not reason:
                raise WorkflowError("A reason is required to refer.", "reason")
            c.referred_from_id = c.division_id
            c.division = target
            c.joined_officers.clear()
            c.assigned_to = None
            services.move(c, S.REFERRED, actor=request.user, reason=f"Referred to {target.name}: {reason}", request=request, notify_complainant=False)
            notify(User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True, division=target), f"Complaint {c.reference} referred to your division.", f"/staff/complaints/{c.pk}")
            services.email_users(c, "referral", services.division_heads(target.pk), message=reason)
        return self._run(request, "refer", run)

    @action(detail=True, methods=["post"], url_path="not-in-mandate")
    def not_in_mandate(self, request, pk=None):
        d = request.data

        def run(c):
            reason = str(d.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("Give a reason.", "reason")
            c.closure_reason = reason
            c.closed_at = timezone.now()
            c.authority_referred_to = str(d.get("authority_referred_to", "")).strip()[:200]
            c.referral_date = _date_or_none(d.get("referral_date"), "referral_date") if d.get("referral_date") else (timezone.localdate() if c.authority_referred_to else None)
            services.move(c, S.NOT_WITHIN_MANDATE, actor=request.user, reason=reason, request=request, public_message=reason)
        return self._run(request, "not_in_mandate", run)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._run(request, "start", lambda c: services.move(
            c, S.INVESTIGATING, actor=request.user, reason="Investigation started", request=request, notify_complainant=False))

    def _apply_findings(self, c, d):
        for f in ("investigation_findings", "action_taken", "recommendation"):
            if f in d:
                setattr(c, f, str(d[f]).strip())
        if "authority_referred_to" in d:
            c.authority_referred_to = str(d["authority_referred_to"]).strip()[:200]
        if d.get("referral_date"):
            c.referral_date = _date_or_none(d["referral_date"], "referral_date")
        if d.get("outcome"):
            oc = Outcome.objects.filter(pk=_pk(d["outcome"]), is_active=True).first()
            if not oc:
                raise WorkflowError("Select a valid outcome.", "outcome")
            c.outcome = oc

    @action(detail=True, methods=["get"])
    def similar(self, request, pk=None):
        """Similar open cases in this division, and which of them this case is already linked with."""
        c = self.get_object()
        if not (allowed_actions(request.user, c).get("save_findings") or allowed_actions(request.user, c).get("assign")):
            return Response({"items": [], "total": 0})
        linked = set(CaseMessage.objects.filter(complaint=c, body__startswith="Linked with ").values_list("body", flat=True))
        items = []
        for score, o, why in services.similar_in_division(c, request.user):
            items.append({
                "id": o.pk, "reference": o.reference, "subject": o.subject, "status": o.get_internal_status_display(),
                "officer": (o.assigned_to.get_full_name() or o.assigned_to.email) if o.assigned_to else None,
                "why": why, "linked": any(b.startswith(f"Linked with {o.reference}") for b in linked),
                "has_resolution": bool(o.investigation_findings and o.action_taken),
            })
        return Response({"items": items, "total": services.similar_total(c), "days": services.SIMILAR_DAYS})

    @action(detail=True, methods=["post"], url_path="link-similar")
    def link_similar(self, request, pk=None):
        """Yes: handle this case together with a similar one. Notes go on both, and the findings can be reused."""
        def run(c):
            other = next((o for _, o, _ in services.similar_in_division(c, request.user) if str(o.pk) == str(request.data.get("id"))), None)
            if not other:
                raise WorkflowError("That complaint is not available to link.", "id")
            if not CaseMessage.objects.filter(complaint=c, body__startswith=f"Linked with {other.reference}").exists():
                services.add_message(c, author=request.user, visibility="internal", body=f"Linked with {other.reference}: similar complaint, handled together.")
                services.add_message(other, author=request.user, visibility="internal", body=f"Linked with {c.reference}: similar complaint, handled together.")
            if request.data.get("reuse"):
                if not allowed_actions(request.user, c).get("save_findings"):
                    raise WorkflowError("Start the investigation before reusing the findings.", "reuse")
                if not (other.investigation_findings and other.action_taken):
                    raise WorkflowError(f"{other.reference} has no findings to reuse yet.", "reuse")
                c.investigation_findings, c.action_taken = other.investigation_findings, other.action_taken
                c.recommendation, c.outcome = other.recommendation, other.outcome
                c.save()
                services.add_message(c, author=request.user, visibility="internal", body=f"Findings and action reused from {other.reference}.")
            audit.log(request, "complaint.linked_similar", entity_type="complaint", entity_id=c.pk)
        return self._run(request, "note", run)

    @action(detail=True, methods=["post"], url_path="save-findings")
    def save_findings(self, request, pk=None):
        def run(c):
            self._apply_findings(c, request.data)
            c.save()
            audit.log(request, "complaint.findings_saved", entity_type="complaint", entity_id=c.pk)
        return self._run(request, "save_findings", run)

    @action(detail=True, methods=["post"], url_path="request-info")
    def request_info(self, request, pk=None):
        def run(c):
            msg = str(request.data.get("message", "")).strip()
            if not msg:
                raise WorkflowError("Describe the information you need.", "message")
            services.add_message(c, author=request.user, body=msg, visibility="public", kind=CaseMessage.Kind.INFO_REQUEST)
            services.move(c, S.AWAITING_INFORMATION, actor=request.user, reason="Information requested", request=request, public_message=msg)
        return self._run(request, "request_info", run)

    @action(detail=True, methods=["post"], url_path="return")
    def return_to_head(self, request, pk=None):
        """The assigned officer sends the case back to the Division Head (back to Triage) with a reason."""
        def run(c):
            reason = str(request.data.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("Give the reason for returning this complaint.", "reason")
            officer = c.assigned_to
            c.assigned_to = None
            services.move(c, S.TRIAGE, actor=request.user, reason=f"Returned to Division Head: {reason}", request=request, notify_complainant=False)
            services.add_message(c, author=request.user, body=f"Returned to Division Head: {reason}", visibility="internal")
            heads = services.division_heads(c.division_id)
            notify(heads, f"{c.reference} returned by {(officer.get_full_name() or officer.email) if officer else 'the officer'}: {reason}"[:300], f"/staff/complaints/{c.pk}")
            services.email_users(c, "returned", heads, message=reason)
        return self._run(request, "return", run)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._run(request, "resume", lambda c: services.move(
            c, S.INVESTIGATING, actor=request.user, reason="Investigation resumed", request=request, notify_complainant=False))

    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        def run(c):
            self._apply_findings(c, request.data)
            missing = [f for f, v in (("investigation_findings", c.investigation_findings), ("action_taken", c.action_taken)) if not v]
            if missing:
                raise WorkflowError("Record the findings and the action taken before submitting.", missing[0])
            if c.outcome_id and "referred" in c.outcome.name.lower() and not c.authority_referred_to:
                raise WorkflowError("Enter the authority the complaint was referred to.", "authority_referred_to")
            services.move(c, S.SUBMITTED, actor=request.user, reason="Findings submitted to the Division Head", request=request)
            services.alert_officers(c, f"{c.reference}: findings submitted. Accept them, or send them to the Supervisor.", include_head=True)
            services.email_users(c, "resolution_submitted", services.division_heads(c.division_id))
        return self._run(request, "resolve", run)

    @action(detail=True, methods=["post"], url_path="send-to-management")
    def send_to_management(self, request, pk=None):
        """Division Head sends the officer's findings to the Supervisor(s) for approval instead of accepting them."""
        def run(c):
            note = str(request.data.get("note", "")).strip()
            managers = User.objects.filter(role__in=roles_with_base(Role.SUPERVISOR), is_active=True)
            if not managers.exists():  # check first so the case is never left waiting for nobody
                raise WorkflowError("There is no active Supervisor to send this to. Ask an Administrator to create one.")
            services.move(c, S.PENDING_APPROVAL, actor=request.user, reason=f"Sent to the Supervisor{': ' + note if note else ''}", request=request, notify_complainant=False)
            notify(managers, f"{c.reference}: findings awaiting your approval.", f"/staff/complaints/{c.pk}")
            services.email_users(c, "approval_requested", managers, message=note)
            if c.assigned_to_id:
                notify([c.assigned_to], f"{c.reference}: findings sent to the Supervisor for approval.", f"/staff/complaints/{c.pk}")
        return self._run(request, "send_to_management", run)

    @action(detail=True, methods=["post"], url_path="mgmt-approve")
    def mgmt_approve(self, request, pk=None):
        """Supervisor accepts the findings: the case becomes Resolved and goes to the Division Head to close."""
        def run(c):
            remarks = str(request.data.get("remarks", "")).strip()
            services.move(c, S.RESOLVED, actor=request.user, reason=f"Accepted by supervisor{': ' + remarks if remarks else ''}", request=request)
            services.alert_officers(c, f"{c.reference}: accepted by supervisor. Awaiting the Division Head's approval.", include_head=True)
            services.email_users(c, "resolution_submitted", services.division_heads(c.division_id))
        return self._run(request, "mgmt_approve", run)

    @action(detail=True, methods=["post"], url_path="mgmt-reject")
    def mgmt_reject(self, request, pk=None):
        """Supervisor does not accept the findings: the Division Head decides what happens next."""
        def run(c):
            reason = str(request.data.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("Say why the findings are not accepted.", "reason")
            services.add_message(c, author=request.user, body=f"Returned by supervisor: {reason}", visibility="internal")
            services.move(c, S.MANAGEMENT_REJECTED, actor=request.user, reason=f"Rejected by supervisor: {reason}", request=request, notify_complainant=False)
            heads = services.division_heads(c.division_id)
            notify(heads, f"{c.reference}: returned by supervisor. Decide the next step.", f"/staff/complaints/{c.pk}")
            services.email_users(c, "management_rejected", heads, message=reason)
            if c.assigned_to_id:
                notify([c.assigned_to], f"{c.reference}: the Supervisor did not accept the findings.", f"/staff/complaints/{c.pk}")
        return self._run(request, "mgmt_reject", run)

    @action(detail=True, methods=["post"], url_path="send-back")
    def send_back(self, request, pk=None):
        """Division Head sends a case rejected by supervisor back to the same Investigating Officer."""
        def run(c):
            reason = str(request.data.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("Give the officer instructions for the further work.", "reason")
            if not c.assigned_to_id:
                raise WorkflowError("No officer is assigned. Assign an officer instead.", "reason")
            services.add_message(c, author=request.user, body=f"Sent back to the officer: {reason}", visibility="internal")
            services.move(c, S.INVESTIGATING, actor=request.user, reason=f"Sent back to the officer: {reason}", request=request, notify_complainant=False)
            notify([c.assigned_to], f"{c.reference}: sent back to you for further work.", f"/staff/complaints/{c.pk}")
        return self._run(request, "send_back", run)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        def run(c):
            reason = str(request.data.get("closure_reason", "")).strip()
            if not reason:
                raise WorkflowError("Enter the closure reason.", "closure_reason")
            c.closure_reason = reason
            public = str(request.data.get("public_message", "")).strip() or (f"Outcome: {c.outcome.name}" if c.outcome_id else reason)
            if c.internal_status == S.SUBMITTED:  # the Division Head's approval is what makes it Resolved
                services.move(c, S.RESOLVED, actor=request.user, reason="Approved by the Division Head", request=request)
            services.move(c, S.CLOSED, actor=request.user, reason=f"Approved and closed: {reason}", request=request, public_message=public)
            if c.assigned_to_id:
                notify([c.assigned_to], f"{c.reference} approved and closed.", f"/staff/complaints/{c.pk}")
        return self._run(request, "approve", run)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        def run(c):
            reason = str(request.data.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("Say what must be done before resubmitting.", "reason")
            services.add_message(c, author=request.user, body=f"Resolution returned: {reason}", visibility="internal")
            services.move(c, S.INVESTIGATING, actor=request.user, reason=f"Resolution returned: {reason}", request=request, notify_complainant=False)
            if c.assigned_to_id:
                notify([c.assigned_to], f"{c.reference}: resolution returned for further work.", f"/staff/complaints/{c.pk}")
                services.email_users(c, "resolution_rejected", [c.assigned_to], message=reason)
        return self._run(request, "reject", run)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        def run(c):
            reason = str(request.data.get("reason", "")).strip()
            if not reason:
                raise WorkflowError("A reason is required to reopen.", "reason")
            services.move(c, S.INVESTIGATING if c.assigned_to_id else S.TRIAGE, actor=request.user, reason=f"Reopened: {reason}", request=request)
            if c.assigned_to_id:
                notify([c.assigned_to], f"{c.reference} reopened.", f"/staff/complaints/{c.pk}")
        return self._run(request, "reopen", run)

    def _message(self, request, name, visibility, kind):
        files = _files(request)

        def run(c):
            body = str(request.data.get("body", "")).strip()
            if not body:
                raise WorkflowError("Enter the message.", "body")
            msg = services.add_message(c, author=request.user, body=body, visibility=visibility, kind=kind)
            for att in files:
                att.complaint, att.message, att.uploaded_by, att.visibility = c, msg, request.user, visibility
                att.save()
            audit.log(request, f"complaint.{visibility}_message", entity_type="complaint", entity_id=c.pk)
        return self._run(request, name, run)

    @action(detail=True, methods=["post"], url_path="public-message")
    def public_message(self, request, pk=None):
        return self._message(request, "message", "public", CaseMessage.Kind.NOTE)

    @action(detail=True, methods=["post"], url_path="internal-note")
    def internal_note(self, request, pk=None):
        return self._message(request, "note", "internal", CaseMessage.Kind.NOTE)

    @action(detail=True, methods=["post"], url_path="stakeholder-review")
    def stakeholder_review(self, request, pk=None):
        def run(c):
            # Who to send to: the addresses typed on the form, or else the provider's contact email from the master list.
            raw = request.data.get("recipients")
            if isinstance(raw, list):
                raw = ",".join(str(x) for x in raw)
            raw = str(raw or "").strip() or (c.provider.contact_email if c.provider_id else "")
            people = list(dict.fromkeys(p.strip().lower() for p in re.split(r"[,;\s]+", raw) if p.strip()))
            if not people:
                raise WorkflowError("Enter the email address to send the notice to.", "recipients")
            if len(people) > 5:
                raise WorkflowError("Send to at most 5 email addresses at a time.", "recipients")
            from django.core.exceptions import ValidationError as DjangoValidationError
            from django.core.validators import validate_email
            for address in people:
                try:
                    validate_email(address)
                except DjangoValidationError:
                    raise WorkflowError(f"{address[:80]} is not a valid email address.", "recipients")
            message = str(request.data.get("message", "")).strip()
            for address in people:
                if services.send_event(c, "stakeholder_review", address, message=message) is None:
                    raise WorkflowError("No stakeholder email template is configured.")
            audit.log(request, "complaint.stakeholder_notified", entity_type="complaint", entity_id=c.pk, detail={"recipients": people})
        return self._run(request, "stakeholder_review", run)

    @action(detail=True, methods=["post"], url_path="register")
    def register(self, request, pk=None):
        """Formally register a saved draft."""
        def run(c):
            vd = ComplaintCreateSerializer(c).data
            probe = ComplaintCreateSerializer(data={k: v for k, v in vd.items() if v not in (None, "")} | {"channel": c.channel},
                                              context={"offline": True})
            if not probe.is_valid():
                return Response(probe.errors, status=400)
            services.register_draft(c, actor=request.user, request=request)
        return self._run(request, "register_draft", run)

    @action(detail=True, methods=["post"], url_path="update-draft")
    def update_draft(self, request, pk=None):
        data = _flat(request.data)

        def run(c):
            ser = ComplaintCreateSerializer(c, data=data, partial=True, context={"offline": True, "draft": True})
            ser.is_valid(raise_exception=True)
            ser.save()
            for att in _files(request):
                att.complaint, att.uploaded_by = c, request.user
                att.save()
        return self._run(request, "register_draft", run)

    @action(detail=True, methods=["post"], url_path="upload")
    def upload(self, request, pk=None):
        """Add documents to a case. Public visibility needs the permission to message the complainant."""
        files = _files(request)
        visibility = "public" if str(request.data.get("visibility", "")).lower() == "public" else "internal"

        def run(c):
            if not files:
                raise WorkflowError("Choose at least one file.", "files")
            if visibility == "public" and not allowed_actions(request.user, c).get("message"):
                raise WorkflowError("You cannot share documents with the complainant.", "visibility")
            for att in files:
                att.complaint, att.uploaded_by, att.visibility = c, request.user, visibility
                att.save()
            audit.log(request, "complaint.upload", entity_type="complaint", entity_id=c.pk, detail={"files": len(files), "visibility": visibility})
        return self._run(request, "note", run)

    @action(detail=True, methods=["get"], url_path=r"attachments/(?P<att_id>[0-9a-f-]{36})")
    def attachment(self, request, pk=None, att_id=None):
        c = self.get_object()
        att = Attachment.objects.filter(complaint=c, pk=att_id).first()
        if att is None:
            raise Http404
        audit.log(request, "complaint.attachment_download", entity_type="complaint", entity_id=c.pk, detail={"attachment": str(att.pk)})
        return _file_response(request, att.file, att.original_name)

    @action(detail=True, methods=["get"], url_path=r"followup-files/(?P<file_id>[0-9a-f-]{36})")
    def followup_file(self, request, pk=None, file_id=None):
        c = self.get_object()
        f = FollowUpFile.objects.filter(followup__complaint=c, pk=file_id).first()
        if f is None:
            raise Http404
        audit.log(request, "complaint.attachment_download", entity_type="complaint", entity_id=c.pk, detail={"followup_file": str(f.pk)})
        return _file_response(request, f.file, f.original_name)


class AdminUploadsView(APIView):
    """Administrator: storage totals and every uploaded document, newest first."""

    def get(self, request):
        from django.db.models import Count, Q, Sum
        from accounts.permissions import has_role
        from core.limits import get_limits
        if not has_role(request.user, Role.SUPER_ADMIN):
            return Response({"detail": "Not permitted."}, status=403)
        qs = Attachment.objects.select_related("complaint", "uploaded_by").order_by("-created_at")
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(Q(original_name__icontains=q) | Q(complaint__reference__iexact=q))
        if request.query_params.get("visibility") in ("public", "internal"):
            qs = qs.filter(visibility=request.query_params["visibility"])
        totals = Attachment.objects.aggregate(count=Count("id"), bytes=Sum("size"))
        try:
            page, size = max(1, int(request.query_params.get("page", 1))), 25
        except ValueError:
            page, size = 1, 25
        total = qs.count()
        rows = qs[(page - 1) * size: page * size]
        audit.log(request, "uploads.view", entity_type="uploads")
        return Response({
            "count": totals["count"] or 0, "total_bytes": totals["bytes"] or 0, "limits": get_limits(),
            "matches": total, "page": page, "pages": max(1, -(-total // size)),
            "results": [{
                "id": str(a.pk), "name": a.original_name, "size": a.size, "visibility": a.visibility, "created_at": a.created_at,
                "complaint": str(a.complaint_id), "reference": a.complaint.reference,
                "scan_status": a.scan_status, "scan_detail": a.scan_detail, "scanned_at": a.scanned_at,
                "uploaded_by": (a.uploaded_by.get_full_name() or a.uploaded_by.email) if a.uploaded_by else "Complainant",
            } for a in rows],
        })


class AdminDocumentScanView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from pathlib import Path
        from django.shortcuts import get_object_or_404
        from accounts.permissions import has_role
        from core import filescan
        if not has_role(request.user, Role.SUPER_ADMIN):
            return Response({"detail": "Not permitted."}, status=403)
        attachment = get_object_or_404(Attachment, pk=pk)
        try:
            with attachment.file.open("rb") as file:
                antivirus = filescan.scan(file, Path(attachment.original_name).suffix.lstrip(".").lower())
            state = "clean" if antivirus else "basic"
            detail = "No threats found by antivirus." if antivirus else "Basic file checks passed; antivirus was not available."
        except filescan.Unsafe as reason:
            state, detail = ("error" if "could not be checked" in str(reason) else "blocked"), str(reason)
        except Exception:
            state, detail = "error", "Could not complete the scan. Please try again."
        attachment.scan_status = state
        attachment.scan_detail = detail[:300]
        attachment.scanned_at = timezone.now()
        attachment.save(update_fields=["scan_status", "scan_detail", "scanned_at"])
        audit.log(request, "attachment.scan", entity_type="attachment", entity_id=attachment.pk, detail={"status": state})
        return Response({"scan_status": state, "scan_detail": detail, "scanned_at": attachment.scanned_at})


class AdminUnsafeDocumentDeleteView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        from django.shortcuts import get_object_or_404
        from accounts.permissions import has_role
        if not has_role(request.user, Role.SUPER_ADMIN):
            return Response({"detail": "Not permitted."}, status=403)
        with transaction.atomic():
            attachment = get_object_or_404(Attachment.objects.select_for_update(), pk=pk)
            if attachment.scan_status != "blocked":
                return Response({"detail": "Only documents flagged as unsafe can be deleted here."}, status=400)
            storage, name = attachment.file.storage, attachment.file.name
            audit.log(request, "attachment.delete_unsafe", entity_type="attachment", entity_id=attachment.pk,
                      detail={"complaint": str(attachment.complaint_id), "name": attachment.original_name, "reason": attachment.scan_detail})
            attachment.delete()
            transaction.on_commit(lambda: storage.delete(name))
        return Response(status=204)
