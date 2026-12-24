from django.conf import settings
from django.db import models

from .base import UUIDModel
from .fields import EncryptedCharField


class Priority(UUIDModel):
    """Priority with its response / resolution timeline (working days)."""

    name = models.CharField(max_length=40, unique=True)
    rank = models.PositiveSmallIntegerField(default=2, help_text="Higher = more urgent")
    response_days = models.PositiveSmallIntegerField(default=2)
    resolution_days = models.PositiveSmallIntegerField(default=15)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-rank", "name"]
        verbose_name_plural = "priorities"

    def __str__(self):
        return self.name


class Category(UUIDModel):
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)
    default_division = models.ForeignKey("accounts.Division", null=True, blank=True, on_delete=models.PROTECT, related_name="default_categories")
    urban_division = models.ForeignKey("accounts.Division", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                       help_text="Optional: division for urban complaints in this category")
    rural_division = models.ForeignKey("accounts.Division", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                       help_text="Optional: division for rural complaints in this category")
    default_priority = models.ForeignKey(Priority, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    description = models.TextField(max_length=400, blank=True, help_text="Shown to complainants when they point at this category: what it is for. Written by an administrator.")

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class FormQuestion(UUIDModel):
    """A question an Administrator adds to the complaint form of a division (or of one category in it). The answers are stored with
    the complaint (details) under `key`. Questions are switched off, never deleted, so old answers keep their label."""

    class Kind(models.TextChoices):
        TEXT = "text", "Short text"
        TEXTAREA = "textarea", "Long text"
        SELECT = "select", "Dropdown"
        CHECKS = "checks", "Tick boxes"
        YESNO = "yesno", "Yes / No"
        DATE = "date", "Date"

    division = models.ForeignKey("accounts.Division", on_delete=models.PROTECT, related_name="form_questions")
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.PROTECT, related_name="form_questions",
                                 help_text="Empty: the question is asked for every category of the division")
    key = models.CharField(max_length=20, unique=True, editable=False)
    label = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.TEXT)
    options = models.JSONField(default=list, blank=True, help_text="Choices for a dropdown or tick boxes")
    required = models.BooleanField(default=False)
    hint = models.CharField(max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["division__name", "position", "created_at"]

    def save(self, *args, **kwargs):
        if not self.key:
            import uuid
            self.key = "x_" + uuid.uuid4().hex[:10]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.label


class Subcategory(UUIDModel):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="subcategories")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category__name", "name"]
        constraints = [models.UniqueConstraint(fields=["category", "name"], name="uniq_subcategory_per_category")]

    def __str__(self):
        return f"{self.category} / {self.name}"


class Dzongkhag(UUIDModel):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ReceivingChannel(UUIDModel):
    """A way a complaint reaches BICMA (email, phone, letter...). The list an officer picks from when registering a complaint.
    "portal" is the public form itself: it is built in, never offered to officers and cannot be switched off."""

    code = models.SlugField(max_length=20, unique=True, help_text="Stored on each complaint; made from the name, never changed")
    name = models.CharField(max_length=60, unique=True)
    is_active = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Gewog(UUIDModel):
    """A Gewog (block) inside a Dzongkhag: the second level of the location pickers."""

    name = models.CharField(max_length=80)
    dzongkhag = models.ForeignKey(Dzongkhag, on_delete=models.PROTECT, related_name="gewogs")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["dzongkhag", "name"], name="uniq_gewog_per_dzongkhag")]

    def __str__(self):
        return f"{self.name} ({self.dzongkhag.name})"


class SystemConfiguration(UUIDModel):
    key = models.CharField(max_length=80, unique=True)
    value = models.TextField(max_length=5000)
    description = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return self.key

    @classmethod
    def get(cls, key, default=""):
        row = cls.objects.filter(key=key).first()
        return row.value if row else default


class Notification(UUIDModel):
    """In-app notification for an internal user. Email/SMS delivery is a separate (Phase 4) channel."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    message = models.CharField(max_length=300)
    link = models.CharField(max_length=200, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "read_at"])]


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionError("This record set is immutable.")

    def delete(self):
        raise PermissionError("This record set is immutable.")


class AuditLog(UUIDModel):
    """Append-only. Also protected by a database trigger (see migration 0002)."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    actor_email = models.CharField(max_length=254, blank=True)
    action = models.CharField(max_length=80, db_index=True)
    entity_type = models.CharField(max_length=60, blank=True)
    entity_id = models.CharField(max_length=64, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = ImmutableQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["entity_type", "entity_id"])]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Audit records are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Audit records are immutable.")

    @classmethod
    def purge_expired_views(cls, days=1):
        """Delete the routine "uploads.view" notes older than `days` (default one day). Nothing else can be deleted: the database refuses it."""
        import datetime as dt
        from django.utils import timezone
        n, _ = cls._base_manager.filter(action="uploads.view", created_at__lt=timezone.now() - dt.timedelta(days=days)).delete()
        return n


