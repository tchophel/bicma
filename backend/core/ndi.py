"""Bhutan NDI (National Digital Identity) verifier client, used for staff sign-in.

    1. authenticate()         -> short-lived bearer token (cached)
    2. create_proof_request() -> {thread_id, deep_link_url, proof_url}
    3. the staff member scans the QR (or opens the deep link) in the NDI wallet and shares their Foundational ID
    4. the result is POSTed to our webhook (accounts.views.NdiWebhookView) and written to NdiVerification (core/ndi_result.py)
    5. the sign-in view matches the disclosed CID to an active user

Endpoints and credentials come from settings.NDI (environment variables).
"""
import base64
import logging
import threading
import time
from pathlib import Path

import requests
from django.conf import settings

from . import logs

log = logging.getLogger(__name__)
_TIMEOUT = 20
# QRlogo.svg from the NDI UI pack, rendered to PNG once; drawn on the QR as supplied (no extra backing or border).
_LOGO = Path(__file__).resolve().parent / "assets" / "qr-logo.png"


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
    """Ask NDI for a proof request. Returns {thread_id, deep_link_url, proof_url}."""
    payload = {"proofName": proof_name, "purpose": "login", "proofAttributes": _proof_attributes()}
    if settings.NDI.get("REDIRECT_URI"):
        payload["redirectUri"] = settings.NDI["REDIRECT_URI"]  # the wallet reopens this page, with response_code added, after the user shares
    url = f"{settings.NDI['API_HOST']}/verifier/v1/proof-request"

    def post(tok):
        return _call("POST", url, json=payload, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})

    resp = post(authenticate())
    if resp.status_code in (401, 403):  # token went stale: refresh once
        resp = post(authenticate(force=True))
    if resp.status_code == 400 and "redirectUri" in payload:
        # NDI has not registered this return address for the organisation (yet): sign in with the QR code instead
        log.warning("NDI refused redirectUri %s (%s); retrying without it", payload["redirectUri"], resp.text[:200])
        payload.pop("redirectUri")
        resp = post(authenticate())
    if resp.status_code not in (200, 201):
        raise NDIError(f"NDI proof request failed ({resp.status_code})")
    data = (resp.json() or {}).get("data") or {}
    if not data.get("proofRequestThreadId"):
        raise NDIError("NDI proof request response had no thread id")
    if "redirectUri" in payload and "returnUrl" not in data.get("deepLinkURL", ""):
        log.warning("NDI deepLinkURL has no returnUrl: the auto-redirect is not set up for this request, the webhook result is used")
    return {"thread_id": data["proofRequestThreadId"], "deep_link_url": data.get("deepLinkURL", ""), "proof_url": data.get("proofRequestURL", "")}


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


def _logo_image(n, with_logo):
    """Embedded NDI emblem centred in the QR, as an SVG <image> element (empty when unavailable)."""
    if not (with_logo and _LOGO.exists()):
        return ""
    size = n / 4
    logo = base64.b64encode(_LOGO.read_bytes()).decode("ascii")
    return (f'<image x="{(n - size) / 2}" y="{(n - size) / 2}" width="{size}" height="{size}" '
            f'shape-rendering="auto" href="data:image/png;base64,{logo}"/>')


def qr_data_url(content, with_logo=True):
    """QR code as an SVG data: URL (sharp at any size), with the NDI emblem in the centre when available."""
    import qrcode
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_H, border=2)
    qr.add_data(content)
    qr.make(fit=True)
    matrix = qr.get_matrix()  # includes the quiet-zone border
    n = len(matrix)
    border = qr.border
    eyes = [(border, border), (n - border - 7, border), (border, n - border - 7)]  # the three corner squares, drawn rounded below

    def in_eye(x, y):
        return any(ex <= x < ex + 7 and ey <= y < ey + 7 for ex, ey in eyes)

    def rounded(x, y, size, r):
        return (f"M{x + r} {y}h{size - 2 * r}a{r} {r} 0 0 1 {r} {r}v{size - 2 * r}a{r} {r} 0 0 1 -{r} {r}"
                f"h-{size - 2 * r}a{r} {r} 0 0 1 -{r} -{r}v-{size - 2 * r}a{r} {r} 0 0 1 {r} -{r}z")

    eye_path = "".join(  # ring (7x7 with a 5x5 hole, even-odd) plus the 3x3 centre
        rounded(ex, ey, 7, 1.5) + rounded(ex + 1, ey + 1, 5, .6) + rounded(ex + 2, ey + 2, 3, .5) for ex, ey in eyes)
    path = []
    for y, row in enumerate(matrix):  # one horizontal run per stretch of dark modules
        x = 0
        while x < n:
            if row[x] and not in_eye(x, y):
                start = x
                while x < n and row[x] and not in_eye(x, y):
                    x += 1
                path.append(f"M{start} {y}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}">',
        f'<rect width="{n}" height="{n}" fill="#fff"/>',
        f'<path fill="#000" shape-rendering="crispEdges" d="{"".join(path)}"/>',
        f'<path fill="#000" fill-rule="evenodd" d="{eye_path}"/>',
    ]
    parts.append(_logo_image(n, with_logo))
    parts.append("</svg>")
    return "data:image/svg+xml;base64," + base64.b64encode("".join(parts).encode()).decode("ascii")
