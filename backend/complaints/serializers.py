import re

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from accounts.models import Division, Role
from core import formspecs
from core.models import Gewog, Category, Dzongkhag, Outcome, Priority, Provider, ProviderType, Subcategory

# Bhutan's bounding box: the geo-coordinate of an issue must fall inside it
BHUTAN_LAT = (26.69, 28.33)
BHUTAN_LNG = (88.74, 92.13)

from .models import Attachment, CaseMessage, Complaint, StatusHistory

CREATE_FIELDS = [
    "complainant_type", "complainant_name", "cid", "phone", "email", "confidential", "dzongkhag", "locality", "area_type",
    "preferred_contact", "on_behalf", "affected_name", "affected_relationship", "affected_contact",
    "category", "division", "subcategory", "subject", "description", "incident_date", "incident_time",
    "platform", "provider", "provider_type", "already_complained", "provider_reference", "medium_of_publication",
    "remedy_sought", "website_or_social", "additional_info", "declaration_accepted", "date_received",
    "concerned_frequency", "geo_latitude", "geo_longitude", "publication_date", "publication_url", "nature_of_complaint",
    "agency_name", "present_address", "complaining_for", "other_party_name", "authorised_to_act", "details",
    "gewog", "location_detail", "issue_dzongkhag", "issue_gewog", "issue_location_detail",
]
PHONE_RE = re.compile(r"^(\+975)?\d{8}$")
CID_RE = re.compile(r"^\d{11}$")


