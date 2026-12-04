from rest_framework import mixins, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Division
from accounts.permissions import IsSuperAdmin
from accounts.views import AuditedModelViewSet

from rest_framework import status
from rest_framework.decorators import action

from .models import (
    ApiLog, EmailLog, NotificationLog, SmsLog,
    AuditLog, Category, ClosureReason, ContentLanguage, Dzongkhag, Gewog, Notification, Outcome, Priority,
    FormQuestion, Provider, ProviderType, ReceivingChannel, Subcategory, SystemConfiguration,
)
from .serializers import (
    AuditLogSerializer, CategorySerializer, DzongkhagSerializer, FormQuestionSerializer, SubcategorySerializer,
)
from .utils import parse_uuid
from . import audit
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
import re
from django.core.exceptions import ValidationError as DjangoValidationError


DEFAULT_DECLARATION = (
    "To the best of my knowledge and belief, I have placed all the relevant facts before the Authority and no proceedings "
    "are pending in any court of law in respect of any matter alleged in the complaint. I shall inform the Authority forthwith "
    "if, during the pendency of the inquiry, any matter alleged in the complaint becomes the subject matter of any proceedings "
    "in a court of law. I understand that withholding of information or giving false information is an offence and may result "
    "in legal action against me."
)


class MetaView(APIView):
    """Public reference data for forms."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        cats = Category.objects.filter(is_active=True).select_related("default_division").prefetch_related("subcategories")
        dzongkhags = Dzongkhag.objects.filter(is_active=True)
        categories = CategorySerializer(cats, many=True).data
        # Rank 1 = the category complaints are filed under most often. A rank, not a count, so no figures are exposed.
        from django.db.models import Count
        from complaints.models import Complaint, InternalStatus
        used = dict(Complaint.objects.exclude(internal_status=InternalStatus.DRAFT).values_list("category").annotate(n=Count("id")))
        order = sorted(categories, key=lambda c: (-used.get(c["id"], 0), c["name"].lower()))
        for rank, c in enumerate(order, 1):
            c["popularity"] = rank
        return Response({
            "dzongkhags": [
                {"id": d.id, "name": d.name}
                for d in dzongkhags
            ],
            "gewogs": [{"id": g["id"], "name": g["name"], "dzongkhag": g["dzongkhag_id"]}
                       for g in Gewog.objects.filter(is_active=True, dzongkhag__is_active=True).values("id", "name", "dzongkhag_id")],
            "divisions": list(Division.objects.filter(is_active=True).values("id", "name")),
            "declaration_text": SystemConfiguration.get("declaration_text", DEFAULT_DECLARATION),
            "limits": __import__("core.limits", fromlist=["get_limits"]).get_limits(),
            "provider_types": list(ProviderType.objects.filter(is_active=True).values("id", "name")),
            "providers": [{"id": p.id, "name": p.name, "provider_type": p.provider_type_id, "dzongkhags": [d.id for d in p.dzongkhags.all()]}
                          for p in Provider.objects.filter(is_active=True).prefetch_related("dzongkhags")],
            "priorities": list(Priority.objects.filter(is_active=True).values("id", "name", "response_days", "resolution_days")),
            "outcomes": list(Outcome.objects.filter(is_active=True).values("id", "name")),
            "closure_reasons": list(ClosureReason.objects.filter(is_active=True).values("id", "name")),
            "categories": categories,
            "channels": [{"value": c, "label": n} for c, n in ReceivingChannel.objects.filter(is_active=True, is_system=False).values_list("code", "name")],
        })


class AuditedCategoryDeletionMixin:
    def destroy(self, request, *args, **kwargs):
        from django.db import transaction
        from django.db.models.deletion import ProtectedError
        obj = self.get_object()
        entity_id, name = obj.pk, obj.name
        try:
            with transaction.atomic():
                obj.delete()
                audit.log(request, f"{self.entity_type}.delete", entity_type=self.entity_type,
                          entity_id=entity_id, detail={"name": name})
        except ProtectedError:
            return Response({"detail": "This item is still linked to complaints or subcategories. Remove unused subcategories first, or deactivate the category to preserve complaint history."}, status=status.HTTP_409_CONFLICT)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CategoryAdminViewSet(AuditedCategoryDeletionMixin, AuditedModelViewSet):
    queryset = Category.objects.prefetch_related("subcategories")
    serializer_class = CategorySerializer
    entity_type = "category"

    def get_serializer_class(self):
        from rest_framework import serializers

        class Writable(serializers.ModelSerializer):
            class Meta:
                model = Category
                fields = ["id", "name", "is_active", "default_division", "urban_division", "rural_division", "default_priority", "description"]

        return CategorySerializer if self.action in ("list", "retrieve") else Writable


class SubcategoryAdminViewSet(AuditedCategoryDeletionMixin, AuditedModelViewSet):
    queryset = Subcategory.objects.select_related("category")
    serializer_class = SubcategorySerializer
    entity_type = "subcategory"


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsSuperAdmin]
    serializer_class = AuditLogSerializer

    def get_queryset(self):
        qs = AuditLog.objects.all()
        p = self.request.query_params
        if p.get("action"):
            qs = qs.filter(action__startswith=p["action"])
        if p.get("entity_type"):
            qs = qs.filter(entity_type=p["entity_type"])
        if p.get("actor"):
            qs = qs.filter(actor_email__icontains=p["actor"])
        return qs


class DzongkhagAdminViewSet(AuditedModelViewSet):
    queryset = Dzongkhag.objects.all()
    serializer_class = DzongkhagSerializer
    entity_type = "dzongkhag"


class ReceivingChannelAdminViewSet(AuditedModelViewSet):
    """Master data > Channels: the ways a complaint can reach BICMA. The name is chosen; the code kept on complaints is made from it."""
    queryset = ReceivingChannel.objects.all()
    entity_type = "channel"

    def get_serializer_class(self):
        from django.utils.text import slugify
        from rest_framework import serializers as drf

        class Ser(drf.ModelSerializer):
            class Meta:
                model = ReceivingChannel
                fields = ["id", "name", "code", "is_active", "is_system"]
                read_only_fields = ["code", "is_system"]

            def validate_name(self, value):
                value = " ".join(value.split())
                if ReceivingChannel.objects.filter(name__iexact=value).exclude(pk=getattr(self.instance, "pk", None)).exists():
                    raise drf.ValidationError("A channel with this name already exists.")
                return value

            def validate_is_active(self, value):
                if not value and self.instance is not None and self.instance.is_system:
                    raise drf.ValidationError("The public portal cannot be switched off.")
                return value

            def create(self, validated):
                base = slugify(validated["name"]).replace("-", "_")[:18] or "channel"
                code, n = base, 2
                while ReceivingChannel.objects.filter(code=code).exists():
                    code, n = f"{base[:16]}_{n}", n + 1
                return ReceivingChannel.objects.create(code=code, **validated)

        return Ser


class NotificationListView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        Notification.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get(self, request):
        mine = Notification.objects.filter(user=request.user)
        items = [
            {"id": n.id, "message": n.message, "link": n.link, "read": n.read_at is not None, "created_at": n.created_at}
            for n in mine[:20]
        ]
        return Response({"unread_count": mine.filter(read_at__isnull=True).count(), "results": items})


class NotificationReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk=None):
        qs = Notification.objects.filter(user=request.user, read_at__isnull=True)  # only ever the caller's own
        if pk is not None:
            qs = qs.filter(pk=pk)
        qs.update(read_at=timezone.now())
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsView(APIView):
    """System settings (Administrator). Whitelisted keys only; every change is audited."""

    permission_classes = [IsSuperAdmin]

    def _current(self):
        from .limits import get_limits
        from complaints.models import reference_length
        from .formspecs import reality_shows
        return {"reference_length": reference_length(), "reality_shows": "\n".join(reality_shows()),
                "declaration_text": SystemConfiguration.get("declaration_text", DEFAULT_DECLARATION), **get_limits()}

    def get(self, request):
        return Response(self._current())

    def patch(self, request):
        from . import limits
        d, errors, changed = request.data, {}, {}
        if "reference_length" in d:
            from complaints.models import REFERENCE_LENGTH_RANGE as lo_hi
            raw = d["reference_length"]
            if isinstance(raw, (int, str)) and not isinstance(raw, bool) and str(raw).strip().isdigit() and lo_hi[0] <= int(raw) <= lo_hi[1]:
                changed["reference_length"] = int(raw)
            else:
                errors["reference_length"] = [f"Enter a number of digits from {lo_hi[0]} to {lo_hi[1]}."]
        if "reality_shows" in d:
            raw = d["reality_shows"]
            lines = [x.strip() for x in (raw if isinstance(raw, list) else str(raw or "").splitlines())]
            lines = list(dict.fromkeys(x for x in lines if x))
            if len(lines) > 200 or any(len(x) > 120 for x in lines):
                errors["reality_shows"] = ["Up to 200 shows, each at most 120 characters."]
            else:
                changed["reality_shows"] = "\n".join(lines)
        if "declaration_text" in d:
            text = str(d["declaration_text"]).strip()
            if 20 <= len(text) <= 3000:
                changed["declaration_text"] = text
            else:
                errors["declaration_text"] = ["Enter the declaration (20 to 3000 characters)."]
        lim = {k: d[k] for k in (*limits.BOUNDS, "upload_types", "upload_instructions") if k in d}
        for k, msg in limits.validate_limits(lim).items():
            errors[k] = [msg]
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        if "reference_length" in changed:
            SystemConfiguration.objects.update_or_create(key="reference_serial_length", defaults={
                "value": str(changed["reference_length"]), "description": "Digits in the random number at the end of a reference"})
        if "reality_shows" in changed:
            SystemConfiguration.objects.update_or_create(key="reality_shows", defaults={
                "value": changed["reality_shows"], "description": "Reality shows listed on the Online Reality Show complaint form (one per line)"})
        if "declaration_text" in changed:
            SystemConfiguration.objects.update_or_create(key="declaration_text", defaults={"value": changed["declaration_text"], "description": "Public form declaration"})
        if lim:
            before = limits.get_limits()
            limits.save_limits(lim)
            changed.update({k: {"before": before[k], "after": v} for k, v in lim.items() if before[k] != v})
        if changed:
            audit.log(request, "settings.update", entity_type="settings", entity_id="settings",
                      detail={k: (v if k != "declaration_text" else {"length": len(v)}) for k, v in changed.items()})
        return Response(self._current())


class SecurityScanView(APIView):
    """Administrator: scan the system's packages for known vulnerabilities, and read the last result."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import depscan
        return Response(depscan.last() or {})

    def post(self, request):
        from . import depscan
        try:
            result = depscan.run()
        except Exception as exc:  # the vulnerability database is an outside service
            return Response({"detail": f"The scan could not reach the vulnerability database ({type(exc).__name__}). Check the server's internet access and try again."},
                            status=status.HTTP_502_BAD_GATEWAY)
        audit.log(request, "security.scan", entity_type="settings", entity_id="security_scan",
                  detail={"packages": result["packages"], "findings": len(result["findings"])})
        return Response(result)


