"""OWASP ZAP scans started from Settings > Security scan.

ZAP is the scanning engine; this module only drives its API, keeps the scope safe, and stores what it found:
  * approved targets only (ZAP_TARGET plus ZAP_ALLOWED_TARGETS); anything else is refused
  * active scanning (which sends attack traffic) only against ZAP_ACTIVE_TARGETS, which must be staging addresses typed in on purpose
  * excluded paths (ZAP_EXCLUDE, comma-separated regular expressions) are never visited
  * authenticated scans sign in once with the dedicated test account (ZAP_TEST_EMAIL / ZAP_TEST_PASSWORD) and give ZAP that session
One scan runs at a time; it runs in a background thread and writes its progress to the ZapScan row.
"""
import hashlib
import html
import logging
import threading
import time
from datetime import timedelta
from urllib.parse import urlsplit

import requests
from django.utils import timezone

from .models import ZapFinding, ZapScan
from .secscan import _env

log = logging.getLogger(__name__)

RISK_ORDER = {"High": 0, "Medium": 1, "Low": 2, "Informational": 3}
_live = set()  # scan ids whose thread is alive in this process
_lock = threading.Lock()


class ScanRefused(Exception):
    """The request breaks a scope rule. The message is safe to show to the user."""


def _split(value):
    return [v.strip() for v in (value or "").replace("\n", ",").split(",") if v.strip()]


def _base(url):
    p = urlsplit(url.strip())
    return f"{p.scheme}://{p.netloc}".lower()


def allowed_targets():
    return list(dict.fromkeys(_base(u) for u in [_env("ZAP_TARGET"), *_split(_env("ZAP_ALLOWED_TARGETS"))] if u))


def active_targets():
    return list(dict.fromkeys(_base(u) for u in _split(_env("ZAP_ACTIVE_TARGETS"))))


def settings_summary():
    return {"configured": bool(_env("ZAP_URL") and allowed_targets()), "allowed_targets": allowed_targets(), "active_targets": active_targets(),
            "exclusions": _split(_env("ZAP_EXCLUDE")), "authenticated_available": bool(_env("ZAP_TEST_EMAIL") and _env("ZAP_TEST_PASSWORD"))}


