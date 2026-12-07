"""Reading Bhutan NDI proof results.

NDI POSTs the wallet's verification result to our webhook (accounts.views.NdiWebhookView). `persist(thread_id, payload)`
writes the disclosed attributes onto the matching NdiVerification row, which the sign-in status endpoint polls.
"""
import base64
import json
import logging

logger = logging.getLogger("ndi.result")


def _decode(raw):
    """Webhook/message body -> presentation-result dict. NDI wraps it as {"pattern": thid, "data": {...}}."""
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        try:
            obj = json.loads(base64.b64decode(raw).decode("utf-8"))
        except Exception:
            return {}
    if isinstance(obj, dict):
        data = obj.get("data")
        if isinstance(data, dict):
            obj = data
        elif isinstance(data, str):
            try:
                obj = json.loads(base64.b64decode(data).decode("utf-8"))
            except Exception:
                pass
    return obj if isinstance(obj, dict) else {}


def _attr_value(val):
    """Scalar out of a revealed attribute: a list of {"value": ...}, a dict, or a plain string."""
    if isinstance(val, list):
        val = val[0] if val else None
    if isinstance(val, dict):
        return val.get("value") or val.get("raw") or val.get("raw_value")
    return val


def _find_attr(obj, name):
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key == name:
                v = _attr_value(val)
                if v is not None:
                    return v
            found = _find_attr(val, name)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_attr(item, name)
            if found is not None:
                return found
    return None


def _is_validated(payload):
    blob = json.dumps(payload).lower()
    if any(s in blob for s in ("proofvalidated", "presentation_acked", '"verified":true', '"verified": true', 'verification_result":"true"')):
        return True
    return str(payload.get("verification_result", "")).lower() in ("proofvalidated", "true", "verified")


def normalize_payload(payload):
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        return payload["data"]
    return payload if isinstance(payload, dict) else {}


def persist(thread_id, payload):
    """Write a parsed result onto the NdiVerification row. Only a pending row can change."""
    from .models import NdiVerification
    payload = normalize_payload(payload)
    rec = NdiVerification.objects.filter(pk=thread_id, status="pending").first()
    if not rec:
        return
    if _is_validated(payload):
        rec.status = "verified"
        # The wallet discloses the staff Employee ID (EID). It is kept in the `cid` column, which now holds that identifier.
        rec.cid = str(_find_attr(payload, "EID") or "").strip()[:64]
        from .utils import iso_date
        rec.birth_date = iso_date(_find_attr(payload, "Date of Birth"))
        rec.appointment_date = iso_date(_find_attr(payload, "Date of Appointment"))
        rec.holder_did = str(payload.get("relationship_did") or payload.get("connection_id") or payload.get("holder_did") or "")[:200]
    elif any(s in json.dumps(payload).lower() for s in ("abandoned", "rejected", "declined", "failed")):
        rec.status = "failed"
    else:
        return
    rec.save()
    logger.info("NDI result stored for %s -> %s", thread_id[:8], rec.status)