class SecurityChecksView(APIView):
    """Administrator: state of each automated security check, and run one (or all) now."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import secscan
        return Response({"checks": secscan.overview()})

    def post(self, request):
        from . import secscan
        key = request.data.get("check")
        if key and key not in dict((k, 1) for k, _, _ in secscan.CHECKS):
            return Response({"detail": "Unknown check."}, status=status.HTTP_400_BAD_REQUEST)
        if key == "k6":  # a load test: start it in the background, the card shows "running" until it finishes
            from . import k6run
            try:
                k6run.start()
            except k6run.K6Refused as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            audit.log(request, "security.k6_start", entity_type="settings", entity_id="security_checks", detail={"target": k6run.settings()[0]})
            return Response({"checks": secscan.overview()})
        secscan.run(key) if key else secscan.run_all()
        audit.log(request, "security.check", entity_type="settings", entity_id="security_checks", detail={"check": key or "all"})
        return Response({"checks": secscan.overview()})


class SecurityChecksConfigView(APIView):
    """Administrator: save the address and credentials of a security check from Settings."""

    permission_classes = [IsSuperAdmin]

    def post(self, request):
        from . import secscan
        key = request.data.get("check")
        if key not in secscan.FIELDS:
            return Response({"detail": "Unknown check."}, status=status.HTTP_400_BAD_REQUEST)
        values = request.data.get("values") or {}
        repo = str(values.get("GITHUB_REPO", "")).strip()
        if key == "ci" and repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            return Response({"detail": "Enter the repository as owner/name."}, status=status.HTTP_400_BAD_REQUEST)
        gl = str(values.get("GITLAB_PROJECT", "")).strip()
        if key in ("ci", "gitlab", "k6") and gl and not re.fullmatch(r"[\w.-]+(/[\w.-]+)+", gl):
            return Response({"detail": "Enter the GitLab project as group/subgroup/name."}, status=status.HTTP_400_BAD_REQUEST)
        for name in ("SONARQUBE_URL", "ZAP_URL", "ZAP_TARGET", "GITLAB_URL", "LOADTEST_TARGET"):
            v = str(values.get(name, "")).strip()
            if v and not re.match(r"https?://", v):
                return Response({"detail": "Addresses must start with http:// or https://."}, status=status.HTTP_400_BAD_REQUEST)
        secscan.save_config(key, values)
        audit.log(request, "security.check_config", entity_type="settings", entity_id="security_checks", detail={"check": key})
        if any(k == key for k, _, _ in secscan.CHECKS):  # ZAP has no check card: its settings are saved from the ZAP scans section
            secscan.run(key, notify_admins=False)
        return Response({"checks": secscan.overview(), "zap_fields": secscan.fields_for("zap")})


class ActiveStatusFilter:
    """?status=active or ?status=inactive on the master lists, so paging counts only the rows that are shown."""

    def filter_queryset(self, request, queryset, view):
        wanted = request.query_params.get("status")
        if wanted in ("active", "inactive"):
            queryset = queryset.filter(is_active=(wanted == "active"))
        return queryset


def _master(model, fields, entity, search=("name",)):
    from rest_framework import serializers as drf
    from rest_framework.filters import SearchFilter

    ser = type(f"{model.__name__}Serializer", (drf.ModelSerializer,), {
        "Meta": type("Meta", (), {"model": model, "fields": ["id", *fields, "is_active"]})})
    return type(f"{model.__name__}AdminViewSet", (AuditedModelViewSet,), {
        "queryset": model.objects.all(), "serializer_class": ser, "entity_type": entity,
        "filter_backends": [SearchFilter, ActiveStatusFilter], "search_fields": list(search)})


ProviderTypeAdminViewSet = _master(ProviderType, ["name"], "provider_type")
ProviderAdminViewSet = _master(Provider, ["name", "provider_type", "licence_number", "contact_email", "dzongkhags"], "provider", ("name", "licence_number"))
PriorityAdminViewSet = _master(Priority, ["name", "rank", "response_days", "resolution_days"], "priority")
OutcomeAdminViewSet = _master(Outcome, ["name"], "outcome")
ClosureReasonAdminViewSet = _master(ClosureReason, ["name"], "closure_reason")
ContentLanguageAdminViewSet = _master(ContentLanguage, ["name"], "content_language")
GewogAdminViewSet = _master(Gewog, ["name", "dzongkhag"], "gewog")


class FormQuestionAdminViewSet(AuditedModelViewSet):
    """Administrator: questions added to each division's complaint form. Switched off or deleted."""

    serializer_class = FormQuestionSerializer
    entity_type = "form_question"

    def get_queryset(self):
        qs = FormQuestion.objects.select_related("division", "category")
        p = self.request.query_params
        if parse_uuid(p.get("division")):
            qs = qs.filter(division_id=parse_uuid(p.get("division")))
        return qs.order_by("division__name", "position", "created_at")

    def destroy(self, request, *args, **kwargs):
        """Remove a question for good (it can also just be switched off). Answers already given stay with their complaints."""
        q = self.get_object()
        pk, detail = q.pk, {"label": q.label, "kind": q.kind, "division": q.division.name}
        q.delete()
        audit.log(request, "form_question.delete", entity_type="form_question", entity_id=pk, detail=detail)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_create(self, serializer):
        last = FormQuestion.objects.filter(division=serializer.validated_data["division"]).order_by("-position").values_list("position", flat=True).first()
        serializer.validated_data.setdefault("position", (last or 0) + 1)
        super().perform_create(serializer)


