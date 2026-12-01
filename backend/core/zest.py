"""Employee lookup against the ZESt employee directory, used to fill the Create user form from an Employee ID (EID).
Configured entirely from the environment (see .env.example and k8s/00-config.yaml):

ZEST_API_URL      full URL; put the Employee ID where {empId} (or {eid}) stands, e.g. https://host/employeeDetails/{empId}
                  (with no placeholder, the EID is sent as ?eid=...)
ZEST_API_METHOD   GET (default) or POST (EID sent as JSON {"eid": ...})

Credentials, one of:
ZEST_TOKEN_URL, ZEST_CLIENT_ID, ZEST_CLIENT_SECRET   OAuth2 client credentials (WSO2). The access token is fetched on demand,
                  cached until shortly before it expires and sent as "Bearer <token>". The ID and secret are secrets (cms-secrets).
ZEST_API_TOKEN    a fixed credential, sent as-is in the ZEST_AUTH_HEADER header (default Authorization).
ZEST_FIELD_MAP    optional JSON saying where each value is in the response, e.g.
                  {"first_name": "data.firstName", "last_name": "data.lastName", "designation": "data.position",
                   "phone": "data.mobile", "email": "data.email", "division": "data.division.name"}
                  Without it, common names are tried (firstName, first_name, designation, mobile, email, division, ...).

Returns first_name (with the middle name), last_name, designation, phone, email, date_of_birth and date_of_appointment (as YYYY-MM-DD)
and division (a name; the view matches it to a CMS division). The Employee ID is the directory's employeeNumber.
"""
import base64
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

from .bcrs import NotConfigured

log = logging.getLogger(__name__)

CANDIDATES = {
    "employee_number": ["employeeNumber", "employee_number", "employeeNo", "empNo", "emp_no"],
    "first_name": ["first_name", "firstName", "fname", "given_name", "givenName", "first"],
    "middle_name": ["middle_name", "middleName", "mname"],
    "last_name": ["last_name", "lastName", "lname", "surname", "family_name", "familyName", "last"],
    "designation": ["designation", "designationName", "designation_name", "position", "position_title", "positionTitle", "post", "job_title", "jobTitle", "title"],
    "phone": ["phone", "mobile", "contactNo", "contact_no", "mobile_number", "mobileNumber", "mobileNo", "mobile_no", "contact_number", "contactNumber", "phone_number", "phoneNumber"],
    "date_of_birth": ["date_of_birth", "dateOfBirth", "dob", "birthDate", "birth_date"],
    "date_of_appointment": ["date_of_appointment", "dateOfAppointment", "appointmentDate", "appointment_date", "dateOfJoining", "joiningDate"],
    "email": ["email", "email_address", "emailAddress", "emailId", "email_id", "official_email", "officialEmail", "workEmail", "mail"],
    "division": ["division", "division_name", "divisionName", "department", "department_name", "departmentName", "departmentDivision", "section", "unit"],
}


def _norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _find(obj, key):
    """The first non-empty value for `key` anywhere in the answer (case-insensitive, ignoring _ and -), looking in every place it appears."""
    want = _norm(key)

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if _norm(k) == want and v not in (None, "", [], {}):
                    yield v
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)
    return next(walk(obj), None)


def _fuzzy(obj, must_have_all, must_have_any=(), must_not=()):
    """A value whose key name contains every word in `must_have_all` (and one of `must_have_any`, none of `must_not`): used when the
    directory names a field in a way not listed above, e.g. "employeeDateOfAppointment"."""
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                n = _norm(k)
                if (v not in (None, "", [], {}) and not isinstance(v, (dict, list)) and all(w in n for w in must_have_all)
                        and (not must_have_any or any(w in n for w in must_have_any)) and not any(w in n for w in must_not)):
                    yield v
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)
    return next(walk(obj), None)


FUZZY = {
    "date_of_birth": dict(must_have_all=("birth",), must_have_any=("date", "dob")),
    "date_of_appointment": dict(must_have_all=("appointment",), must_have_any=("date", "dt")),
}


def _dotted(obj, path):
    """A value by dotted path ("data.division.name"); each step is a key (case-insensitive) or a list index."""
    for part in path.split("."):
        if isinstance(obj, dict):
            obj = next((v for k, v in obj.items() if k.lower() == part.lower()), None)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
        if obj is None:
            return None
    return obj


def field_map():
    try:
        custom = json.loads(getattr(settings, "ZEST_FIELD_MAP", "") or "{}")
    except ValueError:
        log.error("ZEST_FIELD_MAP is not valid JSON; ignoring it")
        custom = {}
    return {k: custom[k] for k in CANDIDATES if isinstance(custom.get(k), str) and custom[k].strip()}


def _text(value):
    if isinstance(value, dict):  # {"name": "..."} or {"label": "..."}
        value = value.get("name") or value.get("label") or value.get("title") or ""
    return str(value).strip() if value is not None else ""


def _phone(value):
    digits = re.sub(r"\D", "", _text(value))
    return digits[-8:] if len(digits) >= 8 else digits  # drop +975 / 00975


