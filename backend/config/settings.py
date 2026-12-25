import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
# Key for the encrypted personal data (email, phone, CID, employee ID). See docs/ENCRYPTION.md. Required when DEBUG is off.
FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")
if "test" in sys.argv and not FIELD_ENCRYPTION_KEY:
    FIELD_ENCRYPTION_KEY = "dGVzdC1vbmx5LWtleS0zMi1ieXRlcy1sb25nLTEyMzQ="  # tests only, never a real key
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "accounts",
    "core",
    "complaints",
]

AUTH_USER_MODEL = "accounts.User"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "cms"),
        "USER": os.environ.get("POSTGRES_USER", "cms"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "cms"),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "media/"
ATTACHMENT_MAX_MB = int(os.environ.get("ATTACHMENT_MAX_MB", "5"))
ATTACHMENT_MAX_FILES = int(os.environ.get("ATTACHMENT_MAX_FILES", "5"))
DATA_UPLOAD_MAX_MEMORY_SIZE = 40 * 1024 * 1024

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CORS_ALLOWED_ORIGINS = [
    o for o in os.environ.get("CORS_ALLOWED_ORIGINS", "http://localhost:5173").split(",") if o
]

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "core.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": ["core.throttle.SharedScopedThrottle"],
    "DEFAULT_THROTTLE_RATES": {"public_submit": "30/hour", "track": "30/hour", "track_otp": "10/hour", "track_otp_verify": "40/hour", "login": "10/minute", "ndi_status": "240/minute", "captcha": "180/hour", "pw_reset": "10/hour", "pw_reset_verify": "40/hour", "cid_lookup": "20/hour", "upload_scan": "200/hour", "similar": "240/hour"},
}
# Complaints accepted per CID, email address or phone number: (how many, within how many seconds). See complaints/views.py.
PUBLIC_IDENTITY_QUOTAS = [(3, 600), (10, 86400)]
PUBLIC_DUPLICATE_QUOTA = (3, 86400)  # the same text from anyone
PUBLIC_VELOCITY_ALERT = (20, 3600)   # administrators are told once when public submissions pass this
# Local development only: do not hit "Too many requests" while testing. Never on a deployed server (DJANGO_DEBUG=0) and never while
# the test suite runs, because the tests check the real limits.
if DEBUG and "test" not in sys.argv and os.environ.get("RELAX_THROTTLES", "1") == "1":
    REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {k: "100000/hour" for k in REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]}

# --- Security ---
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",") if o]
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_COOKIE_AGE", 8 * 3600))
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
if not DEBUG:
    SECURE_HSTS_SECONDS = 31536000
    # these cover the sub-domains of this site's own address only; "preload" just marks the header (nothing is submitted anywhere)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = os.environ.get("DJANGO_HSTS_SUBDOMAINS", "1") == "1"
    SECURE_HSTS_PRELOAD = os.environ.get("DJANGO_HSTS_PRELOAD", "1") == "1"
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SSL_REDIRECT", "1") == "1"

# BCRS (citizen registry) lookup used to fill the complainant's name from the CID. See core/bcrs.py.
BCRS_API_URL = os.environ.get("BCRS_API_URL", "")
BCRS_API_METHOD = os.environ.get("BCRS_API_METHOD", "GET")
BCRS_AUTH_HEADER = os.environ.get("BCRS_AUTH_HEADER", "Authorization")
BCRS_API_TOKEN = os.environ.get("BCRS_API_TOKEN", "")
# ZESt (employee directory): the Create user form fills the name, designation, phone, email and division from an Employee ID.
# ZEST_API_URL takes {empId} (or {eid}) as the placeholder. See core/zest.py for every setting.
ZEST_API_URL = os.environ.get("ZEST_API_URL", "")
ZEST_API_METHOD = os.environ.get("ZEST_API_METHOD", "GET")
ZEST_TOKEN_URL = os.environ.get("ZEST_TOKEN_URL", "")  # OAuth2 client credentials, like BCRS; or use ZEST_API_TOKEN below
ZEST_CLIENT_ID = os.environ.get("ZEST_CLIENT_ID", "")
ZEST_CLIENT_SECRET = os.environ.get("ZEST_CLIENT_SECRET", "")
ZEST_FIELD_MAP = os.environ.get("ZEST_FIELD_MAP", "")  # optional JSON: where each value sits in the response
ZEST_AUTH_HEADER = os.environ.get("ZEST_AUTH_HEADER", "Authorization")
ZEST_API_TOKEN = os.environ.get("ZEST_API_TOKEN", "")
BCRS_TOKEN_URL = os.environ.get("BCRS_TOKEN_URL", "")
BCRS_CLIENT_ID = os.environ.get("BCRS_CLIENT_ID", "")
BCRS_CLIENT_SECRET = os.environ.get("BCRS_CLIENT_SECRET", "")

