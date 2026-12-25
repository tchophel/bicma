"""SMS to complainants who gave no email address. SMS_API_URL empty = switched off.

The gateway gets a JSON POST: {SMS_TO_FIELD: number, SMS_MESSAGE_FIELD: text}, with "Authorization: Bearer <SMS_API_TOKEN>"
when a token is set. Any 2xx answer counts as sent."""
import time
import urllib.error
import urllib.request
import json

from django.conf import settings

from . import logs


def enabled():
    return bool(settings.SMS_API_URL)


def send_sms(number, text, *, kind, reference="", secret=False):
    """Send one SMS and log it. Raises on failure. secret=True keeps the text (a one-time code) out of the log."""
    started, status = time.monotonic(), 0
    headers = {"Content-Type": "application/json"}
    if settings.SMS_API_TOKEN:
        headers["Authorization"] = f"Bearer {settings.SMS_API_TOKEN}"
    body = json.dumps({settings.SMS_TO_FIELD: number, settings.SMS_MESSAGE_FIELD: text}).encode()
    error = ""
    try:
        request = urllib.request.Request(settings.SMS_API_URL, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status, error = exc.code, f"HTTP {exc.code}"
        raise
    except Exception as exc:
        error = str(exc)
        raise
    finally:
        # The gateway's address is not logged: some gateways carry a key in it.
        logs.api_call("sms", "POST", "/sms", status, (time.monotonic() - started) * 1000, error)
        logs.sms(kind, number, "" if secret else text, not error, error, reference)