class ComplaintCreateSerializer(serializers.ModelSerializer):
    category = serializers.PrimaryKeyRelatedField(queryset=Category.objects.filter(is_active=True), required=False, allow_null=True)
    division = serializers.PrimaryKeyRelatedField(queryset=Division.objects.filter(is_active=True), required=False, allow_null=True)
    subcategory = serializers.PrimaryKeyRelatedField(queryset=Subcategory.objects.filter(is_active=True), required=False, allow_null=True)
    provider = serializers.PrimaryKeyRelatedField(queryset=Provider.objects.filter(is_active=True), required=False, allow_null=True)
    provider_type = serializers.PrimaryKeyRelatedField(queryset=ProviderType.objects.filter(is_active=True), required=False, allow_null=True)
    dzongkhag = serializers.PrimaryKeyRelatedField(queryset=Dzongkhag.objects.filter(is_active=True), required=False, allow_null=True)
    gewog = serializers.PrimaryKeyRelatedField(queryset=Gewog.objects.filter(is_active=True), required=False, allow_null=True)
    issue_dzongkhag = serializers.PrimaryKeyRelatedField(queryset=Dzongkhag.objects.filter(is_active=True), required=False, allow_null=True)
    issue_gewog = serializers.PrimaryKeyRelatedField(queryset=Gewog.objects.filter(is_active=True), required=False, allow_null=True)
    confirm_duplicate = serializers.BooleanField(required=False, default=False, write_only=True)

    class Meta:
        model = Complaint
        fields = CREATE_FIELDS + ["confirm_duplicate"]
        extra_kwargs = {"complainant_name": {"required": False, "allow_blank": True},
                        "subject": {"required": False, "allow_blank": True},
                        "description": {"required": False, "allow_blank": True, "max_length": 10000}}

    def validate_incident_date(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("The incident date cannot be in the future.")
        return value

    def validate_publication_date(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("The date of publication cannot be in the future.")
        return value

    def validate_phone(self, value):
        value = (value or "").strip()
        if value and not PHONE_RE.match(value):
            raise serializers.ValidationError("Enter a valid Bhutan phone number (8 digits).")
        return value

    def validate_cid(self, value):
        return (value or "").strip()

    def validate(self, attrs):
        offline = self.context.get("offline", False)
        draft = self.context.get("draft", False)
        if draft:
            return self._tidy(attrs)
        errors = {}
        det = attrs.get("details")
        if isinstance(det, dict) and det.get("timeline") is not None and (not isinstance(det["timeline"], str) or len(det["timeline"]) > 200):
            errors["details.timeline"] = "Enter at most 200 characters."
        day, at = attrs.get("incident_date"), attrs.get("incident_time")
        if at and not day:
            errors["incident_date"] = "Enter the date as well as the time."
        elif day and at and day == timezone.localdate() and at > timezone.localtime().time().replace(tzinfo=None):
            errors["incident_time"] = "The incident time cannot be in the future."

        def need(field, msg="This field is required."):
            if not attrs.get(field):
                errors[field] = msg

        for field, (lo, hi), what in (("geo_latitude", BHUTAN_LAT, "latitude"), ("geo_longitude", BHUTAN_LNG, "longitude")):
            if attrs.get(field) is not None and not lo <= attrs[field] <= hi:
                errors[field] = f"The {what} is outside Bhutan. Pick a place inside Bhutan."

        cat = attrs.get("category")
        spec = formspecs.spec_for(cat)
        if spec:
            ident = spec["identity"]
            if spec["description"] and spec["description"]["required"]:
                need("description")
            if attrs.get("cid") and not CID_RE.match(attrs["cid"]):
                errors["cid"] = "The CID must be 11 digits."
            if not offline:
                need("phone", "Enter your contact number.")
                if not attrs.get("declaration_accepted"):
                    errors["declaration_accepted"] = "You must accept the declaration."
            if ident["location"]:
                need("dzongkhag", "Select a Dzongkhag.")
                need("gewog", "Select a Gewog.")
            if spec["geo"]:  # the issue's own location: Dzongkhag and Gewog, and (on the public portal) a pin placed by hand on the map
                need("issue_dzongkhag", "Select the Dzongkhag where the issue is.")
                need("issue_gewog", "Select the Gewog where the issue is.")
                if not offline and (attrs.get("geo_latitude") is None or attrs.get("geo_longitude") is None):
                    errors["geo_latitude"] = "Click the place of the issue on the map."
            if ident["present_address"]:
                need("present_address", "Enter the present address.")
            if ident["complaining_for"]:
                allowed = [c for c, _ in ident["complaining_for"]]
                who = attrs.get("complaining_for") or "self"
                if who not in allowed:
                    errors["complaining_for"] = "Choose who the complaint is for."
                elif who != "self":
                    need("other_party_name", "Enter the name of the other concerned party.")
                    if spec["division"] == "mcd":  # media complaints for another person or organisation: who they are, and the authority to act
                        need("affected_relationship", "Enter your relationship or designation.")
                        if attrs.get("authorised_to_act") not in ("yes", "no"):
                            errors["authorised_to_act"] = "Say whether you are authorised to submit this complaint on their behalf."
            errors.update(formspecs.validate(spec, attrs.get("details"), self.context.get("present_slots", set())))
        else:
            cat = attrs.get("category")
            division_name = cat.default_division.name.lower() if cat and cat.default_division_id else ""
            media = division_name.startswith("media")
            iid = division_name.startswith("infocomm")
            ctype = attrs.get("complainant_type", "individual")
            individual = ctype == "individual"
            for f in ("description", "category"):
                need(f)
            if ctype == "agency":
                need("agency_name", "Enter the agency name.")
            else:
                if attrs.get("cid"):
                    if individual and not CID_RE.match(attrs["cid"]):
                        errors["cid"] = "The CID must be 11 digits."
                    elif not individual and len(attrs["cid"]) > 20:
                        errors["cid"] = "Enter at most 20 characters."
            if not offline:
                need("phone", "Enter your contact number.")
                if not attrs.get("declaration_accepted"):
                    errors["declaration_accepted"] = "You must accept the declaration."
            if media:
                need("subject", "Enter the title of the post, article or video.")
                need("medium_of_publication", "Enter the medium of publication.")
                need("publication_date", "Enter the date of publication.")
                need("nature_of_complaint", "Select at least one nature of complaint.")
                need("remedy_sought", "Select at least one remedy sought.")
            else:
                need("dzongkhag", "Select a Dzongkhag.")
                if iid and not (attrs.get("provider") or attrs.get("platform")):
                    errors["provider"] = "Select the service provider, or choose Other / Not listed and type its name."
            if attrs.get("already_complained") and not attrs.get("provider_reference"):
                errors["provider_reference"] = "Enter the provider's reference number."
        for gew, dz, label in (("gewog", "dzongkhag", "Gewog"), ("issue_gewog", "issue_dzongkhag", "Gewog")):
            if attrs.get(gew) and attrs.get(dz) and attrs[gew].dzongkhag_id != attrs[dz].pk:
                errors[gew] = f"This {label} is not in the selected Dzongkhag."
        errors.update(formspecs.validate_custom(attrs.get("category"), attrs.get("details")))  # questions added in the form builder
        if errors:
            raise serializers.ValidationError(errors)
        return self._tidy(attrs)

    def _tidy(self, attrs):
        spec, det = formspecs.spec_for(attrs.get("category")), attrs.get("details") or {}
        if spec and isinstance(det, dict):
            for f in spec["fields"]:
                if f["type"] == "provider" and det.get(f["key"]) and not attrs.get("platform") and not attrs.get("provider"):
                    attrs["platform"] = str(det[f["key"]])[:150]
        if not attrs.get("subject"):
            first = next((str(v) for v in det.values() if isinstance(v, str) and v.strip()), "") if isinstance(det, dict) else ""
            cat, desc = attrs.get("category"), ((attrs.get("description") or first) or "").strip().replace("\n", " ")
            attrs["subject"] = ((f"{cat.name}: " if cat else "") + desc)[:200]
        sub = attrs.get("subcategory")
        if sub and (not attrs.get("category") or sub.category_id != attrs["category"].pk):
            raise serializers.ValidationError({"subcategory": "Subcategory does not belong to the selected category."})
        prov = attrs.get("provider")
        if prov:
            attrs["platform"] = attrs.get("platform") or prov.name
            if prov.provider_type_id and not attrs.get("provider_type"):
                attrs["provider_type"] = prov.provider_type
        if not attrs.get("already_complained"):
            attrs["provider_reference"] = ""
        if attrs.get("on_behalf"):
            for f in ("affected_name", "affected_relationship"):
                if not attrs.get(f) and not self.context.get("draft"):
                    raise serializers.ValidationError({f: "Required when submitting on behalf of another person."})
        else:
            # a media complaint made for another person or organisation keeps who they are to the complainant and how to reach them
            represented = bool(spec and spec["identity"]["complaining_for"] and spec["division"] == "mcd"
                               and (attrs.get("complaining_for") or "self") != "self")
            for f in ("affected_name", "affected_relationship", "affected_contact"):
                if not (represented and f != "affected_name"):
                    attrs[f] = ""
            if not represented:
                attrs["authorised_to_act"] = ""
        return attrs


class StatusHistorySerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = StatusHistory
        fields = ["previous_status", "new_status", "actor", "reason", "created_at"]

    def get_actor(self, obj):
        return (obj.actor.get_full_name() or obj.actor.email) if obj.actor else None


class AttachmentSerializer(serializers.ModelSerializer):
    slot_label = serializers.SerializerMethodField()

    def get_slot_label(self, obj):
        return formspecs.slot_label(formspecs.spec_for(obj.complaint.category), obj.slot) if obj.slot else ""

    class Meta:
        model = Attachment
        fields = ["id", "original_name", "size", "content_type", "visibility", "slot", "slot_label", "created_at"]


class MessageSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    attachments = AttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = CaseMessage
        fields = ["id", "visibility", "kind", "body", "author_name", "created_at", "attachments"]

    def get_author_name(self, obj):
        if obj.author is None:
            return "Complainant"
        return obj.author.get_full_name() or obj.author.email


class ComplaintListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True, default="Uncategorized")
    division_name = serializers.CharField(source="division.name", read_only=True, default=None)
    assigned_to_name = serializers.SerializerMethodField()
    dzongkhag_name = serializers.CharField(source="dzongkhag.name", read_only=True, default=None)
    provider_name = serializers.SerializerMethodField()
    priority_name = serializers.CharField(source="priority.name", read_only=True, default=None)
    internal_status_display = serializers.CharField(source="get_internal_status_display", read_only=True)
    public_status = serializers.CharField(read_only=True)
    sla_state = serializers.CharField(read_only=True)
    complainant_name = serializers.SerializerMethodField()
    can_assign = serializers.SerializerMethodField()
    can_refer = serializers.SerializerMethodField()
    awaiting = serializers.SerializerMethodField()
    resolved_by = serializers.SerializerMethodField()
    viewed = serializers.BooleanField(read_only=True, default=True)  # has the signed-in person opened it (set by the list view)

    class Meta:
        model = Complaint
        fields = [
            "id", "reference", "subject", "channel", "viewed", "category", "category_name", "division", "division_name",
            "assigned_to", "assigned_to_name", "internal_status", "internal_status_display", "public_status",
            "complainant_name", "dzongkhag", "dzongkhag_name", "provider_name", "priority", "priority_name",
            "resolution_due_at", "sla_state", "confidential", "created_at", "resolved_at", "closed_at", "can_assign", "can_refer", "awaiting", "resolved_by",
        ]

    def _actions(self, obj):
        """What this user may do to this row (the role's permissions are looked up once per request)."""
        from accounts.perms import role_perms
        from .workflow import allowed_actions
        request = self.context.get("request")
        if request is None or not request.user.is_authenticated:
            return {}
        cache = self.context.setdefault("_role_perms", {})
        if request.user.role not in cache:
            cache[request.user.role] = role_perms(request.user.role)
        return allowed_actions(request.user, obj, cache[request.user.role])

    def get_resolved_by(self, obj):
        """Who resolved (or closed) a finished case: the person behind the latest Resolved / Closed step."""
        from .models import InternalStatus as S, StatusHistory
        if obj.internal_status not in (S.RESOLVED, S.CLOSED):
            return None
        h = (StatusHistory.objects.filter(complaint=obj, new_status__in=[S.RESOLVED, S.CLOSED]).select_related("actor")
             .order_by("-created_at").first())
        if not h or not h.actor:
            return None
        return {"name": h.actor.get_full_name() or h.actor.email, "action": "Resolved" if h.new_status == S.RESOLVED else "Closed"}

    def get_awaiting(self, obj):
        """Who has to approve this case next, by name (looked up once per division per request)."""
        from accounts.models import Role, User, roles_with_base
        from .models import InternalStatus as S
        if obj.internal_status in (S.SUBMITTED, S.MANAGEMENT_REJECTED):
            role, key, base = "Division Head", ("head", obj.division_id), Role.FOCAL
        elif obj.internal_status == S.PENDING_APPROVAL:
            role, key, base = "Supervisor", ("sup", None), Role.SUPERVISOR
        else:
            return None
        cache = self.context.setdefault("_awaiting", {})
        if key not in cache:
            qs = User.objects.filter(role__in=roles_with_base(base), is_active=True)
            if base == Role.FOCAL:
                qs = qs.filter(division_id=obj.division_id)
            cache[key] = [u.get_full_name() or u.email for u in qs.order_by("first_name")]
        return {"role": role, "names": cache[key], "returned": obj.internal_status == S.MANAGEMENT_REJECTED}

    def get_can_assign(self, obj):
        return bool(self._actions(obj).get("assign"))

    def get_can_refer(self, obj):
        return bool(self._actions(obj).get("refer"))

    def get_assigned_to_name(self, obj):
        return (obj.assigned_to.get_full_name() or obj.assigned_to.email) if obj.assigned_to else None

    def get_provider_name(self, obj):
        return obj.provider.name if obj.provider_id else obj.platform

    def _identity_visible(self, obj):
        user = self.context["request"].user if self.context.get("request") else None
        return can_see_identity(user, obj)

    def get_complainant_name(self, obj):
        return obj.complainant_name if self._identity_visible(obj) else "Confidential"


def can_see_identity(user, complaint):
    """Confidential identity is limited to Administrators, the case's Division Head and its assigned/registering officer."""
    if not complaint.confidential:
        return True
    if user is None or not user.is_authenticated:
        return False
    if user.base_role == Role.SUPER_ADMIN:
        return True
    if user.base_role == Role.FOCAL:
        return complaint.division_id == user.division_id
    if user.base_role == Role.INVESTIGATOR:
        return complaint.assigned_to_id == user.pk or complaint.registered_by_id == user.pk or complaint.joined_officers.filter(pk=user.pk).exists()
    return False


class ComplaintDetailSerializer(ComplaintListSerializer):
    joined_officers = serializers.SerializerMethodField()

    def get_joined_officers(self, obj):
        return [{"id": str(u.pk), "name": u.get_full_name() or u.email} for u in obj.joined_officers.all()]

    subcategory_name = serializers.CharField(source="subcategory.name", read_only=True, default=None)
    provider_type_name = serializers.CharField(source="provider_type.name", read_only=True, default=None)
    outcome_name = serializers.CharField(source="outcome.name", read_only=True, default=None)
    suggested_division_name = serializers.CharField(source="suggested_division.name", read_only=True, default=None)
    gewog_name = serializers.CharField(source="gewog.name", read_only=True, default=None)
    issue_dzongkhag_name = serializers.CharField(source="issue_dzongkhag.name", read_only=True, default=None)
    issue_gewog_name = serializers.CharField(source="issue_gewog.name", read_only=True, default=None)
    registered_by_name = serializers.SerializerMethodField()
    status_history = StatusHistorySerializer(many=True, read_only=True)
    messages = serializers.SerializerMethodField()
    follow_ups = serializers.SerializerMethodField()
    provider_contact_email = serializers.SerializerMethodField()
    attachments = AttachmentSerializer(many=True, read_only=True)
    notifications = serializers.SerializerMethodField()
    related = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()
    paused = serializers.SerializerMethodField()
    details_display = serializers.SerializerMethodField()
    form_division = serializers.SerializerMethodField()

    class Meta(ComplaintListSerializer.Meta):
        fields = ComplaintListSerializer.Meta.fields + [
            "complainant_type", "cid", "phone", "email", "locality", "area_type", "preferred_contact", "on_behalf",
            "affected_name", "affected_relationship", "affected_contact", "subcategory", "subcategory_name",
            "description", "incident_date", "incident_time", "platform", "provider", "provider_type", "provider_type_name",
            "already_complained", "provider_reference", "medium_of_publication", "remedy_sought", "website_or_social",
            "additional_info", "declaration_accepted", "date_received", "suggested_division", "suggested_division_name",
            "concerned_frequency", "geo_latitude", "geo_longitude", "publication_date", "publication_url", "nature_of_complaint",
            "authority_referred_to", "referral_date", "agency_name", "present_address", "complaining_for", "other_party_name", "authorised_to_act",
            "gewog", "gewog_name", "location_detail", "issue_dzongkhag", "issue_dzongkhag_name", "issue_gewog", "issue_gewog_name", "issue_location_detail",
            "details", "details_display", "form_division", "confidential_case", "response_due_at", "first_response_at", "resolved_at", "closed_at",
            "investigation_findings", "action_taken", "recommendation", "outcome", "outcome_name", "closure_reason",
            "registered_by_name", "updated_at", "version", "paused", "status_history", "messages", "follow_ups", "provider_contact_email", "attachments",
            "notifications", "related", "permissions", "joined_officers",
        ]

    def to_representation(self, obj):
        data = super().to_representation(obj)
        if not self._identity_visible(obj):
            for f in ("cid", "phone", "email", "affected_name", "affected_relationship", "affected_contact"):
                data[f] = ""
        return data

    def get_details_display(self, obj):
        spec = formspecs.spec_for(obj.category)
        out = (formspecs.label_details(spec, obj.details) if spec else []) + formspecs.label_custom(obj.category, obj.details)
        timeline = str((obj.details or {}).get("timeline") or "").strip() if isinstance(obj.details, dict) else ""
        if timeline:  # asked on every division's form: how long the problem has been occurring
            out.append({"label": "Timeline", "value": timeline})
        return out

    def get_form_division(self, obj):
        spec = formspecs.spec_for(obj.category)
        return spec["division"] if spec else ""

    def get_registered_by_name(self, obj):
        return (obj.registered_by.get_full_name() or obj.registered_by.email) if obj.registered_by else None

    def get_paused(self, obj):
        return obj.paused_at is not None

    def get_messages(self, obj):
        return MessageSerializer(obj.messages.select_related("author").prefetch_related("attachments"), many=True).data

    def get_provider_contact_email(self, obj):
        return obj.provider.contact_email if obj.provider_id else ""

    def get_follow_ups(self, obj):
        return [{"id": str(f.pk), "body": f.body, "created_at": f.created_at,
                 "files": [{"id": str(x.pk), "original_name": x.original_name, "size": x.size} for x in f.files.all()]}
                for f in obj.follow_ups.prefetch_related("files")[:100]]

    def get_notifications(self, obj):
        return [
            {"id": n.id, "event": n.event, "recipient": n.recipient if self._identity_visible(obj) else "(confidential)",
             "subject": n.subject, "status": n.status, "created_at": n.created_at}
            for n in obj.notification_log.all()[:50]
        ]

    def get_related(self, obj):
        from .services import recurring_for
        return [{"id": c.id, "reference": c.reference, "subject": c.subject, "status": c.get_internal_status_display(), "created_at": c.created_at}
                for c in recurring_for(obj).order_by("-created_at")[:10]]

    def get_permissions(self, obj):
        from .workflow import allowed_actions
        return allowed_actions(self.context["request"].user, obj)


class PublicTrackSerializer(serializers.ModelSerializer):
    """Reference-only view: status and dates. Messages are returned only after the complainant also proves
    contact details (see PublicTrackView)."""

    public_status = serializers.CharField(read_only=True)
    public_status_display = serializers.SerializerMethodField()

    class Meta:
        model = Complaint
        fields = ["reference", "public_status", "public_status_display", "created_at", "updated_at"]

    def get_public_status_display(self, obj):
        from .models import PublicStatus
        return PublicStatus(obj.public_status).label


# ------------------------------------------------------------- file validation
MAGIC = {
    "pdf": (b"%PDF",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG",),
    "docx": (b"PK\x03\x04",), "xlsx": (b"PK\x03\x04",), "pptx": (b"PK\x03\x04",), "doc": (b"\xd0\xcf\x11\xe0",), "xls": (b"\xd0\xcf\x11\xe0",), "ppt": (b"\xd0\xcf\x11\xe0",),
}


def validate_uploads(files):
    """Type, size and count limits (configurable in settings). Returns unsaved Attachment objects."""
    from core.limits import get_limits, human
    limits = get_limits()
    max_files = limits["upload_max_files"]
    max_bytes = limits["upload_max_kb"] * 1024
    allowed = set(limits["allowed_extensions"])
    if len(files) > max_files:
        raise serializers.ValidationError({"files": [f"Attach at most {max_files} files."]})
    out = []
    for f in files:
        ext = f.name.rsplit(".", 1)[-1].lower() if "." in f.name else ""
        if ext not in allowed:
            raise serializers.ValidationError({"files": [f"{f.name}: this file type is not allowed. Accepted: {', '.join(sorted(allowed))}."]})
        if f.size > max_bytes:
            raise serializers.ValidationError({"files": [f"{f.name}: larger than {human(limits['upload_max_kb'])}."]})
        head = f.read(8)
        f.seek(0)
        if ext in MAGIC and not any(head.startswith(m) for m in MAGIC[ext]):
            raise serializers.ValidationError({"files": [f"{f.name}: the content does not match its file type."]})
        from core import filescan
        try:
            filescan.scan(f, ext)
        except filescan.Unsafe as why:
            import logging
            logging.getLogger("security").warning("Upload refused (%s): %s", f.name[:80], why)
            raise serializers.ValidationError({"files": [f"{f.name}: this file was blocked because {why}. Please upload a clean copy."]})
        out.append(Attachment(file=f, original_name=f.name[:255], size=f.size, content_type=(f.content_type or "")[:100]))
    return out
