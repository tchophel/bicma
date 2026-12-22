"""Bhutan NDI (National Digital Identity) verifier client, used for staff sign-in.

    1. authenticate()         -> short-lived bearer token (cached)
    2. create_proof_request() -> {thread_id, hosted_page_url}; the browser is sent to that NDI hosted page
    3. the page shows the QR code (or the wallet button); the staff member shares their credential and is sent back to /ndi/return
    4. the result is POSTed to our webhook (accounts.views.NdiWebhookView) and written to NdiVerification (core/ndi_result.py)
    5. the sign-in view matches the disclosed CID to an active user

Endpoints and credentials come from settings.NDI (environment variables).
"""
import logging
import threading
import time

import requests
from django.conf import settings

from . import logs

log = logging.getLogger(__name__)
_TIMEOUT = 20


class NDIError(Exception):
    """The NDI API returned an error or could not be reached."""


class AuthenticationRejected(NDIError):
    """NDI rejected the configured client credentials or authentication request."""


class NotConfigured(NDIError):
    pass


def configured():
    n = settings.NDI
    return bool(n["CLIENT_ID"] and n["CLIENT_SECRET"] and webhook_enabled())


def webhook_enabled():
    """Results come to our own webhook (NDI_WEBHOOK_TOKEN + NDI_WEBHOOK_URL set) (the only way results arrive)."""
    n = settings.NDI
    return bool(n.get("WEBHOOK_TOKEN") and n.get("WEBHOOK_URL"))


def _authed_post(path, body):
    url = f"{settings.NDI['API_HOST']}{path}"

    def post(tok):
        return _call("POST", url, json=body, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})

    resp = post(authenticate())
    if resp.status_code in (401, 403):
        resp = post(authenticate(force=True))
    return resp


