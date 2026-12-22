import logging
import secrets
from datetime import timedelta
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from core.email import send_mail
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from rest_framework import serializers
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.cache import cache
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status, viewsets, mixins
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, logs

from .authentication import CsrfOnlyAuthentication
from .models import Division, User
from .permissions import IsSuperAdmin
from .models import Role, RoleDef, RolePermission, roles_with_base
from . import perms as perm_mod
from .serializers import (
    DivisionAdminSerializer, DivisionSerializer, FocalRegistrationSerializer, ProfileSerializer, UserSerializer, UserWriteSerializer,
)

MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60


def _with_perms(data, user):
    return {**data, "permissions": sorted(perm_mod.role_perms(user.role))}


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrfToken": get_token(request)})


class LoginView(APIView):
    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        password = str(request.data.get("password", ""))
        key = f"login_fail:{email}"
        if cache.get(key, 0) >= MAX_FAILURES:
            audit.log(request, "auth.login_locked", detail={"email": email[:254]})
            return Response({"detail": f"Too many failed attempts. This account is locked for {LOCKOUT_SECONDS // 60} minutes. Try again later."}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        user = authenticate(request, username=email, password=password)
        if user is None or not user.is_active:
            fails = cache.get(key, 0) + 1
            cache.set(key, fails, LOCKOUT_SECONDS)
            audit.log(request, "auth.login_failed", detail={"email": email[:254]})
            left = MAX_FAILURES - fails
            more = (f" {left} attempt{'s' if left != 1 else ''} left before the account is locked for {LOCKOUT_SECONDS // 60} minutes."
                    if left > 0 else f" The account is now locked for {LOCKOUT_SECONDS // 60} minutes.")
            return Response({"detail": "Invalid email or password." + more}, status=status.HTTP_400_BAD_REQUEST)
        cache.delete(key)
        login(request, user)
        request.session.set_expiry(settings.REMEMBER_ME_AGE if request.data.get("remember_me") is True else 0)
        audit.log(request, "auth.login", actor=user)
        return Response(_with_perms(UserSerializer(user).data, user))


class GoogleConfigView(APIView):
    """Public: is Sign in with Google turned on?"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        from . import google
        return Response({"enabled": google.enabled()})


class GoogleStartView(APIView):
    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def post(self, request):
        from . import google
        redirect_uri = str(request.data.get("redirect_uri", ""))
        if not google.enabled():
            return Response({"detail": "Sign in with Google is not turned on."}, status=status.HTTP_400_BAD_REQUEST)
        if not google.allowed_redirect(redirect_uri, request):
            return Response({"detail": "Unexpected sign-in address."}, status=status.HTTP_400_BAD_REQUEST)
        request.session["google_remember_me"] = request.data.get("remember_me") is True
        return Response({"url": google.start_url(request, redirect_uri)})


class GoogleCallbackView(APIView):
    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def post(self, request):
        from . import google
        try:
            email = google.email_for_code(request, str(request.data.get("code", "")), str(request.data.get("state", "")))
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user is None:
            audit.log(request, "auth.login_failed", detail={"method": "google", "email": email[:254], "reason": "no active account for this email"})
            return Response({"detail": f"No active BICMA account uses {email}. Ask your Administrator to add it."}, status=status.HTTP_400_BAD_REQUEST)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session.set_expiry(settings.REMEMBER_ME_AGE if request.session.pop("google_remember_me", False) else 0)
        audit.log(request, "auth.login", actor=user, detail={"method": "google"})
        return Response(_with_perms(UserSerializer(user).data, user))


class GoogleAdminView(APIView):
    """Administrator: type the Google Client ID and secret in Settings."""

    permission_classes = [IsSuperAdmin]

    def get(self, request):
        from . import google
        return Response(google.public())

    def post(self, request):
        from . import google
        google.save(str(request.data.get("client_id", "")), str(request.data.get("client_secret", "")))
        audit.log(request, "security.google_login_config", entity_type="settings", entity_id="google_login")
        return Response(google.public())


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField(max_length=128)
    token = serializers.CharField(max_length=256)
    new_password = serializers.CharField(min_length=10, max_length=128, trim_whitespace=False)


OTP_MINUTES = 10
OTP_MAX_TRIES = 5


class PasswordResetRequestView(APIView):
    """Forgot password, step 1: email a 6-digit one-time code. The answer is the same whether or not the account exists."""

    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "pw_reset"

    def post(self, request):
        ser = PasswordResetRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        email = ser.validated_data["email"].strip().lower()
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user and user.has_usable_password():
            code = f"{secrets.randbelow(10 ** 6):06d}"
            from django.contrib.auth.hashers import make_password
            from .models import PasswordResetCode
            PasswordResetCode.objects.update_or_create(user=user, defaults={
                "code_hash": make_password(code), "expires_at": timezone.now() + timedelta(minutes=OTP_MINUTES), "attempts": 0})
            subject = "Your BICMA password reset code"
            try:
                send_mail(subject,
                          f"Your BICMA password reset code is:\n\n    {code}\n\nIt expires in {OTP_MINUTES} minutes and can be used once. "
                          "Never share it with anyone. If you did not request this, you can ignore this email.",
                          settings.DEFAULT_FROM_EMAIL, [user.email], verification_code=code)
                logs.email("password_reset", user.email, subject, True)
            except Exception as exc:
                logging.getLogger(__name__).exception("Password reset email delivery failed")
                logs.email("password_reset", user.email, subject, False, str(exc))
        return Response({"detail": "If an active account exists for this email, a 6-digit code has been sent. Check your inbox and spam folder. It is valid for 10 minutes."})


class PasswordResetOtpConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    code = serializers.RegexField(r"^\d{6}$", error_messages={"invalid": "Enter the 6-digit code."})
    new_password = serializers.CharField(min_length=10, max_length=128, trim_whitespace=False)


class PasswordResetOtpConfirmView(APIView):
    """Forgot password, step 2: the emailed code plus a new password."""

    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "pw_reset_verify"  # typing the code has its own limit; each code also dies after 5 wrong tries

    def post(self, request):
        ser = PasswordResetOtpConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        bad = Response({"detail": "That code is incorrect or has expired. Request a new code."}, status=status.HTTP_400_BAD_REQUEST)
        from django.contrib.auth.hashers import check_password
        from .models import PasswordResetCode
        with transaction.atomic():
            user = User.objects.filter(email__iexact=data["email"].strip().lower(), is_active=True).first()
            row = PasswordResetCode.objects.select_for_update().filter(user=user).first() if user else None
            if row is None or row.expires_at < timezone.now():
                if row is not None:
                    row.delete()
                return bad
            if not check_password(data["code"], row.code_hash):
                row.attempts += 1
                if row.attempts >= OTP_MAX_TRIES:
                    row.delete()  # too many wrong guesses: this code is dead
                else:
                    row.save(update_fields=["attempts"])
                audit.log(request, "auth.password_reset_code_failed", detail={"email": user.email[:254]})
                return bad
            try:
                validate_password(data["new_password"], user)
            except DjangoValidationError as exc:
                return Response({"new_password": list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
            user.set_password(data["new_password"])
            user.save(update_fields=["password"])
            row.delete()  # one use only
            cache.delete(f"login_fail:{user.email}")
            audit.log(request, "auth.password_reset", actor=user, detail={"method": "otp"})
        return Response({"detail": "Password reset successfully. Sign in with your new password."})


class PasswordResetConfirmView(APIView):
    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "pw_reset"

    def post(self, request):
        ser = PasswordResetConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        invalid = {"detail": "This reset link is invalid or has expired. Request a new link."}
        try:
            uid = urlsafe_base64_decode(data["uid"]).decode()
            with transaction.atomic():
                user = User.objects.select_for_update().get(pk=uid, is_active=True)
                if not user.has_usable_password() or not default_token_generator.check_token(user, data["token"]):
                    return Response(invalid, status=status.HTTP_400_BAD_REQUEST)
                try:
                    validate_password(data["new_password"], user)
                except DjangoValidationError as exc:
                    return Response({"new_password": list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
                user.set_password(data["new_password"])
                user.save(update_fields=["password"])
                cache.delete(f"login_fail:{user.email}")
                audit.log(request, "auth.password_reset", actor=user)
        except (User.DoesNotExist, ValueError, TypeError, OverflowError, UnicodeDecodeError, DjangoValidationError):
            return Response(invalid, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": "Password reset successfully. Sign in with your new password."})


class LogoutView(APIView):
    def post(self, request):
        audit.log(request, "auth.logout")
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(_with_perms(UserSerializer(request.user).data, request.user))

    def patch(self, request):
        ser = ProfileSerializer(request.user, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        audit.log(request, "profile.update", entity_type="user", entity_id=request.user.pk, detail={"fields": sorted(ser.validated_data)})
        return Response(UserSerializer(request.user).data)


class ChangePasswordView(APIView):
    throttle_scope = "login"

    def post(self, request):
        current = str(request.data.get("current_password", ""))
        new = str(request.data.get("new_password", ""))
        user = request.user
        if not user.check_password(current):
            audit.log(request, "auth.password_change_failed")
            return Response({"current_password": ["Current password is incorrect."]}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(new, user)
        except DjangoValidationError as e:
            return Response({"new_password": list(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
        if current == new:
            return Response({"new_password": ["Choose a password different from the current one."]}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(new)
        user.save(update_fields=["password"])
        update_session_auth_hash(request, user)  # keep this session signed in, invalidate others
        audit.log(request, "auth.password_changed")
        return Response(status=status.HTTP_204_NO_CONTENT)


class AuditedModelViewSet(mixins.CreateModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                          mixins.ListModelMixin, viewsets.GenericViewSet):
    """CRUD without delete: records are deactivated, never removed."""

    permission_classes = [IsSuperAdmin]
    entity_type = ""

    SENSITIVE = {"password"}

    def perform_create(self, serializer):
        obj = serializer.save()
        audit.log(self.request, f"{self.entity_type}.create", entity_type=self.entity_type, entity_id=obj.pk,
                  detail={"reason": str(self.request.data.get("reason", ""))[:300]})

    def perform_update(self, serializer):
        before = {}
        if serializer.instance is not None:
            for k in serializer.validated_data:
                if k not in self.SENSITIVE and hasattr(serializer.instance, k):
                    before[k] = str(getattr(serializer.instance, k))[:200]
        obj = serializer.save()
        changes = {k: {"before": before[k], "after": str(getattr(obj, k))[:200]} for k in before if before[k] != str(getattr(obj, k))[:200]}
        audit.log(
            self.request, f"{self.entity_type}.update", entity_type=self.entity_type, entity_id=obj.pk,
            detail={"fields": sorted(k for k in serializer.validated_data if k not in self.SENSITIVE), "changes": changes,
                    "reason": str(self.request.data.get("reason", ""))[:300],
                    "password_changed": "password" in serializer.validated_data},
        )


class UserViewSet(AuditedModelViewSet):
    queryset = User.objects.select_related("division")
    entity_type = "user"

    def get_serializer_class(self):
        return UserWriteSerializer if self.action in ("create", "update", "partial_update") else UserSerializer

    def perform_create(self, serializer):
        password = serializer.validated_data.get("password") or secrets.token_urlsafe(18)
        with transaction.atomic():
            user = serializer.save(password=password)
            try:
                sent = send_mail(
                    "Your BICMA Complaint Management System account",
                    f"A BICMA account has been created for you.\n\n"
                    f"Sign in: {settings.FRONTEND_URL.rstrip('/')}/staff\n"
                    f"Email: {user.email}\n"
                    f"Initial password: {password}\n\n"
                    "Please change your password after signing in. Keep your password private.",
                    settings.DEFAULT_FROM_EMAIL, [user.email],
                )
                if sent != 1:
                    raise OSError("Email was not accepted for delivery")
                logs.email("account_created", user.email, "Your BICMA Complaint Management System account", True)
            except Exception as exc:
                logs.email("account_created", user.email, "Your BICMA Complaint Management System account", False, str(exc))
                raise serializers.ValidationError({"email": ["Could not send the initial password. The account was not created. Please try again."]}) from None
            audit.log(self.request, "user.create", entity_type="user", entity_id=user.pk,
                      detail={"reason": str(self.request.data.get("reason", ""))[:300]})


    @action(detail=True, methods=["post"], url_path="set-password")
    def set_password(self, request, pk=None):
        """Administrator: choose a new password for this user. No email is involved; the user's open sessions end."""
        user = self.get_object()
        if not user.is_active:
            return Response({"detail": "This account is deactivated. Activate it first."}, status=status.HTTP_400_BAD_REQUEST)
        password = str(request.data.get("new_password", ""))
        if password != str(request.data.get("confirm_password", password)):
            return Response({"confirm_password": "The two passwords do not match."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(password, user)
        except DjangoValidationError as exc:
            return Response({"new_password": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(password)
        user.save(update_fields=["password"])  # the password hash is part of the session key, so open sessions end
        cache.delete(f"login_fail:{user.email}")
        audit.log(request, "user.password_set", entity_type="user", entity_id=user.pk)
        return Response({"detail": f"The password for {user.email} was changed."})


class DivisionViewSet(AuditedModelViewSet):
    filter_backends = [SearchFilter]
    search_fields = ["name", "code"]
    serializer_class = DivisionAdminSerializer
    entity_type = "division"

    def get_queryset(self):
        focals = User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True).order_by("date_joined")
        return Division.objects.prefetch_related(Prefetch("users", queryset=focals, to_attr="active_focals"))


class RegisterFocalsView(APIView):
    """Register the Division Head of several divisions at once (all-or-nothing).

    Each new account gets a random, unknown password and an emailed link to choose its own
    (the same one-time link used by "Forgot password"), so no password is ever shared.
    """

    permission_classes = [IsSuperAdmin]
    MAX_ROWS = 50

    def post(self, request):
        items = request.data.get("focals")
        if not isinstance(items, list) or not 1 <= len(items) <= self.MAX_ROWS:
            return Response({"detail": f"Provide between 1 and {self.MAX_ROWS} focals to register."}, status=status.HTTP_400_BAD_REQUEST)
        ser = FocalRegistrationSerializer(data=items, many=True)
        valid = ser.is_valid()
        if valid:
            rows = [{} for _ in items]
        else:
            errs = ser.errors  # keyed by row index (dict) or a list, depending on the DRF version
            raw = [errs.get(i) for i in range(len(items))] if isinstance(errs, dict) else list(errs)
            rows = [dict(e) if isinstance(e, dict) else ({"division": ["Each row needs a division and an email."]} if e else {}) for e in raw]
            if not any(rows):  # error not tied to a row (e.g. an entry that is not an object)
                return Response({"detail": "Each focal needs a division and an email address."}, status=status.HTTP_400_BAD_REQUEST)
        if valid:
            seen_div, seen_email = set(), set()
            existing_emails = {e.lower() for e in User.objects.filter(email__in=[r["email"] for r in ser.validated_data]).values_list("email", flat=True)}
            busy_divs = set(User.objects.filter(role__in=roles_with_base(Role.FOCAL), is_active=True, division__in=[r["division"] for r in ser.validated_data]).values_list("division_id", flat=True))
            for i, row in enumerate(ser.validated_data):
                if row["division"].pk in busy_divs:
                    rows[i]["division"] = ["This division already has an active Division Head."]
                elif row["division"].pk in seen_div:
                    rows[i]["division"] = ["This division appears more than once."]
                if row["email"] in existing_emails:
                    rows[i]["email"] = ["An account with this email already exists."]
                elif row["email"] in seen_email:
                    rows[i]["email"] = ["This email appears more than once."]
                seen_div.add(row["division"].pk); seen_email.add(row["email"])
        if any(rows):
            return Response({"detail": "Some rows need attention. No focals were registered.", "rows": rows}, status=status.HTTP_400_BAD_REQUEST)

        created = []
        with transaction.atomic():
            for row in ser.validated_data:
                user = User(email=row["email"], first_name=row["first_name"], last_name=row["last_name"], phone=row["phone"],
                            role=Role.FOCAL, division=row["division"])
                user.set_password(secrets.token_urlsafe(32))  # unknown; the person sets their own via the emailed link
                user.save()
                audit.log(request, "user.create", entity_type="user", entity_id=user.pk, detail={"via": "register_focals", "role": Role.FOCAL})
                created.append(user)
        results = []
        for user in created:
            results.append({"id": str(user.pk), "email": user.email, "division": user.division.name, "invite_sent": self._invite(user)})
        return Response({"created": len(created), "invites_sent": sum(r["invite_sent"] for r in results), "results": results}, status=status.HTTP_201_CREATED)

    @staticmethod
    def _invite(user):
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        url = f"{settings.FRONTEND_URL.rstrip('/')}/staff/reset-password/{uid}/{default_token_generator.make_token(user)}"
        try:
            send_mail(
                "Your BICMA Complaint Management System account",
                f"A BICMA account has been created for you as Division Head ({user.division.name}).\n\n"
                f"Open this link to choose your password:\n{url}\n\n"
                "The link expires in one hour and can be used once. If it has expired, use \"Forgot password\" on the sign-in page.",
                settings.DEFAULT_FROM_EMAIL, [user.email],
            )
            logs.email("division_head_invite", user.email, "Your BICMA Complaint Management System account", True)
            return True
        except Exception as exc:
            logging.getLogger(__name__).exception("Focal invitation email delivery failed")
            logs.email("division_head_invite", user.email, "Your BICMA Complaint Management System account", False, str(exc))
            return False


class DivisionListView(APIView):
    """Any signed-in official can read the active divisions (needed for assignment pickers)."""

    def get(self, request):
        return Response(DivisionSerializer(Division.objects.filter(is_active=True), many=True).data)


NDI_NO_ACCOUNT = "No active BICMA account is registered for this NDI Employee ID. Contact your Administrator."


class NdiStartView(APIView):
    """Bhutan NDI sign-in, step 1: create a proof request and return the QR code and wallet deep link.
    The thread id is remembered in this browser's session so only this browser can complete the sign-in."""

    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def _start(self, request):
        from core import ndi
        from core.models import NdiVerification
        try:
            pr = ndi.create_proof_request()
        except ndi.NotConfigured:
            return Response({"detail": "Bhutan NDI sign-in is not set up yet. Sign in with your email and password."}, status=status.HTTP_501_NOT_IMPLEMENTED)
        except ndi.AuthenticationRejected:
            return Response({"detail": "Bhutan NDI rejected this portal’s authentication request. Please contact the administrator to check the NDI credentials and environment. You can sign in with your email and password."}, status=status.HTTP_502_BAD_GATEWAY)
        except ndi.NDIError:
            return Response({"detail": "Bhutan NDI is temporarily unavailable. Sign in with your email and password."}, status=status.HTTP_502_BAD_GATEWAY)
        rec = NdiVerification.objects.create(thread_id=pr["thread_id"], deep_link_url=pr["deep_link_url"], proof_url=pr["proof_url"])
        ndi.subscribe_webhook(rec.thread_id)
        request.session["ndi_thread"] = rec.thread_id
        request.session["ndi_remember_me"] = request.data.get("remember_me") is True
        qr = ""
        if rec.proof_url:
            try:
                qr = ndi.qr_data_url(rec.proof_url)
            except Exception:
                qr = ""
        return Response({"threadId": rec.thread_id, "deepLinkURL": rec.deep_link_url, "qr": qr,
                         "expiresIn": settings.NDI["PROOF_TTL_SECONDS"]}, status=status.HTTP_201_CREATED)

    def post(self, request):
        return self._start(request)

    def get(self, request):  # kept for the original button, which called GET
        return self._start(request)


class NdiWebhookView(APIView):
    """Bhutan NDI webhook: NDI POSTs the wallet's result here. Authenticated by the fixed token registered with NDI;
    always answers 202 once accepted (NDI retries up to 10 times otherwise)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def post(self, request):
        import hmac
        from core import ndi, ndi_result
        expected = settings.NDI.get("WEBHOOK_TOKEN") or ""
        given = request.headers.get("Authorization", "").strip()
        if given.lower().startswith("bearer "):
            given = given[7:].strip()
        if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
            return Response(status=status.HTTP_401_UNAUTHORIZED)
        payload = request.data if isinstance(request.data, dict) else {}
        thread_id = str(payload.get("thid") or payload.get("threadId") or "")[:64]
        if thread_id:
            ndi_result.persist(thread_id, payload)
            if payload.get("type", "").startswith("present-proof/"):
                ndi.unsubscribe_webhook(thread_id)
        return Response(status=status.HTTP_202_ACCEPTED)


class NdiReturnView(APIView):
    """Bhutan NDI deep-link auto-redirect: the wallet reopened our return page with a one-time response_code. The page posts it
    here; the backend asks NDI whether the proof finished and fetches the verified result (the outcome is never decided in
    the browser). The sign-in itself is then completed by NdiStatusView, exactly as for the QR code and webhook."""

    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "ndi_status"

    def post(self, request):
        from core import ndi, ndi_result
        from core.models import NdiVerification
        thread_id = request.session.get("ndi_thread", "")  # the thread this browser started; the code must belong to it
        rec = NdiVerification.objects.filter(pk=thread_id).first() if thread_id else None
        if rec is None:
            return self._elsewhere(request, str(request.data.get("response_code", "")).strip()[:200])
        if rec.status != "pending":  # the webhook got there first
            return Response({"status": "stored" if rec.status == "verified" else rec.status})
        code = str(request.data.get("response_code", "")).strip()[:200]
        try:
            outcome = ndi_result.confirm_return(thread_id, code)
        except ndi.NDIError:
            outcome = "pending"  # NDI not reachable just now: the page asks again, and the webhook may still arrive
        return Response({"status": outcome})

    def _elsewhere(self, request, code):
        """The wallet returned to a browser that did not start the sign-in (on iPhone it opens Safari). The one-time code
        says which request it was, so this browser can be told the outcome. It is never signed in and nothing is consumed."""
        from datetime import timedelta
        from core import ndi, ndi_result
        from core.models import NdiVerification

        def answer(state, detail=""):
            return Response({"status": state, "detail": detail, "elsewhere": True})

        thread_id = request.session.get("ndi_elsewhere", "")  # the code works once: keep what it named for the next poll
        try:
            if not thread_id and code:
                http, body = ndi.proof_result(code)
                if http == 503 or (http == 200 and body.get("status") == "pending"):
                    return answer("pending")
                thread_id = str(body.get("threadId") or "")[:64] if http == 200 else ""
            rec = NdiVerification.objects.filter(pk=thread_id).first() if thread_id else None
            if rec is None or timezone.now() - rec.created_at > timedelta(seconds=settings.NDI["PROOF_TTL_SECONDS"]):
                return Response({"detail": "Unknown sign-in request."}, status=status.HTTP_404_NOT_FOUND)
            request.session["ndi_elsewhere"] = thread_id
            if rec.status == "pending":
                http, body = ndi.presentation(thread_id)
                if http == 200:
                    ndi_result.persist(thread_id, body)
                    ndi.unsubscribe_webhook(thread_id)
                    rec.refresh_from_db()
        except ndi.NDIError:
            return answer("pending")
        if rec.status == "pending":
            return answer("pending")
        request.session.pop("ndi_elsewhere", None)
        if rec.status == "failed":
            return answer("failed", "The request was declined in the NDI wallet.")
        if rec.cid and User.objects.filter(employee_id=rec.cid, is_active=True).exists():
            return answer("elsewhere")
        return answer("no_account", NDI_NO_ACCOUNT)


class NdiStatusView(APIView):
    """Bhutan NDI sign-in, step 2 (polled): once the wallet result has arrived, sign in the active user whose CID matches."""

    authentication_classes = [CsrfOnlyAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "ndi_status"  # polled every 2 seconds, so it has its own, higher limit

    def get(self, request):
        from datetime import timedelta
        from core.models import NdiVerification
        # the page the wallet returns to does not know the thread id: it is the one remembered in this browser's session
        thread_id = request.query_params.get("threadId", "") or request.session.get("ndi_thread", "")
        if not thread_id or request.session.get("ndi_thread") != thread_id:
            return Response({"detail": "Unknown sign-in request."}, status=status.HTTP_404_NOT_FOUND)
        rec = NdiVerification.objects.filter(pk=thread_id).first()
        if rec is None:
            return Response({"detail": "Unknown sign-in request."}, status=status.HTTP_404_NOT_FOUND)
        if rec.consumed or timezone.now() - rec.created_at > timedelta(seconds=settings.NDI["PROOF_TTL_SECONDS"]):
            return Response({"status": "expired", "detail": "This sign-in request has expired. Start again."})
        if rec.status != "verified":
            return Response({"status": rec.status, **({"detail": "The request was declined in the NDI wallet."} if rec.status == "failed" else {})})
        user = User.objects.filter(employee_id=rec.cid, is_active=True).first() if rec.cid else None
        NdiVerification.objects.filter(pk=rec.pk).update(consumed=True, user=user)  # one use only
        request.session.pop("ndi_thread", None)
        if user is None:
            from core.utils import mask_id
            audit.log(request, "auth.login_failed", detail={"method": "ndi", "reason": "no active account for this Employee ID",
                                                            "wallet_employee_id": mask_id(rec.cid), "wallet_id_length": len(rec.cid or "")})
            return Response({"status": "no_account", "detail": NDI_NO_ACCOUNT})
        if settings.NDI.get("REQUIRE_DATES", True):
            # the wallet's Date of Birth and Date of Appointment must be the ones on the account (compared only where the account has them)
            wrong = [name for name, mine, theirs in (("Date of Birth", user.date_of_birth, rec.birth_date), ("Date of Appointment", user.date_of_appointment, rec.appointment_date))
                     if mine and mine != theirs]
            if wrong:
                audit.log(request, "auth.login_failed", detail={"method": "ndi", "reason": f"{' and '.join(wrong)} do not match the account"})
                return Response({"status": "mismatch", "detail": "The details in your NDI wallet do not match your BICMA account. Contact your Administrator."})
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session.set_expiry(settings.REMEMBER_ME_AGE if request.session.pop("ndi_remember_me", False) else 0)
        audit.log(request, "auth.login", actor=user, detail={"method": "ndi"})
        return Response({"status": "verified", "user": _with_perms(UserSerializer(user).data, user)})


class StaffCidLookupView(APIView):
    """Administrator: fetch a person's details from BCRS by CID to fill the Create user form."""

    permission_classes = [IsSuperAdmin]
    throttle_scope = "cid_lookup"

    def post(self, request):
        import re
        from core import bcrs
        cid = str(request.data.get("cid", "")).strip()
        if not re.fullmatch(r"\d{11}", cid):
            return Response({"cid": ["The CID must be 11 digits."]}, status=400)
        try:
            found = bcrs.lookup(cid)
        except bcrs.NotConfigured:
            return Response({"detail": "CID lookup is not configured."}, status=503)
        except Exception:
            return Response({"detail": "The citizen registry could not be reached."}, status=502)
        if found is None:
            return Response({"detail": "No record found for this CID."}, status=404)
        found["existing_user"] = User.objects.filter(cid=cid).values_list("email", flat=True).first()
        audit.log(request, "user.cid_lookup", entity_type="user", detail={"cid_suffix": cid[-4:]})
        return Response(found)


def _match_division(name):
    """The CMS division a directory's division name refers to: exact name or code first, then one name inside the other."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    divisions = list(Division.objects.filter(is_active=True))
    for pick in (lambda d: d.name.lower() == wanted or d.code.lower() == wanted,
                 lambda d: wanted in d.name.lower() or d.name.lower() in wanted):
        hits = [d for d in divisions if pick(d)]
        if len(hits) == 1:
            return hits[0]
    return None


class StaffEmployeeLookupView(APIView):
    """Administrator: fetch an employee's details from ZESt by Employee ID to fill the Create user form."""

    permission_classes = [IsSuperAdmin]
    throttle_scope = "cid_lookup"

    def post(self, request):
        import re
        from core import zest
        eid = str(request.data.get("eid", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{0,29}", eid):
            return Response({"eid": ["Enter the Employee ID."]}, status=400)
        try:
            found = zest.lookup(eid)
        except zest.NotConfigured:
            return Response({"detail": "Employee lookup is not configured."}, status=503)
        except Exception:
            return Response({"detail": "The employee directory could not be reached."}, status=502)
        if found is None:
            return Response({"detail": "No employee found for this Employee ID."}, status=404)
        division = _match_division(found.get("division"))
        found.pop("employee_number", None)
        labels = {"first_name": "first name", "last_name": "last name", "designation": "designation", "phone": "phone", "email": "email",
                  "date_of_birth": "date of birth", "date_of_appointment": "date of appointment", "division": "division"}
        missing = [name for key, name in labels.items() if not found.get(key)]
        found.update({"missing": missing, "division_name": found.pop("division", ""), "division": str(division.pk) if division else None,
                      "existing_user": User.objects.filter(employee_id=eid).values_list("email", flat=True).first()})
        audit.log(request, "user.employee_lookup", entity_type="user", detail={"eid_suffix": eid[-3:]})
        return Response(found)


class RolePermissionsView(APIView):
    """Administrator: read and change what each role may do."""

    permission_classes = [IsSuperAdmin]

    def _matrix(self):
        return {r.code: sorted(perm_mod.role_perms(r.code)) for r in RoleDef.objects.filter(is_active=True)}

    def get(self, request):
        return Response({
            "roles": [{"value": r.code, "label": r.name} for r in RoleDef.objects.filter(is_active=True)],
            "permissions": [{"code": c, "label": l, "group": g} for c, l, g in perm_mod.CATALOG],
            "matrix": self._matrix(),
        })

    def put(self, request):
        role, code, allowed = request.data.get("role"), request.data.get("code"), request.data.get("allowed")
        if not RoleDef.objects.filter(code=role).exists() or code not in perm_mod.CODES or not isinstance(allowed, bool):
            return Response({"detail": "Choose a valid role, permission and on/off value."}, status=400)
        before = code in perm_mod.role_perms(role)
        RolePermission.objects.update_or_create(role=role, code=code, defaults={"allowed": allowed})
        audit.log(request, "role_permission.update", entity_type="role", entity_id=role,
                  detail={"permission": code, "before": before, "after": allowed})
        return Response({"matrix": self._matrix()})

    def delete(self, request):
        """Reset one role to the defaults."""
        role = request.query_params.get("role")
        if not RoleDef.objects.filter(code=role).exists():
            return Response({"detail": "Choose a valid role."}, status=400)
        RolePermission.objects.filter(role=role).delete()
        audit.log(request, "role_permission.reset", entity_type="role", entity_id=role)
        return Response({"matrix": self._matrix()})


class RoleDefSerializer(serializers.ModelSerializer):
    user_count = serializers.SerializerMethodField()
    base_display = serializers.CharField(source="get_base_display", read_only=True)

    class Meta:
        model = RoleDef
        fields = ["id", "code", "name", "description", "base", "base_display", "is_system", "is_active", "user_count"]
        read_only_fields = ["code", "is_system"]

    def get_user_count(self, obj):
        return User.objects.filter(role=obj.code, is_active=True).count()

    def validate_name(self, value):
        value = value.strip()
        qs = RoleDef.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A role with this name already exists.")
        return value

    def validate(self, attrs):
        inst = self.instance
        if inst:
            if "base" in attrs and attrs["base"] != inst.base:
                raise serializers.ValidationError({"base": "The base behaviour of an existing role cannot be changed."})
            if attrs.get("is_active") is False:
                if inst.is_system:
                    raise serializers.ValidationError({"is_active": "Built-in roles cannot be deactivated."})
                if User.objects.filter(role=inst.code, is_active=True).exists():
                    raise serializers.ValidationError({"is_active": "Move the users with this role to another role first."})
        return attrs

    def create(self, validated):
        from django.utils.text import slugify
        base_code = slugify(validated["name"])[:36] or "role"
        code, n = base_code, 2
        while code in Role.values or RoleDef.objects.filter(code=code).exists():
            code, n = f"{base_code}-{n}", n + 1
        return RoleDef.objects.create(code=code, **validated)


class RoleDefViewSet(AuditedModelViewSet):
    queryset = RoleDef.objects.all()
    serializer_class = RoleDefSerializer
    entity_type = "role"
    filter_backends = [SearchFilter]
    search_fields = ["name", "code"]


class ProfilePhotoView(APIView):
    def get(self, request):
        from django.http import FileResponse, Http404
        if not request.user.profile_photo:
            raise Http404
        response = FileResponse(request.user.profile_photo.open("rb"))
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def post(self, request):
        import uuid
        from .serializers import ProfilePhotoSerializer
        serializer = ProfilePhotoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        photo = serializer.validated_data["photo"]
        extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[photo.image.format]
        user = request.user
        previous = user.profile_photo.name
        user.profile_photo.save(f"{uuid.uuid4().hex}.{extension}", photo, save=False)
        user.save(update_fields=["profile_photo"])
        if previous:
            user.profile_photo.storage.delete(previous)
        return Response(UserSerializer(user).data)

    def delete(self, request):
        request.user.profile_photo.delete(save=True)
        return Response(UserSerializer(request.user).data)
