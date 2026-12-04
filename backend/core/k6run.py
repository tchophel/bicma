"""Load test with k6, started by hand from Settings > Security scan > "k6 load test".

k6 runs inside the backend container (the binary is copied in by the Dockerfiles) against k6/load.js, which only loads public
pages and public GET endpoints: it never logs in or submits a complaint. Limits keep it gentle: only approved addresses
(the site, or the ZAP targets), 1 to 20 virtual users, 10 to 300 seconds, one test at a time.
"""
import json
import logging
import os
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.utils import timezone

from . import secscan, zapscan
from .models import SystemConfiguration

log = logging.getLogger(__name__)
SCRIPT = Path(__file__).resolve().parent.parent / "k6" / "load.js"
_lock = threading.Lock()


class K6Refused(Exception):
    """The request breaks a rule. The message is safe to show to the user."""


def _int(name, default, lo, hi):
    try:
        v = int(float(secscan._env(name) or default))
    except ValueError:
        v = default
    return max(lo, min(hi, v))


def settings():
    target = (secscan._env("LOADTEST_TARGET") or secscan._env("SITE_URL")).rstrip("/")
    return target, _int("LOADTEST_VUS", 5, 1, 20), _int("LOADTEST_DURATION", 60, 10, 300)


def _store(res):
    res["checked_at"] = timezone.now().isoformat()
    SystemConfiguration.objects.update_or_create(key="secscan_k6", defaults={"value": json.dumps(res), "description": "Last k6 load test"})


def _is_running():
    cur = secscan.last("k6")
    if not cur or cur.get("state") != "running":
        return False
    started = datetime.fromisoformat(cur["checked_at"])
    return timezone.now() - started < timedelta(seconds=settings()[2] + 240)  # a run that is older than this was cut off by a restart


def start():
    """Start the test in the background. Raises K6Refused when it must not run."""
    target, vus, secs = settings()
    if not target:
        raise K6Refused("Enter the address to test first (Edit settings).")
    base = zapscan._base(target)
    approved = {zapscan._base(t) for t in [secscan._env("SITE_URL"), *zapscan.allowed_targets()] if t}
    if base not in approved:
        raise K6Refused("That address is not approved. Use the site address, or add it to the approved targets of the OWASP ZAP settings.")
    if not SCRIPT.exists() or not _which_k6():
        raise K6Refused("k6 is not installed in this server image. Rebuild the backend image (see the Dockerfile) and redeploy.")
    with _lock:
        if _is_running():
            raise K6Refused("A load test is already running. Wait for it to finish.")
        _store({"state": "running", "counts": {}, "link": "", "items": [],
                "summary": f"Running: {vus} virtual users for {secs} seconds against {base}. This page updates when it finishes."})
    threading.Thread(target=_run, args=(base, vus, secs), daemon=True).start()


def _which_k6():
    from shutil import which
    return which("k6")


def _run(base, vus, secs):
    out = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    out.close()
    try:
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("K6_")}, "HOME": tempfile.gettempdir(), "K6_NO_USAGE_REPORT": "true"}  # k6 reads K6_* variables as its own options
        proc = subprocess.run(["k6", "run", "--quiet", "--no-color", "-e", f"BASE_URL={base}", "-e", f"VUS={vus}", "-e", f"DURATION={secs}s",
                               "--summary-export", out.name, str(SCRIPT)],
                              capture_output=True, text=True, timeout=secs + 180, env=env)
        raw = Path(out.name).read_text() if Path(out.name).stat().st_size else ""
        if not raw:  # no summary file: k6 could not run at all
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no output"]
            res = {"state": "error", "counts": {}, "link": "", "items": [], "summary": f"k6 could not run: {tail[0][:200]}"}
        else:
            res = secscan.k6_result(json.loads(raw))
            res["summary"] = f"{vus} users for {secs} s against {urlsplit(base).netloc}: " + res["summary"]  # exit code 99 = a threshold was crossed, already shown
    except subprocess.TimeoutExpired:
        res = {"state": "error", "counts": {}, "link": "", "items": [], "summary": "The load test took too long and was stopped."}
    except Exception as exc:  # never leave the card stuck on "running"
        log.exception("k6 run failed")
        res = {"state": "error", "counts": {}, "link": "", "items": [], "summary": f"The load test failed ({type(exc).__name__})."}
    finally:
        try:
            os.unlink(out.name)
        except OSError:
            pass
    _store(res)