def register_webhook():
    """One-off (run at deploy): tell NDI where to send results and which fixed token to put in the Authorization header."""
    n = settings.NDI
    body = {"webhookId": n["WEBHOOK_ID"], "webhookURL": n["WEBHOOK_URL"],
            "authentication": {"type": "OAuth2", "version": "v2", "data": {"token": n["WEBHOOK_TOKEN"]}}}
    resp = _authed_post("/webhook/v1/register", body)
    if resp.status_code == 409:  # already registered (same id or address): update that registration instead
        tok = authenticate()
        resp = _call("PUT", f"{n['API_HOST']}/webhook/v1/{n['WEBHOOK_ID']}", json={"webhookURL": n["WEBHOOK_URL"], "authentication": body["authentication"]},
                     headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    if resp.status_code not in (200, 201):
        raise NDIError(f"NDI webhook registration failed ({resp.status_code}): {resp.text[:200]}")
    return resp.json()


def subscribe_webhook(thread_id):
    """Ask NDI to POST the result for this proof request thread to our webhook. True when accepted."""
    try:
        resp = _authed_post("/webhook/v1/subscribe", {"webhookId": settings.NDI["WEBHOOK_ID"], "threadId": thread_id})
    except NDIError as exc:
        log.warning("NDI webhook subscribe failed: %s", exc)
        return False
    if resp.status_code not in (200, 201, 202):
        log.warning("NDI webhook subscribe refused (%s): %s", resp.status_code, resp.text[:200])
        return False
    return True


def unsubscribe_webhook(thread_id):
    try:
        _authed_post("/webhook/v1/unsubscribe", {"threadId": thread_id})
    except NDIError:
        pass


def _call(method, url, **kw):
    """requests call that records an outbound API log entry (no bodies, tokens or secrets)."""
    start = time.monotonic()
    status, error = 0, ""
    try:
        resp = requests.request(method, url, timeout=_TIMEOUT, **kw)
        status = resp.status_code
        return resp
    except requests.RequestException as exc:
        error = type(exc).__name__
        raise NDIError(f"NDI request failed: {error}") from exc
    finally:
        from urllib.parse import urlsplit
        p = urlsplit(url)
        logs.api_call("ndi", method, f"{p.netloc}{p.path}", status, (time.monotonic() - start) * 1000, error=error)


_lock = threading.Lock()
_token = {"value": None, "expires_at": 0.0}


def authenticate(force=False):
    """A valid bearer access token, refreshed shortly before it expires."""
    if not configured():
        raise NotConfigured("Bhutan NDI sign-in is not set up yet.")
    n = settings.NDI
    with _lock:
        now = time.time()
        if not force and _token["value"] and now < _token["expires_at"]:
            return _token["value"]
        resp = _call("POST", n["AUTH_ENDPOINT"], json={
            "client_id": n["CLIENT_ID"], "client_secret": n["CLIENT_SECRET"], "grant_type": n["GRANT_TYPE"]})
        if resp.status_code in (400, 401, 403):
            raise AuthenticationRejected(f"NDI authentication rejected ({resp.status_code})")
        if resp.status_code not in (200, 201):
            raise NDIError(f"NDI authentication failed ({resp.status_code})")
        data = resp.json()
        if not data.get("access_token"):
            raise NDIError("NDI authentication response had no access token")
        _token["value"] = data["access_token"]
        _token["expires_at"] = now + max(int(data.get("expires_in", 3600)) - 60, 30)
        return _token["value"]


def _proof_attributes():
    n = settings.NDI
    # The restriction must name the credential that really holds these attributes, or the wallet answers "you don't have it".
    restriction = {"schema_name": n.get("SCHEMA_NAME", "Foundational ID"), "cred_def_id": n["FOUNDATIONAL_ID_CRED_DEF_ID"]}
    return [{"name": name, "restrictions": [{k: v for k, v in restriction.items() if v}]} for name in n["LOGIN_ATTRIBUTES"]]


def create_proof_request(proof_name="Sign in to BICMA CMS"):
    """Ask NDI for a proof request. Returns {thread_id, hosted_page_url}."""
    redirect_uri = settings.NDI.get("REDIRECT_URI")
    if not redirect_uri:  # the hosted page has to know where to send the user back
        raise NotConfigured("Bhutan NDI sign-in is not set up yet.")
    resp = _authed_post("/verifier/v1/proof-request", {"proofName": proof_name, "purpose": "login",
                                                       "proofAttributes": _proof_attributes(), "redirectUri": redirect_uri})
    if resp.status_code not in (200, 201):
        log.warning("NDI proof request failed (%s): %s", resp.status_code, resp.text[:200])  # 400 = return address not registered
        raise NDIError(f"NDI proof request failed ({resp.status_code})")
    data = (resp.json() or {}).get("data") or {}
    if not data.get("proofRequestThreadId"):
        raise NDIError("NDI proof request response had no thread id")
    url = str(data.get("hostedPageUrl") or "")
    if not url.startswith("https://"):
        raise NDIError("NDI proof request response had no hosted page")
    return {"thread_id": data["proofRequestThreadId"], "hosted_page_url": url}


def _json(resp):
    try:
        body = resp.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


def proof_result(response_code):
    """Deep-link auto-redirect: GET /verifier/v1/proof-result?response_code=... (no token). It only says whether the proof
    finished (pending / completed / failed); it never carries attributes or says whether the proof was accepted.
    Returns (http status, body). 410 = the code is unknown, expired or already used; 503 = temporary."""
    resp = _call("GET", f"{settings.NDI['API_HOST']}/verifier/v1/proof-result", params={"response_code": response_code}, headers={"accept": "application/json"})
    return resp.status_code, _json(resp)


def presentation(thread_id):
    """GET /verifier/v1/proof-request/{threadId}/presentation: the shared attributes if accepted, present-proof/rejected otherwise.
    Safe to repeat and needs no response code. Returns (http status, body); 409 = still being checked, 404 = unknown thread."""
    url = f"{settings.NDI['API_HOST']}/verifier/v1/proof-request/{thread_id}/presentation"

    def get(tok):
        return _call("GET", url, headers={"accept": "application/json", "Authorization": f"Bearer {tok}"})

    resp = get(authenticate())
    if resp.status_code in (401, 403):  # token went stale: refresh once
        resp = get(authenticate(force=True))
    return resp.status_code, _json(resp)