class ProviderType(UUIDModel):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Provider(UUIDModel):
    """Service provider / licensee a complaint can name."""

    name = models.CharField(max_length=150, unique=True)
    provider_type = models.ForeignKey(ProviderType, null=True, blank=True, on_delete=models.PROTECT, related_name="providers")
    licence_number = models.CharField(max_length=60, blank=True)
    contact_email = models.EmailField(blank=True)
    dzongkhags = models.ManyToManyField("Dzongkhag", blank=True, related_name="providers", help_text="Dzongkhags the provider serves; none means everywhere")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Outcome(UUIDModel):
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ClosureReason(UUIDModel):
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ContentLanguage(UUIDModel):
    """Master data > Languages: the choices for "Language of the content" on media content complaints."""
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class NotificationLog(UUIDModel):
    """Every email sent for a case: date, recipient, subject, content, delivery status."""

    complaint = models.ForeignKey("complaints.Complaint", on_delete=models.CASCADE, related_name="notification_log")
    event = models.CharField(max_length=40)
    recipient = models.CharField(max_length=254)
    subject = models.CharField(max_length=300)
    body = models.TextField()
    status = models.CharField(max_length=10, default="pending")  # pending | sent | failed
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class ApiLog(UUIDModel):
    """Every call this system makes to an external API (DCRC citizen details, ZESt). Inbound requests are not logged.
    No request or response bodies, no query values and no tokens are stored."""

    direction = models.CharField(max_length=3, default="out")
    service = models.CharField(max_length=10, blank=True, db_index=True, help_text="dcrc | zest")
    method = models.CharField(max_length=8)
    path = models.CharField(max_length=300)
    status = models.PositiveSmallIntegerField(default=0)  # 0 = no response (network error)
    duration_ms = models.PositiveIntegerField(default=0)
    user_email = models.CharField(max_length=254, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["direction", "created_at"]), models.Index(fields=["status"])]


class EmailLog(UUIDModel):
    """Every email the system tried to send through SMTP. The message body is not kept (reset links are secrets)."""

    kind = models.CharField(max_length=40)
    recipient = models.CharField(max_length=254)
    subject = models.CharField(max_length=300)
    status = models.CharField(max_length=10)  # sent | failed
    error = models.CharField(max_length=300, blank=True)
    reference = EncryptedCharField(max_length=40, blank=True, purpose="ref", help_text="Complaint reference, when the email is about a case")
    notification = models.ForeignKey("core.NotificationLog", null=True, blank=True, on_delete=models.SET_NULL, related_name="log_entries",
                                     help_text="The case email this attempt belongs to. Only these can be resent (other emails hold one-time codes)")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class SmsLog(UUIDModel):
    """Every SMS the system tried to send. SMS is a later phase, so this stays empty until a gateway is connected."""

    kind = models.CharField(max_length=40)
    recipient = models.CharField(max_length=30)
    message = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10)  # sent | failed
    error = models.CharField(max_length=300, blank=True)
    reference = EncryptedCharField(max_length=40, blank=True, purpose="ref")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class ApiHealthCheck(UUIDModel):
    """One reachability check of an external API, used for the up/down graph."""

    service = models.CharField(max_length=10, db_index=True)
    ok = models.BooleanField()
    status = models.PositiveSmallIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-checked_at"]
        indexes = [models.Index(fields=["service", "checked_at"])]


class NdiVerification(models.Model):
    """One Bhutan NDI proof request used for staff sign-in. The NDI webhook fills in the
    disclosed attributes; a row signs a user in at most once."""

    thread_id = models.CharField(primary_key=True, max_length=64)  # proofRequestThreadId
    status = models.CharField(max_length=10, default="pending")  # pending | verified | failed
    deep_link_url = models.TextField(blank=True)
    proof_url = models.TextField(blank=True)
    cid = EncryptedCharField(max_length=64, blank=True, purpose="cid", help_text="The Employee ID (EID) disclosed in the wallet")
    birth_date = EncryptedCharField(max_length=10, blank=True, default="", purpose="dob", help_text="Disclosed Date of Birth, as YYYY-MM-DD")
    appointment_date = EncryptedCharField(max_length=10, blank=True, default="", purpose="doa", help_text="Disclosed Date of Appointment, as YYYY-MM-DD")
    full_name = models.CharField(max_length=200, blank=True)
    holder_did = models.CharField(max_length=200, blank=True)
    consumed = models.BooleanField(default=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class ZapScan(UUIDModel):
    """One OWASP ZAP scan started from Settings > Security scan. ZAP does the scanning; this records what was asked and what it found."""

    TYPES = [("baseline", "Baseline (passive)"), ("openapi", "API (OpenAPI)"), ("active", "Active (staging only)")]
    STATUSES = [("queued", "Queued"), ("running", "Running"), ("completed", "Completed"), ("failed", "Failed"), ("cancelled", "Cancelled")]

    target = models.CharField(max_length=500)
    scan_type = models.CharField(max_length=12, choices=TYPES, default="baseline")
    authenticated = models.BooleanField(default=False)
    openapi_url = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="queued", db_index=True)
    stage = models.CharField(max_length=120, blank=True)
    progress = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    counts = models.JSONField(default=dict, blank=True)
    html_report = models.TextField(blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    retest_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="retests")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class ZapFinding(UUIDModel):
    """One alert from a ZAP scan, with the remediation status the team tracks. A retest closes (verified) or reopens it."""

    STATUSES = [("open", "Open"), ("fixed", "Marked fixed: retest to verify"), ("verified", "Verified fixed"), ("accepted", "Risk accepted")]

    scan = models.ForeignKey(ZapScan, on_delete=models.CASCADE, related_name="findings")
    fingerprint = models.CharField(max_length=40, db_index=True)
    alert = models.CharField(max_length=300)
    risk = models.CharField(max_length=15, db_index=True)
    confidence = models.CharField(max_length=15, blank=True)
    url = models.CharField(max_length=1000, blank=True)
    method = models.CharField(max_length=10, blank=True)
    param = models.CharField(max_length=200, blank=True)
    evidence = models.TextField(blank=True)
    description = models.TextField(blank=True)
    solution = models.TextField(blank=True)
    reference = models.TextField(blank=True)
    cwe = models.CharField(max_length=10, blank=True)
    plugin_id = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="open", db_index=True)
    note = models.TextField(blank=True)
    reopened = models.BooleanField(default=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scan", "-updated_at"]


class UsageCounter(models.Model):
    """One rate-limit or one-time-use counter. See core/quota.py."""
    key = models.CharField(max_length=100, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