def parse(body):
    """The six values out of a ZESt response."""
    mapping, out = field_map(), {}
    for key, names in CANDIDATES.items():
        value = _dotted(body, mapping[key]) if key in mapping else next((v for v in (_find(body, n) for n in names) if v not in (None, "")), None)
        if value in (None, "") and key not in mapping and key in FUZZY:
            value = _fuzzy(body, **FUZZY[key])
        out[key] = _text(value)
    if not out["first_name"] and not out["last_name"]:  # only a full name: split it
        full = _text(next((v for v in (_find(body, n) for n in ("employeeName", "empName", "employee_name", "fullName", "full_name", "name")) if v), None))
        if full:
            first, _, last = full.partition(" ")
            out["first_name"], out["last_name"] = first, last.strip()
    out["phone"] = _phone(out["phone"])
    out["employee_number"] = _text(out.get("employee_number"))
    middle = out.pop("middle_name", "")
    if middle and out["first_name"]:  # the form has first and last name only: the middle name goes with the first
        out["first_name"] = f"{out['first_name']} {middle}".strip()
    from .utils import iso_date
    for key in ("date_of_birth", "date_of_appointment"):  # "21/07/1980" -> "1980-07-21"
        out[key] = iso_date(out[key])
    return out


def _open(req, label="ZESt employee lookup"):
    """urlopen that records an outbound API log entry (no bodies, tokens or query values)."""
    from . import logs
    start = time.monotonic()
    status, error = 0, ""
    try:
        resp = urllib.request.urlopen(req, timeout=8)
        status = resp.status if isinstance(resp.status, int) else 200
        return resp
    except urllib.error.HTTPError as exc:
        status, error = exc.code, f"HTTP {exc.code}"
        raise
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        parsed = urllib.parse.urlsplit(req.full_url.split("?")[0])
        logs.api_call("zest", req.get_method(), f"{parsed.netloc}{parsed.path}", status, (time.monotonic() - start) * 1000, error=f"{label} {error}".strip())


PLACEHOLDER = re.compile(r"\{(?:eid|empId|emp_id|employeeId|employee_id)\}", re.IGNORECASE)
_token = {"value": "", "expires": 0.0}


def _oauth():
    return bool(getattr(settings, "ZEST_TOKEN_URL", "") and getattr(settings, "ZEST_CLIENT_ID", ""))


def _access_token(force=False):
    """OAuth2 client-credentials token, cached in memory per process."""
    if not force and _token["value"] and time.time() < _token["expires"]:
        return _token["value"]
    basic = base64.b64encode(f"{settings.ZEST_CLIENT_ID}:{settings.ZEST_CLIENT_SECRET}".encode()).decode()
    req = urllib.request.Request(settings.ZEST_TOKEN_URL, data=b"grant_type=client_credentials", method="POST",
                                 headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with _open(req, "ZESt token") as resp:
        data = json.loads(resp.read().decode())
    _token["value"] = data["access_token"]
    _token["expires"] = time.time() + max(30, int(data.get("expires_in", 300)) - 60)
    return _token["value"]


def auth_headers(force=False):
    """The credential header for a ZESt call (also used by the status check)."""
    if _oauth():
        return {"Authorization": f"Bearer {_access_token(force)}"}
    if getattr(settings, "ZEST_API_TOKEN", ""):
        return {getattr(settings, "ZEST_AUTH_HEADER", "Authorization") or "Authorization": settings.ZEST_API_TOKEN}
    return {}


def fill_url(url, eid):
    return PLACEHOLDER.sub(lambda m: urllib.parse.quote(eid, safe=""), url)


def lookup(eid, _retry=True):
    """The employee's details, or None if ZESt has no such Employee ID."""
    url = getattr(settings, "ZEST_API_URL", "")
    if not url:
        raise NotConfigured()
    method = (getattr(settings, "ZEST_API_METHOD", "GET") or "GET").upper()
    headers = {"Accept": "application/json", **auth_headers()}
    data = None
    if PLACEHOLDER.search(url):
        url = fill_url(url, eid)
    elif method == "GET":
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"eid": eid})
    if method == "POST":
        data = json.dumps({"eid": eid}).encode()
        headers["Content-Type"] = "application/json"
    try:
        with _open(urllib.request.Request(url, data=data, headers=headers, method=method)) as resp:
            body = json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as exc:
        if exc.code == 401 and _oauth() and _retry:  # token revoked or expired early: fetch a new one once
            _access_token(force=True)
            return lookup(eid, _retry=False)
        if exc.code in (400, 404):
            return None
        log.error("ZESt lookup failed with HTTP %s", exc.code)
        raise
    if isinstance(body, list):  # a search endpoint that returns a list: take the first match
        body = body[0] if body else None
    found = parse(body) if body else None
    if found and found["employee_number"] and found["employee_number"].strip().upper() != eid.strip().upper():
        return None  # the directory answered about a different person: never fill the form with someone else's details
    return found if found and (found["first_name"] or found["last_name"] or found["email"]) else None