def validate(target, scan_type, authenticated, openapi_url, authorized):
    """Raise ScanRefused unless this scan is inside the approved scope."""
    if not _env("ZAP_URL"):
        raise ScanRefused("ZAP is not set up. Enter the ZAP address in Settings > Security scan > OWASP ZAP.")
    p = urlsplit((target or "").strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ScanRefused("Enter the target as a full address, for example https://staging.example.bt.")
    base = _base(target)
    if base not in allowed_targets():
        raise ScanRefused(f"{base} is not an approved target. Add it to Approved targets in Settings > Security scan > OWASP ZAP first.")
    if scan_type == "active":
        if base not in active_targets():
            raise ScanRefused(f"Active scanning sends attack traffic, so it is only allowed on staging addresses listed under Active scan targets. {base} is not listed.")
        if not authorized:
            raise ScanRefused("Confirm that you are authorised to run an active scan against this system.")
    if scan_type == "openapi":
        if not openapi_url or _base(openapi_url) != base:
            raise ScanRefused("Enter the address of the OpenAPI / Swagger file. It must be on the same site as the target.")
    if authenticated and not (_env("ZAP_TEST_EMAIL") and _env("ZAP_TEST_PASSWORD")):
        raise ScanRefused("Authenticated scanning needs the test account: enter its email and password in Settings > Security scan > OWASP ZAP.")


def create(user, target, scan_type, authenticated=False, openapi_url="", authorized=False, retest_of=None):
    validate(target, scan_type, authenticated, openapi_url, authorized)
    refresh_stale()
    if ZapScan.objects.filter(status__in=("queued", "running")).exists():
        raise ScanRefused("A scan is already running. Wait for it to finish or cancel it.")
    scan = ZapScan.objects.create(target=target.strip(), scan_type=scan_type, authenticated=bool(authenticated), openapi_url=(openapi_url or "").strip(),
                                  started_by=user, retest_of=retest_of, stage="Waiting to start")
    start(scan.id)
    return scan


def start(scan_id):
    with _lock:
        _live.add(scan_id)
    threading.Thread(target=_thread, args=(scan_id,), daemon=True, name=f"zap-{scan_id}").start()


def refresh_stale():
    """A scan still 'running' with no thread in this process (the backend restarted) can never finish: mark it failed."""
    for s in ZapScan.objects.filter(status__in=("queued", "running")):
        if s.id not in _live:
            ZapScan.objects.filter(pk=s.pk).update(status="failed", error="The scan was interrupted because the server restarted. Start it again.", finished_at=timezone.now(), stage="Interrupted")


# ---- ZAP API -------------------------------------------------------------------------------------------------

class Zap:
    def __init__(self):
        self.base = _env("ZAP_URL").rstrip("/")
        self.key = _env("ZAP_API_KEY")

    def call(self, path, **params):
        params["apikey"] = self.key
        r = requests.get(f"{self.base}{path}", params={k: v for k, v in params.items() if v is not None}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"ZAP answered {r.status_code} for {path.split('/')[-2]}: {r.text[:200]}")
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text


def _cancelled(scan_id):
    return ZapScan.objects.filter(pk=scan_id, status="cancelled").exists()


def _progress(scan_id, stage, progress):
    ZapScan.objects.filter(pk=scan_id).exclude(status="cancelled").update(stage=stage, progress=progress)


def _login_cookie(target):
    """Sign in once with the test account and return the Cookie header value for ZAP to send."""
    s = requests.Session()
    s.get(f"{target}/api/auth/csrf/", timeout=30)
    token = s.cookies.get("csrftoken", "")
    r = s.post(f"{target}/api/auth/login/", json={"email": _env("ZAP_TEST_EMAIL"), "password": _env("ZAP_TEST_PASSWORD")},
               headers={"X-CSRFToken": token, "Referer": target + "/", "Origin": target}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"The test account could not sign in (HTTP {r.status_code}). Check the test email and password.")
    return "; ".join(f"{c.name}={c.value}" for c in s.cookies)


def _wait(zap, scan_id, status_path, scan_ref, stage, lo, hi, deadline, stop_path):
    """Poll a spider / active scan until it reports 100 or the deadline passes."""
    while True:
        if _cancelled(scan_id):
            zap.call(stop_path, scanId=scan_ref)
            return False
        pct = int(zap.call(status_path, scanId=scan_ref).get("status", 0))
        _progress(scan_id, f"{stage} ({pct}%)", lo + (hi - lo) * pct // 100)
        if pct >= 100:
            return True
        if time.time() > deadline:
            zap.call(stop_path, scanId=scan_ref)
            return True
        time.sleep(3)


def _fingerprint(f):
    path = urlsplit(f.get("url", "")).path
    return hashlib.sha1("|".join([f.get("pluginId", ""), f.get("alert", ""), f.get("method", ""), path, f.get("param", "")]).encode()).hexdigest()


def _run(scan):
    zap = Zap()
    target = _base(scan.target)
    deadline = time.time() + int(_env("ZAP_MAX_MINUTES") or 45) * 60
    _progress(scan.id, "Preparing ZAP", 2)
    zap.call("/JSON/core/action/newSession/", name=f"cms-{scan.id}", overwrite="true")
    ctx = "cms-scan"
    zap.call("/JSON/context/action/newContext/", contextName=ctx)
    zap.call("/JSON/context/action/includeInContext/", contextName=ctx, regex=f"{target}.*")
    for rx in _split(_env("ZAP_EXCLUDE")):
        zap.call("/JSON/context/action/excludeFromContext/", contextName=ctx, regex=rx)
        zap.call("/JSON/spider/action/excludeFromScan/", regex=rx)
        zap.call("/JSON/ascan/action/excludeFromScan/", regex=rx)
    if scan.authenticated:
        _progress(scan.id, "Signing in with the test account", 5)
        cookie = _login_cookie(target)
        zap.call("/JSON/replacer/action/addRule/", description="cms-test-session", enabled="true", matchType="REQ_HEADER",
                 matchString="Cookie", matchRegex="false", replacement=cookie, initiators="")
    if scan.scan_type == "openapi":
        _progress(scan.id, "Reading the API definition", 10)
        zap.call("/JSON/openapi/action/importUrl/", url=scan.openapi_url, hostOverride=urlsplit(target).netloc)
    _progress(scan.id, "Crawling the site", 12)
    sp = zap.call("/JSON/spider/action/scan/", url=scan.target, contextName=ctx, recurse="true")
    if not _wait(zap, scan.id, "/JSON/spider/view/status/", sp.get("scan"), "Crawling the site", 12, 40, min(deadline, time.time() + 600), "/JSON/spider/action/stop/"):
        return "cancelled"
    if scan.scan_type == "active":
        ctx_id = zap.call("/JSON/context/view/context/", contextName=ctx)["context"]["id"]
        _progress(scan.id, "Active scan", 42)
        a = zap.call("/JSON/ascan/action/scan/", url=scan.target, recurse="true", inScopeOnly="true", contextId=ctx_id)
        if not _wait(zap, scan.id, "/JSON/ascan/view/status/", a.get("scan"), "Active scan", 42, 90, deadline, "/JSON/ascan/action/stop/"):
            return "cancelled"
    _progress(scan.id, "Finishing the passive checks", 92)
    for _ in range(120):
        if int(zap.call("/JSON/pscan/view/recordsToScan/").get("recordsToScan", 0)) == 0 or _cancelled(scan.id):
            break
        time.sleep(2)
    if _cancelled(scan.id):
        return "cancelled"
    _progress(scan.id, "Collecting the results", 96)
    alerts, start = [], 0
    while True:
        page = zap.call("/JSON/core/view/alerts/", baseurl=target, start=start, count=500).get("alerts", [])
        alerts += page
        if len(page) < 500:
            break
        start += 500
    try:
        report = zap.call("/OTHER/core/other/htmlreport/")
    except Exception:  # the HTML report is a convenience; the findings are what matter
        report = ""
    _store(scan, alerts, report if isinstance(report, str) else "")
    return "completed"


def _store(scan, alerts, report):
    rows = []
    for a in alerts:
        rows.append(ZapFinding(scan=scan, fingerprint=_fingerprint(a), alert=a.get("alert", "")[:300], risk=a.get("risk", "Informational"),
                               confidence=a.get("confidence", ""), url=a.get("url", "")[:1000], method=a.get("method", ""), param=a.get("param", "")[:200],
                               evidence=a.get("evidence", ""), description=a.get("description", ""), solution=a.get("solution", ""),
                               reference=a.get("reference", ""), cwe=str(a.get("cweid", "")).replace("-1", ""), plugin_id=str(a.get("pluginId", ""))))
    # a retest closes what is gone and reopens what is still there
    if scan.retest_of_id:
        before = {f.fingerprint: f for f in scan.retest_of.findings.all()}
        now = {r.fingerprint for r in rows}
        for r in rows:
            old = before.get(r.fingerprint)
            if old and old.status in ("fixed", "accepted"):
                r.reopened = old.status == "fixed"
                if old.status == "accepted":
                    r.status, r.note = "accepted", old.note
        for fp, old in before.items():
            if old.status == "fixed" and fp not in now:
                ZapFinding.objects.filter(pk=old.pk).update(status="verified")
    ZapFinding.objects.bulk_create(rows)
    counts = {k: 0 for k in RISK_ORDER}
    for r in rows:
        counts[r.risk] = counts.get(r.risk, 0) + 1
    ZapScan.objects.filter(pk=scan.pk).update(counts=counts, html_report=report)


def _thread(scan_id):
    try:
        ZapScan.objects.filter(pk=scan_id, status="queued").update(status="running", stage="Starting")
        scan = ZapScan.objects.get(pk=scan_id)
        outcome = _run(scan)
        if outcome == "completed":
            ZapScan.objects.filter(pk=scan_id).update(status="completed", stage="Finished", progress=100, finished_at=timezone.now())
        else:
            ZapScan.objects.filter(pk=scan_id).update(status="cancelled", stage="Cancelled", finished_at=timezone.now())
    except Exception as exc:
        log.exception("ZAP scan %s failed", scan_id)
        ZapScan.objects.filter(pk=scan_id).update(status="failed", error=str(exc)[:500], stage="Failed", finished_at=timezone.now())
    finally:
        with _lock:
            _live.discard(scan_id)


# ---- reports -------------------------------------------------------------------------------------------------

def findings_json(scan):
    return {"id": str(scan.id), "target": scan.target, "type": scan.scan_type, "authenticated": scan.authenticated, "status": scan.status,
            "started": scan.created_at.isoformat(), "finished": scan.finished_at.isoformat() if scan.finished_at else None, "counts": scan.counts,
            "findings": [{"alert": f.alert, "risk": f.risk, "confidence": f.confidence, "url": f.url, "method": f.method, "param": f.param, "cwe": f.cwe,
                          "status": f.status, "note": f.note, "description": f.description, "solution": f.solution, "reference": f.reference}
                         for f in sorted(scan.findings.all(), key=lambda f: RISK_ORDER.get(f.risk, 4))]}


def report_pdf(scan, by=""):
    import io
    from pathlib import Path
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    e = lambda v: html.escape(str(v or ""))
    st = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=st["BodyText"], fontSize=8, leading=10)
    assets = Path(__file__).resolve().parent / "assets"

    def logo(name, h=58):
        path = assets / name
        if not path.exists():
            return ""
        img = Image(str(path))
        img.drawHeight, img.drawWidth = h, h * img.imageWidth / img.imageHeight
        return img

    centred = ParagraphStyle("centred", parent=st["Normal"], alignment=TA_CENTER, leading=14)
    title = ParagraphStyle("title", parent=st["Title"], fontSize=19, leading=23, spaceAfter=4)
    now = timezone.localtime()
    header = Table([[logo("bicma-logo.png"), [Paragraph("OWASP ZAP security scan report", title),
                    Paragraph(f"<b>Date:</b> {now:%d %B %Y}, {now:%H:%M}" + (f"<br/>Made for {e(by)}" if by else ""), centred)], logo("bhutan-emblem.png")]],
                   colWidths=[90, 360, 90])
    header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (2, 0), (2, 0), "RIGHT"), ("LINEBELOW", (0, 0), (-1, 0), 0.75, colors.grey), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
    kind = dict(ZapScan.TYPES).get(scan.scan_type, scan.scan_type) + (", signed in as the test account" if scan.authenticated else "")
    finds = sorted(scan.findings.all(), key=lambda f: RISK_ORDER.get(f.risk, 4))
    flow = [header, Spacer(1, 12),
            Paragraph(f"<b>Target:</b> {e(scan.target)}<br/><b>Scan:</b> {e(kind)}<br/><b>Run:</b> {timezone.localtime(scan.created_at):%d %B %Y %H:%M} ({e(scan.status)})<br/>"
                      f"<b>Alerts:</b> " + ", ".join(f"{n} {k.lower()}" for k, n in scan.counts.items()), st["Normal"]), Spacer(1, 10)]
    if not finds:
        flow.append(Paragraph("No alerts were found.", st["Heading2"]))
    else:
        rows = [[Paragraph(f"<b>{h}</b>", small) for h in ("Risk", "Alert", "Where", "What to do", "Status")]]
        for f in finds:
            rows.append([Paragraph(e(f.risk), small), Paragraph(f"{e(f.alert)}" + (f"<br/>(CWE-{e(f.cwe)})" if f.cwe else ""), small),
                         Paragraph(f"{e(f.method)} {e(f.url)[:90]}" + (f"<br/>parameter: {e(f.param)}" if f.param else ""), small),
                         Paragraph(e(f.solution)[:400], small), Paragraph(e(f.get_status_display()), small)])
        t = Table(rows, colWidths=[48, 120, 140, 180, 52], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        flow += [Paragraph("Alerts, highest risk first", st["Heading2"]), t]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title="ZAP security scan report", leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36).build(flow)
    return buf.getvalue()