# SMS to complainants without an email address (core/sms.py). Empty URL = switched off.
SMS_API_URL = os.environ.get("SMS_API_URL", "")
SMS_API_TOKEN = os.environ.get("SMS_API_TOKEN", "")
SMS_TO_FIELD = os.environ.get("SMS_TO_FIELD") or "to"
SMS_MESSAGE_FIELD = os.environ.get("SMS_MESSAGE_FIELD") or "message"

# Account recovery and persistent sign-in.
REMEMBER_ME_AGE = 30 * 24 * 3600
PASSWORD_RESET_TIMEOUT = 3600
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "BICMA <noreply@example.org>")


# Bhutan NDI (National Digital Identity) staff sign-in: NDI hosted page, result delivered to our webhook. See core/ndi.py.
# The client id / secret and the webhook token are secrets: set them in .env, never in the code.
NDI = {
    # Webhook delivery: NDI POSTs results to WEBHOOK_URL with "Authorization: <WEBHOOK_TOKEN>"
    "WEBHOOK_ID": (os.environ.get("NDI_WEBHOOK_ID") or "bicma-cms"),
    "WEBHOOK_URL": (os.environ.get("NDI_WEBHOOK_URL") or ""),
    "WEBHOOK_TOKEN": (os.environ.get("NDI_WEBHOOK_TOKEN") or ""),
    "AUTH_ENDPOINT": (os.environ.get("NDI_API_AUTH_ENDPOINT") or "https://staging.bhutanndi.com/authentication/v1/authenticate"),
    "API_HOST": (os.environ.get("NDI_API_HOST") or "https://demo-client.bhutanndi.com"),
    "CLIENT_ID": (os.environ.get("NDI_API_CLIENT_ID") or ""),
    "CLIENT_SECRET": (os.environ.get("NDI_API_CLIENT_SECRET") or ""),
    "GRANT_TYPE": (os.environ.get("NDI_API_GRANT_TYPE") or "client_credentials"),
    "FOUNDATIONAL_ID_CRED_DEF_ID": (os.environ.get("NDI_FOUNDATIONAL_ID_CRED_DEF_ID")
                                    or "https://schema.ngotag.com/schemas/bd7094f3-abda-406e-a1c4-d2de7ad9cc3d"),
    "SCHEMA_NAME": (os.environ.get("NDI_SCHEMA_NAME") or "Employee ID"),  # exact schema name of the credential holding the attributes below
    "LOGIN_ATTRIBUTES": ["EID", "Date of Birth", "Date of Appointment"],
    # Where NDI sends the user back after sign-in. Must be registered with NDI; blank turns NDI sign-in off.
    "REDIRECT_URI": (os.environ.get("NDI_REDIRECT_URI") or (FRONTEND_URL.rstrip("/") + "/ndi/return" if not FRONTEND_URL.startswith("http://localhost") else "")),
    "PROOF_TTL_SECONDS": int((os.environ.get("NDI_PROOF_TTL_SECONDS") or "300")),
    # 1 = the Date of Birth and Date of Appointment in the wallet must match the ones on the account (when the account has them)
    "REQUIRE_DATES": (os.environ.get("NDI_REQUIRE_DATES") or "1") == "1",
}


# Optional virus scanning of uploads with a ClamAV server (see core/filescan.py). Without it, the built-in checks still run.
CLAMAV_HOST = os.environ.get("CLAMAV_HOST", "")
CLAMAV_PORT = int(os.environ.get("CLAMAV_PORT") or "3310")
CLAMAV_REQUIRED = os.environ.get("CLAMAV_REQUIRED", "0") == "1"  # 1 = refuse uploads while ClamAV is unreachable