class LogListView(APIView):
    """Administrator: read the API, email (SMTP) and SMS logs, newest first, with filters and paging."""

    permission_classes = [IsSuperAdmin]
    MODELS = {"api": ApiLog, "email": EmailLog, "sms": SmsLog}

    def get(self, request, kind):
        from django.db.models import Q
        from .utils import parse_date
        model = self.MODELS.get(kind)
        if model is None:
            return Response({"detail": "Unknown log."}, status=status.HTTP_404_NOT_FOUND)
        qs = model.objects.all()
        p = request.query_params
        if kind == "api":
            if p.get("service") in ("dcrc", "zest", "ndi"):
                qs = qs.filter(service=p["service"])
            if p.get("result") == "errors":
                qs = qs.filter(Q(status__gte=400) | Q(status=0))
            elif p.get("result") == "ok":
                qs = qs.filter(status__gte=200, status__lt=400)
            if p.get("q"):
                qs = qs.filter(Q(path__icontains=p["q"]) | Q(error__icontains=p["q"]))
        else:
            if p.get("result") in ("sent", "failed"):
                qs = qs.filter(status=p["result"])
            if p.get("q"):
                f = Q(recipient__icontains=p["q"]) | Q(reference__iexact=p["q"])
                qs = qs.filter(f | Q(subject__icontains=p["q"])) if kind == "email" else qs.filter(f)
        start, end = parse_date(p.get("date_from")), parse_date(p.get("date_to"))
        if start:
            qs = qs.filter(created_at__date__gte=start)
        if end:
            qs = qs.filter(created_at__date__lte=end)
        try:
            page, size = max(1, int(p.get("page", 1))), min(100, max(1, int(p.get("page_size", 25))))
        except ValueError:
            page, size = 1, 25
        total = qs.count()
        rows = list(qs[(page - 1) * size: page * size].values())
        undelivered = set()
        if kind == "email":
            ids = [r["notification_id"] for r in rows if r.get("notification_id")]
            undelivered = {n for n in NotificationLog.objects.filter(pk__in=ids).exclude(status="sent").values_list("pk", flat=True)}
        for r in rows:
            r["id"] = str(r["id"])
            if kind == "email":
                # a failed case email that has not been delivered since can be resent (optionally to a corrected address)
                r["resendable"] = r["status"] == "failed" and r.get("notification_id") in undelivered
                r["notification_id"] = str(r["notification_id"]) if r.get("notification_id") else None
        return Response({"count": total, "page": page, "pages": max(1, -(-total // size)), "results": rows})


class EmailResendView(APIView):
    """Administrator: send a failed case email again, optionally to a corrected address (the address is saved on the case email)."""

    permission_classes = [IsSuperAdmin]

    def post(self, request, pk):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.core.validators import validate_email
        from complaints.services import deliver
        entry = EmailLog.objects.filter(pk=parse_uuid(pk)).select_related("notification").first()
        note = entry.notification if entry else None
        if entry is None or note is None:
            return Response({"detail": "This email cannot be resent (it may hold a one-time code). The person can ask for a new one."}, status=400)
        if note.status == "sent":
            return Response({"detail": "This email has already been delivered."}, status=400)
        address = str(request.data.get("recipient", "")).strip().lower()
        before = note.recipient
        if address and address != before:
            try:
                validate_email(address)
            except DjangoValidationError:
                return Response({"recipient": ["Enter a valid email address."]}, status=400)
            note.recipient, note.attempts = address, 0  # a new address gets a fresh set of automatic retries
            note.save(update_fields=["recipient", "attempts"])
        delivered = deliver(note)
        audit.log(request, "email.resend", entity_type="complaint", entity_id=note.complaint_id,
                  detail={"event": note.event, "from": before, "to": note.recipient, "delivered": delivered})
        return Response({"status": note.status, "recipient": note.recipient, "error": note.error})


class ApiStatusView(APIView):
    """Administrator: state, uptime and history of the external APIs; POST runs a check now."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import apihealth
        try:
            hours = min(24 * 30, max(1, int(request.query_params.get("hours", 24))))
        except ValueError:
            hours = 24
        return Response({"hours": hours, "services": apihealth.summary(hours)})

    def post(self, request):
        from . import apihealth
        results = apihealth.check_all()
        audit.log(request, "api_status.check", entity_type="api", detail={"services": [c.service for c in results]})
        return self.get(request)


class WorkflowView(APIView):
    """The complaint workflow steps (Administrator): switch steps on or off and set their order."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import workflowconfig as wf
        return Response({"steps": wf.describe()})

    def put(self, request):
        from . import workflowconfig as wf
        before = wf.get_steps()
        steps, error = wf.validate(request.data.get("steps"))
        if error:
            return Response({"steps": [error]}, status=status.HTTP_400_BAD_REQUEST)
        wf.save_steps(steps)
        audit.log(request, "workflow.update", entity_type="settings", entity_id="workflow",
                  detail={"before": [f"{x['key']}:{'on' if x['enabled'] else 'off'}" for x in before], "after": [f"{x['key']}:{'on' if x['enabled'] else 'off'}" for x in steps]})
        return Response({"steps": wf.describe()})


class SecurityReportView(APIView):
    """Administrator: a PDF of everything that is not clear and what to update or fix."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from django.http import HttpResponse
        from . import secscan
        pdf = secscan.report_pdf(by=request.user.get_full_name() or request.user.email)
        audit.log(request, "security.report", entity_type="settings", entity_id="security_report")
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="security-report-{timezone.localtime():%Y-%m-%d}.pdf"'
        return resp


class SecuritySolveView(APIView):
    """Administrator: Solve button. Starts the GitHub job that opens a pull request with the fixes."""

    permission_classes = [IsSuperAdmin]

    def post(self, request):
        from . import secscan
        ok, message, link = secscan.solve(request.data.get("check"))
        audit.log(request, "security.solve", entity_type="settings", entity_id="security_solve", detail={"started": ok})
        return Response({"started": ok, "message": message, "link": link}, status=200 if ok else 400)


class StorageView(APIView):
    """Administrator: how much space the system uses and what takes the most."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import storage
        return Response(storage.overview())

    def post(self, request):
        """Switch the daily shrinking of resolved complaints' pictures on or off, and/or run it now."""
        from complaints import compress
        if "enabled" in request.data:
            compress.set_enabled(bool(request.data["enabled"]))
            audit.log(request, "storage.compress_setting", entity_type="settings", entity_id="compress_resolved_files", detail={"enabled": bool(request.data["enabled"])})
        result = None
        if request.data.get("run"):
            result = compress.run()
            audit.log(request, "storage.compress_run", entity_type="settings", entity_id="compress_resolved_files", detail=result)
        from . import storage
        return Response({**storage.overview(), "result": result})


class StorageReportView(APIView):
    """Administrator: the same figures as a PDF."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from django.http import HttpResponse
        from . import storage
        pdf = storage.report_pdf(by=request.user.get_full_name() or request.user.email)
        audit.log(request, "storage.report", entity_type="settings", entity_id="storage_report")
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="storage-report.pdf"'
        return resp


def _zap_scan_dict(s, with_findings=False):
    d = {"id": str(s.id), "target": s.target, "scan_type": s.scan_type, "authenticated": s.authenticated, "openapi_url": s.openapi_url, "status": s.status,
         "stage": s.stage, "progress": s.progress, "error": s.error, "counts": s.counts, "created_at": s.created_at, "finished_at": s.finished_at,
         "started_by": (s.started_by.get_full_name() or s.started_by.email) if s.started_by else "", "retest_of": str(s.retest_of_id) if s.retest_of_id else None}
    if with_findings:
        from .zapscan import RISK_ORDER
        d["findings"] = [{"id": str(f.id), "alert": f.alert, "risk": f.risk, "confidence": f.confidence, "url": f.url, "method": f.method, "param": f.param,
                          "evidence": f.evidence, "description": f.description, "solution": f.solution, "reference": f.reference, "cwe": f.cwe,
                          "status": f.status, "note": f.note, "reopened": f.reopened}
                         for f in sorted(s.findings.all(), key=lambda f: (RISK_ORDER.get(f.risk, 4), f.alert))]
    return d


class ZapScansView(APIView):
    """Administrator: list the OWASP ZAP scans (with the approved scope) and start a new one."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import zapscan
        from .models import ZapScan
        zapscan.refresh_stale()
        from . import secscan
        return Response({**zapscan.settings_summary(), "fields": secscan.fields_for("zap"), "scans": [_zap_scan_dict(s) for s in ZapScan.objects.select_related("started_by")[:50]]})

    def post(self, request):
        from . import zapscan
        d = request.data
        try:
            scan = zapscan.create(request.user, str(d.get("target", "")) or (zapscan.allowed_targets() or [""])[0], str(d.get("scan_type", "baseline")), d.get("authenticated") is True,
                                  str(d.get("openapi_url", "")), d.get("authorized") is True)
        except zapscan.ScanRefused as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        audit.log(request, "security.zap_scan", entity_type="zap_scan", entity_id=scan.id, detail={"target": scan.target[:200], "type": scan.scan_type, "authenticated": scan.authenticated})
        return Response(_zap_scan_dict(scan), status=status.HTTP_201_CREATED)


class ZapScanDetailView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request, pk):
        from .models import ZapScan
        s = ZapScan.objects.filter(pk=pk).first()
        if s is None:
            return Response({"detail": "Scan not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(_zap_scan_dict(s, with_findings=True))


class ZapScanActionView(APIView):
    """cancel a running scan, or retest (run the same scan again and compare with the findings marked fixed)."""

    permission_classes = [IsSuperAdmin]

    def post(self, request, pk, action):
        from . import zapscan
        from .models import ZapScan
        s = ZapScan.objects.filter(pk=pk).first()
        if s is None:
            return Response({"detail": "Scan not found."}, status=status.HTTP_404_NOT_FOUND)
        if action == "cancel":
            if s.status not in ("queued", "running"):
                return Response({"detail": "This scan is not running."}, status=status.HTTP_400_BAD_REQUEST)
            ZapScan.objects.filter(pk=s.pk).update(status="cancelled", stage="Cancelling")
            audit.log(request, "security.zap_cancel", entity_type="zap_scan", entity_id=s.id)
            return Response({"ok": True})
        try:
            new = zapscan.create(request.user, s.target, s.scan_type, s.authenticated, s.openapi_url, request.data.get("authorized") is True, retest_of=s)
        except zapscan.ScanRefused as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        audit.log(request, "security.zap_retest", entity_type="zap_scan", entity_id=new.id, detail={"of": str(s.id)})
        return Response(_zap_scan_dict(new), status=status.HTTP_201_CREATED)


class ZapFindingView(APIView):
    """Track remediation of one alert: open, marked fixed (retest verifies it), or risk accepted (with a reason)."""

    permission_classes = [IsSuperAdmin]

    def patch(self, request, pk):
        from .models import ZapFinding
        f = ZapFinding.objects.filter(pk=pk).first()
        if f is None:
            return Response({"detail": "Alert not found."}, status=status.HTTP_404_NOT_FOUND)
        new = request.data.get("status", f.status)
        if new not in ("open", "fixed", "accepted"):
            return Response({"detail": "Choose open, fixed or accepted. Verified is set by a retest."}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note", f.note))[:1000]
        if new == "accepted" and not note.strip():
            return Response({"detail": "Write why the risk is accepted."}, status=status.HTTP_400_BAD_REQUEST)
        f.status, f.note, f.updated_by = new, note, request.user
        f.save(update_fields=["status", "note", "updated_by", "updated_at"])
        audit.log(request, "security.zap_finding", entity_type="zap_finding", entity_id=f.id, detail={"status": new})
        return Response({"ok": True})


class ZapReportView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request, pk):
        from django.http import HttpResponse
        from . import zapscan
        from .models import ZapScan
        s = ZapScan.objects.filter(pk=pk).first()
        if s is None:
            return Response({"detail": "Scan not found."}, status=status.HTTP_404_NOT_FOUND)
        fmt = request.query_params.get("type", "pdf")
        name = f"zap-scan-{timezone.localtime(s.created_at):%Y%m%d-%H%M}"
        audit.log(request, "security.zap_report", entity_type="zap_scan", entity_id=s.id, detail={"format": fmt})
        if fmt == "json":
            import json
            resp = HttpResponse(json.dumps(zapscan.findings_json(s), indent=2), content_type="application/json")
        elif fmt == "html":
            if not s.html_report:
                return Response({"detail": "ZAP did not produce an HTML report for this scan."}, status=status.HTTP_404_NOT_FOUND)
            resp = HttpResponse(s.html_report, content_type="text/html")
        else:
            fmt = "pdf"
            resp = HttpResponse(zapscan.report_pdf(s, by=request.user.get_full_name() or request.user.email), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{name}.{fmt}"'
        return resp
