"""Automated security and quality checks shown in Settings > Security scan.

Each check reads the result of a tool the team already runs and turns it into one state: ok, issues, error or
not_configured. They are re-checked every day by the scheduler, and the Administrators get a notification when a check
newly finds issues. Address and credentials are typed into Settings (.env works as a fallback):

  Dependencies   built in (OSV, see depscan.py), nothing to set up
  CI build       GitLab: GITLAB_URL, GITLAB_PROJECT=group/subgroup/name, GITLAB_TOKEN (read_api)
                 or GitHub: GITHUB_REPO=owner/name   [GITHUB_TOKEN for a private repository]. GitLab wins when both are set.
  SonarQube      SONARQUBE_URL, SONARQUBE_PROJECT, SONARQUBE_TOKEN
  OWASP ZAP      ZAP_URL, ZAP_TARGET (the address ZAP scanned), ZAP_API_KEY
"""
import base64
import logging
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from django.utils import timezone

from .models import SystemConfiguration

log = logging.getLogger(__name__)

CHECKS = [
    ("dependencies", "Dependency vulnerabilities", "Known vulnerabilities in the packages the system is built from (OSV database)."),
    ("ci", "CI pipeline", "Result of the latest build and test run (GitLab CI, or GitHub Actions)."),
    ("sonarqube", "SonarQube", "Code quality gate, bugs and security hotspots."),
    ("django", "Server settings", "Django's own deployment security check: debug mode, secret key, HTTPS and cookie settings."),
    ("headers", "Website security headers", "Whether the live site sends the headers that protect browsers (HTTPS, HSTS, CSP, frame and sniffing protection)."),
    ("gitlab", "GitLab security alerts", "Exposed secrets, vulnerable dependencies and code (SAST) findings reported by GitLab for the project."),
    ("k6", "k6 load test", "Result of the latest k6 load test run by the GitLab pipeline: failed requests and response time."),
]
SETUP = {
    "dependencies": "",
    "ci": "Enter the GitLab address, project path and an access token (or a GitHub repository) to turn this check on.",
    "sonarqube": "Enter the SonarQube address, project key and token to turn this check on.",
    "django": "",
    "headers": "Enter the public address of the site to turn this check on.",
    "github": "Enter the GitHub repository and an access token (with read access to security alerts) in the CI pipeline settings to turn this check on.",
    "gitlab": "Enter the GitLab address, project path and an access token (read_api) to turn this check on.",
    "k6": "Enter the GitLab address, project path and an access token (read_api). The pipeline's k6 job writes the result this card shows.",
}


# What each check needs: (setting name, label, secret?). Typed into Settings; a value in .env is used when none is saved there.
FIELDS = {
    "ci": [("GITLAB_URL", "GitLab address", False, "https://code.neyduetewa.gov.bt"), ("GITLAB_PROJECT", "GitLab project path (group/subgroup/name)", False, "govtech/fy-26-27/bicma-complaint-system/bicma"),
           ("GITLAB_TOKEN", "GitLab access token (read_api)", True, ""),
           ("GITHUB_REPO", "GitHub repository (owner/name)", False, "tchophel/bicma"), ("GITHUB_TOKEN", "Access token (only for a private repository)", True, "")],
    "sonarqube": [("SONARQUBE_URL", "SonarQube address", False, "https://sonar.example.bt"), ("SONARQUBE_PROJECT", "Project key", False, ""), ("SONARQUBE_TOKEN", "Access token", True, "")],
    "zap": [("ZAP_URL", "ZAP address", False, "http://zap:8080"), ("ZAP_TARGET", "Address ZAP scans (the site)", False, "https://cms.example.bt"), ("ZAP_API_KEY", "ZAP API key", True, ""),
            ("ZAP_ALLOWED_TARGETS", "More approved targets (comma-separated)", False, "https://staging.example.bt"),
            ("ZAP_ACTIVE_TARGETS", "Active scan targets: staging only (comma-separated)", False, "https://staging.example.bt"),
            ("ZAP_EXCLUDE", "Never scan these paths (comma-separated patterns)", False, ".*/logout.*,.*/api/admin/.*"),
            ("ZAP_TEST_EMAIL", "Test account email (for signed-in scans)", False, ""), ("ZAP_TEST_PASSWORD", "Test account password", True, "")],
    "gitlab": [("GITLAB_URL", "GitLab address", False, "https://code.neyduetewa.gov.bt"), ("GITLAB_PROJECT", "GitLab project path (group/subgroup/name)", False, "govtech/fy-26-27/bicma-complaint-system/bicma"),
               ("GITLAB_TOKEN", "GitLab access token (read_api)", True, "")],
    "k6": [("GITLAB_URL", "GitLab address", False, "https://code.neyduetewa.gov.bt"), ("GITLAB_PROJECT", "GitLab project path (group/subgroup/name)", False, "govtech/fy-26-27/bicma-complaint-system/bicma"),
           ("GITLAB_TOKEN", "GitLab access token (read_api)", True, "")],
    "headers": [("SITE_URL", "Public address of the site", False, "https://cms.example.bt")],
}


def _saved():
    raw = SystemConfiguration.get("secscan_config", "")
    return json.loads(raw) if raw else {}


def _env(k):
    return (_saved().get(k) or os.environ.get(k, "")).strip()


def save_config(check, values):
    """Store what the Administrator typed. A blank secret keeps the saved one; other blanks clear the setting."""
    cfg = _saved()
    for name, _label, secret, _ph in FIELDS[check]:
        if name not in values:
            continue
        v = str(values[name]).strip()
        if secret and not v:
            continue
        if v:
            cfg[name] = v
        else:
            cfg.pop(name, None)
    SystemConfiguration.objects.update_or_create(key="secscan_config", defaults={"value": json.dumps(cfg), "description": "Security check settings"})


def fields_for(check):
    cfg = _saved()
    return [{"key": n, "label": l, "secret": sec, "placeholder": ph,
             "value": "" if sec else (cfg.get(n) or os.environ.get(n, "")), "set": bool(cfg.get(n) or os.environ.get(n))}
            for n, l, sec, ph in FIELDS.get(check, [])]


def configured(key):
    return {"dependencies": True, "ci": bool(_env("GITLAB_PROJECT") or _env("GITHUB_REPO")), "sonarqube": bool(_env("SONARQUBE_URL") and _env("SONARQUBE_PROJECT")),
            "django": True,
            "headers": bool(_env("SITE_URL")), "github": bool(_env("GITHUB_REPO") and _env("GITHUB_TOKEN")),
            "gitlab": bool(_env("GITLAB_PROJECT") and _env("GITLAB_TOKEN")), "k6": bool(_env("GITLAB_PROJECT") and _env("GITLAB_TOKEN"))}[key]


def _json(url, headers=None):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=20).read())


def _dependency_items(findings):
    """One line per vulnerability, with the fix written out, in the same form as the SonarQube and server-settings lists."""
    items = []
    for f in findings:
        pkg = f"{f['package']} {f['version']}"
        if f["fixed_in"]:
            how = (f"Upgrade {f['package']} from {f['version']} to {f['fixed_in']} or later (one upgrade fixes every issue in this package): {f['fix']}. "
                   f"Then run the tests and rebuild the images.")
            verdict = "auto"  # the Solve button opens a pull request that makes this upgrade
        else:
            how = (f"No fixed version of {f['package']} has been published yet. Read the advisory, then either avoid the affected feature, "
                   f"replace the package, or accept the risk until a fix is released.")
            verdict = "decide"
        extra = f" ({', '.join(f['aliases'])})" if f.get("aliases") else ""
        items.append({"verdict": verdict, "how": how, "severity": f["severity"], "type": "DEPENDENCY", "file": f"{pkg} · {f['ecosystem']}", "line": 0,
                      "message": f"{f['id']}{extra}: {f['summary'] or 'Known vulnerability'}", "rule": f["id"], "link": f"https://osv.dev/vulnerability/{f['id']}"})
    return items


def _dependencies():
    from . import depscan
    r = depscan.run()
    n = len(r["findings"])
    return {"state": "issues" if n else "ok", "counts": r["counts"], "link": "", "items": _dependency_items(r["findings"]),
            "packages": r.get("checked", []),
            "summary": f"{n} known {'vulnerability' if n == 1 else 'vulnerabilities'} in {r['packages']} packages" if n else f"No known vulnerabilities in {r['packages']} packages"}


def _gitlab_ci():
    base = (_env("GITLAB_URL") or "https://gitlab.com").rstrip("/")
    project = urllib.parse.quote(_env("GITLAB_PROJECT").strip("/"), safe="")
    h = {"PRIVATE-TOKEN": _env("GITLAB_TOKEN")} if _env("GITLAB_TOKEN") else {}
    runs = _json(f"{base}/api/v4/projects/{project}/pipelines?per_page=1&order_by=id&sort=desc", h)
    if not runs:
        return {"state": "error", "summary": "No pipeline run found yet", "counts": {}, "link": ""}
    r = runs[0]
    name = f"Pipeline #{r.get('iid') or r['id']} on {r.get('ref', '')}"
    status = r.get("status", "")
    link = r.get("web_url", "")
    if status in ("success", "passed"):
        return {"state": "ok", "summary": f"{name}: success", "counts": {}, "link": link}
    if status in ("created", "waiting_for_resource", "preparing", "pending", "running", "scheduled"):
        return {"state": "ok", "summary": f"{name}: {status}", "counts": {}, "link": link}
    if status in ("canceled", "skipped", "manual"):
        return {"state": "ok", "summary": f"{name}: {status}", "counts": {}, "link": link}
    return {"state": "issues", "summary": f"{name}: {status}", "counts": {}, "link": link}


def _ci():
    if _env("GITLAB_PROJECT"):
        return _gitlab_ci()
    h = {"Accept": "application/vnd.github+json"}
    if _env("GITHUB_TOKEN"):
        h["Authorization"] = f"Bearer {_env('GITHUB_TOKEN')}"
    runs = _json(f"https://api.github.com/repos/{_env('GITHUB_REPO')}/actions/runs?per_page=1", h).get("workflow_runs", [])
    if not runs:
        return {"state": "error", "summary": "No pipeline run found yet", "counts": {}, "link": ""}
    r = runs[0]
    name = f"{r.get('name', 'Pipeline')} on {r.get('head_branch', '')}"
    if r["status"] != "completed":
        return {"state": "ok", "summary": f"{name}: running", "counts": {}, "link": r["html_url"]}
    good = r["conclusion"] == "success"
    return {"state": "ok" if good else "issues", "summary": f"{name}: {r['conclusion']}", "counts": {}, "link": r["html_url"]}


# What to do about each SonarQube rule. verdict: "auto" = the Solve button can fix it, "decide" = needs a person's choice,
# "safe" = not a real problem here, mark it Safe/Accepted in SonarQube. Matched on the rule number (S6505 is the same for docker and GitHub files).
RULE_HELP = {
    "S9011": ("auto", "Add type=\"button\" or type=\"submit\" to the button."),
    "S9383": ("auto", "Put void in front of the call, or add .catch() so a failure is handled."),
    "S6443": ("auto", "Do not pass the state variable to its own setter. Keep a copy of the old value first."),
    "S6470": ("decide", "COPY . . can copy secrets into the image. A .dockerignore keeps .env, .git and keys out (added). If it is in place, mark this issue Safe in SonarQube."),
    "S8543": ("decide", "Packages are installed without a lock file. Use npm ci with package-lock.json so exact versions are installed."),
    "S8544": ("decide", "Packages are installed without locked versions. Create a pinned lock file for the Python packages (pip-compile --generate-hashes) and install with --require-hashes, or accept the risk."),
    "S8541": ("decide", "--only-binary :all: stops build scripts from running, but nats-py 2.9.0 has no pre-built wheel. Upgrade nats-py to a version that has one, then add the flag, or accept the risk."),
    "S6505": ("decide", "npm install scripts can run code. Add --ignore-scripts when the build does not need them. Some tools do need them (Claude's installer), so accept those."),
    "S6471": ("decide", "The container runs as root. Add a USER line for a normal user. The production backend already does; for nginx use the nginx-unprivileged image. Development images can be accepted."),
    "S2068": ("safe", "False alarm: the text is the name of a rate-limit rule, not a password. Mark this issue Safe in SonarQube."),
    "S6865": ("decide", "Set automountServiceAccountToken: false on the pod (done in k8s/)."),
    "S6864": ("decide", "Set a memory limit on the container (done in k8s/)."),
    "S6870": ("decide", "Set an ephemeral-storage limit on the container (done in k8s/)."),
    "S7630": ("auto", "Do not put workflow inputs straight into a command. Pass them through an environment variable."),
}


def rule_help(rule):
    return RULE_HELP.get(rule.split(":")[-1], ("decide", "Open the issue in SonarQube. It explains the risk and how to fix it."))


def _sonarqube():
    base, proj = _env("SONARQUBE_URL").rstrip("/"), urllib.parse.quote(_env("SONARQUBE_PROJECT"))
    h = {"Authorization": "Basic " + base64.b64encode(f"{_env('SONARQUBE_TOKEN')}:".encode()).decode()}
    gate = _json(f"{base}/api/qualitygates/project_status?projectKey={proj}", h)["projectStatus"]
    meas = _json(f"{base}/api/measures/component?component={proj}&metricKeys=bugs,vulnerabilities,security_hotspots,code_smells", h)
    counts = {m["metric"]: int(float(m.get("value", 0))) for m in meas["component"]["measures"]}
    bad = gate["status"] != "OK" or counts.get("vulnerabilities", 0) or counts.get("bugs", 0)
    items = []
    if bad:  # the actual bugs and vulnerabilities, most serious first, so they can be fixed from the list
        found = _json(f"{base}/api/issues/search?componentKeys={proj}&types=BUG,VULNERABILITY&resolved=false&ps=200&s=SEVERITY&asc=false", h)
        order = {"BLOCKER": 0, "CRITICAL": 1, "MAJOR": 2, "MINOR": 3, "INFO": 4}
        for i in sorted(found.get("issues", []), key=lambda i: order.get(i["severity"], 5)):
            verdict, how = rule_help(i["rule"])
            items.append({"verdict": verdict, "how": how, "severity": i["severity"], "type": i["type"], "file": i["component"].split(":", 1)[-1], "line": i.get("line") or 0,
                          "message": i["message"], "rule": i["rule"], "link": f"{base}/project/issues?id={proj}&open={urllib.parse.quote(i['key'])}"})
    seen, unique = set(), []
    for it in items:
        k = (it["file"], it["line"], it["rule"], it["message"])
        if k not in seen:
            seen.add(k)
            unique.append(it)
    items = unique
    return {"state": "issues" if bad else "ok", "counts": counts, "link": f"{base}/dashboard?id={proj}", "items": items,
            "summary": f"Quality gate {gate['status'].lower()}: {counts.get('bugs', 0)} bugs, {counts.get('vulnerabilities', 0)} vulnerabilities, {counts.get('security_hotspots', 0)} hotspots"}


_DEPLOY_CHECK = (
    "import json, django; django.setup()\n"
    "from django.core.checks import run_checks\n"
    "print(json.dumps([[m.id, m.level, m.msg, m.hint or ''] for m in run_checks(include_deployment_checks=True) if m.level >= 30 and not m.is_silenced()]))"
)


def _deploy_messages():
    """Django's deployment check as [(id, level, message, hint)]. A development server (DJANGO_DEBUG=1) is not what goes live, so there
    the check is run again the way the deployed server runs (DJANGO_DEBUG=0): it then reports the real settings, not development ones."""
    from django.conf import settings
    if settings.DEBUG:
        import json
        import os
        import subprocess
        import sys
        try:
            out = subprocess.run([sys.executable, "-c", _DEPLOY_CHECK], env={**os.environ, "DJANGO_DEBUG": "0"}, capture_output=True, text=True, timeout=60, check=True)
            return [tuple(m) for m in json.loads(out.stdout.strip().splitlines()[-1])], True
        except Exception:  # could not run the production profile: fall back to the live (development) settings
            log.warning("Could not run the deployment check in production mode")
    from django.core.checks import run_checks
    return [(m.id, m.level, m.msg, m.hint or "") for m in run_checks(include_deployment_checks=True) if m.level >= 30 and not m.is_silenced()], False


def _django():
    """Django's `check --deploy`, judged the way the deployed server runs. Warnings here are real configuration weaknesses."""
    msgs, production_profile = _deploy_messages()
    counts = {"errors": sum(m[1] >= 40 for m in msgs), "warnings": sum(m[1] < 40 for m in msgs)}
    items = [{"verdict": "decide", "how": (m[3] or "See the Django deployment checklist."), "severity": "CRITICAL" if m[1] >= 40 else "MAJOR", "type": "SETTING",
              "file": "config/settings.py", "line": 0, "message": m[2], "rule": m[0], "link": ""} for m in msgs]
    n = len(msgs)
    note = " (checked as the deployed server runs, with debug off)" if production_profile else ""
    return {"state": "issues" if n else "ok", "counts": counts, "link": "", "items": items,
            "summary": (f"{n} server setting{'s' if n != 1 else ''} to fix" if n else "Server settings pass Django's deployment check") + note}


def _headers():
    """Fetch the public site and look for the standard protective headers."""
    url = _env("SITE_URL")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    req = urllib.request.Request(url, headers={"User-Agent": "security-check"})
    try:
        resp = urllib.request.urlopen(req, timeout=20)
    except urllib.error.HTTPError as exc:  # a 4xx page still carries headers
        resp = exc
    h = {k.lower(): v for k, v in resp.headers.items()}
    problems = []

    def need(ok, message, how, sev="MAJOR"):
        if not ok:
            problems.append({"verdict": "decide", "how": how, "severity": sev, "type": "HEADER", "file": url, "line": 0, "message": message, "rule": "header", "link": ""})
    need(url.startswith("https://"), "The site is not served over HTTPS", "Serve the site over HTTPS only and redirect plain http to https.", "CRITICAL")
    need("strict-transport-security" in h, "Strict-Transport-Security (HSTS) header is missing", "Add Strict-Transport-Security: max-age=31536000; includeSubDomains to the web server.")
    need(h.get("x-content-type-options", "").lower() == "nosniff", "X-Content-Type-Options: nosniff is missing", "Add the header X-Content-Type-Options: nosniff.", "MINOR")
    need("x-frame-options" in h or "frame-ancestors" in h.get("content-security-policy", ""), "Clickjacking protection is missing", "Add X-Frame-Options: DENY or a CSP frame-ancestors rule.")
    need("content-security-policy" in h, "Content-Security-Policy header is missing", "Add a Content-Security-Policy that limits where scripts and other content may load from.")
    need("referrer-policy" in h, "Referrer-Policy header is missing", "Add Referrer-Policy: strict-origin-when-cross-origin.", "MINOR")
    need("server" not in h or not any(c.isdigit() for c in h["server"]), "The Server header shows the software version", "Hide the version (nginx: server_tokens off).", "MINOR")
    n = len(problems)
    return {"state": "issues" if n else "ok", "counts": {"missing": n}, "link": "", "items": problems,
            "summary": f"{n} security header problem{'s' if n != 1 else ''} on {url}" if n else f"All the standard security headers are present on {url}"}


GITHUB_ALERTS = {
    "secrets": ("Secret scanning alerts", "secret-scanning", "Secret scanning alerts: Read"),
    "dependabot": ("Dependabot alerts", "dependabot", "Dependabot alerts: Read"),
    "code": ("Code scanning alerts", "code-scanning", "Code scanning alerts: Read"),
}


def _github_fix(label, code, repo):
    """Plain-language steps for an alert type GitHub would not show, written from the answer GitHub gave."""
    title, _, perm = GITHUB_ALERTS[label]
    settings_page = f"https://github.com/{repo}/settings/security_analysis"
    if code == 401:
        how = "GitHub does not accept the access token (wrong, expired or revoked). Create a new token and save it under Edit settings."
        link = "https://github.com/settings/personal-access-tokens"
    elif code == 404:
        how = (f"{title} are not switched on for this repository, or the repository name is wrong. Open the repository's Settings > Code security "
               f"and turn the feature on (private repositories may need GitHub Code Security / Secret Protection), then check again.")
        link = settings_page
    else:  # 403 and anything else: the token is not allowed to read them
        how = (f"The token is not allowed to read {title.lower()}. Create a fine-grained token for this repository with the permission \"{perm}\" "
               f"(or a classic token with the security_events scope), save it under Edit settings, and check again. "
               f"If it still fails, make sure the feature is switched on in the repository's Settings > Code security.")
        link = "https://github.com/settings/personal-access-tokens"
    return {"verdict": "decide", "how": how, "severity": "MAJOR", "type": "ACCESS", "file": title, "line": 0,
            "message": f"GitHub answered {code}, so these alerts cannot be checked yet.", "rule": f"github-{label}-{code}", "link": link}


def _github():
    h = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {_env('GITHUB_TOKEN')}", "X-GitHub-Api-Version": "2022-11-28"}
    repo = _env("GITHUB_REPO")
    counts, notes, items = {}, [], []
    for label, (_, path, _) in GITHUB_ALERTS.items():
        try:
            counts[label] = len(_json(f"https://api.github.com/repos/{repo}/{path}/alerts?state=open&per_page=100", h))
        except urllib.error.HTTPError as exc:  # 404/403 = feature off or token lacks permission
            notes.append(f"{label} alerts unavailable (GitHub answered {exc.code}" + {401: ": the access token is missing or wrong", 403: ": the token needs read access to security alerts", 404: ": repository not found or the token cannot see it"}.get(exc.code, "") + ")")
            items.append(_github_fix(label, exc.code, repo))
    if not counts:
        return {"state": "error", "counts": {}, "link": "", "items": items, "summary": "; ".join(notes)}
    total = sum(counts.values())
    text = f"{counts.get('secrets', 0)} exposed secrets, {counts.get('dependabot', 0)} dependency alerts, {counts.get('code', 0)} code alerts"
    return {"state": "issues" if total else "ok", "counts": counts, "link": f"https://github.com/{repo}/security", "items": items,
            "summary": text + (f" ({'; '.join(notes)})" if notes else "")}


# ---- GitLab: security alerts and the k6 load test ---------------------------------------------------------------

def _gl_get(path, raw=False):
    base = (_env("GITLAB_URL") or "https://gitlab.com").rstrip("/")
    project = urllib.parse.quote(_env("GITLAB_PROJECT").strip("/"), safe="")
    req = urllib.request.Request(f"{base}/api/v4/projects/{project}{path}", headers={"PRIVATE-TOKEN": _env("GITLAB_TOKEN")})
    body = urllib.request.urlopen(req, timeout=30).read()
    return body if raw else json.loads(body)


def _gl_project_link():
    return f"{(_env('GITLAB_URL') or 'https://gitlab.com').rstrip('/')}/{_env('GITLAB_PROJECT').strip('/')}"


def _gl_latest_jobs():
    """The jobs of the newest pipeline on the default branch, as (pipeline, jobs)."""
    branch = _gl_get("").get("default_branch") or "main"
    pipes = _gl_get(f"/pipelines?ref={urllib.parse.quote(branch)}&per_page=1&order_by=id&sort=desc")
    if not pipes:
        return None, []
    return pipes[0], _gl_get(f"/pipelines/{pipes[0]['id']}/jobs?per_page=100")


# The reports GitLab's security templates (SAST, Secret-Detection, Dependency-Scanning) save in the pipeline.
GL_REPORTS = {"secrets": "gl-secret-detection-report.json", "dependencies": "gl-dependency-scanning-report.json", "code": "gl-sast-report.json"}


def _gitlab():
    """Open security findings. Uses GitLab's vulnerability list (GitLab Ultimate); on other plans it reads the report files the
    pipeline's security jobs saved."""
    counts, items, source = {"secrets": 0, "dependencies": 0, "code": 0}, [], "the GitLab vulnerability list"
    kind = {"secret_detection": "secrets", "dependency_scanning": "dependencies", "sast": "code"}
    try:
        page = 1
        while page <= 5:
            rows = _gl_get(f"/vulnerability_findings?state=detected&per_page=100&page={page}")
            for v in rows:
                counts[kind.get(v.get("report_type"), "code")] += 1
                items.append({"verdict": "decide", "how": "Open the finding in GitLab (Secure > Vulnerability report), fix it or dismiss it with a reason.",
                              "severity": (v.get("severity") or "unknown").upper(), "type": (v.get("report_type") or "").upper(),
                              "file": (v.get("location") or {}).get("file", v.get("name", "")), "line": (v.get("location") or {}).get("start_line", 0) or 0,
                              "message": v.get("name") or "Finding", "rule": str(v.get("id", "")), "link": ""})
            if len(rows) < 100:
                break
            page += 1
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise
        # Not on Ultimate (or the feature is off): read the pipeline's own security report files instead.
        source, found = "the latest pipeline's security reports", False
        pipe, jobs = _gl_latest_jobs()
        for label, fname in GL_REPORTS.items():
            for j in jobs:
                if not j.get("artifacts_file") and not j.get("artifacts"):
                    continue
                try:
                    data = json.loads(_gl_get(f"/jobs/{j['id']}/artifacts/{fname}", raw=True))
                except urllib.error.HTTPError:
                    continue
                found = True
                for v in data.get("vulnerabilities", []):
                    counts[label] += 1
                    loc = v.get("location", {})
                    items.append({"verdict": "decide", "how": "Fix it in the code, rotate the secret or upgrade the package, then run the pipeline again.",
                                  "severity": (v.get("severity") or "unknown").upper(), "type": label.upper(), "file": loc.get("file", ""),
                                  "line": loc.get("start_line", 0) or 0, "message": v.get("name") or v.get("message") or "Finding",
                                  "rule": str(v.get("id", ""))[:60], "link": ""})
        if not found:
            how = ("GitLab's vulnerability list needs GitLab Ultimate, and the latest pipeline has no security report files either. Add the GitLab security "
                   "templates (SAST, Secret-Detection, Dependency-Scanning) to .gitlab-ci.yml (done in this project) and run the pipeline on the default branch.")
            return {"state": "error", "counts": {}, "link": _gl_project_link() + "/-/pipelines", "summary": f"No security results yet (GitLab answered {exc.code}).",
                    "items": [{"verdict": "decide", "how": how, "severity": "MAJOR", "type": "ACCESS", "file": "GitLab security", "line": 0,
                               "message": f"GitLab answered {exc.code} and no report files were found.", "rule": f"gitlab-{exc.code}", "link": _gl_project_link() + "/-/pipelines"}]}
    total = sum(counts.values())
    text = f"{counts['secrets']} exposed secrets, {counts['dependencies']} dependency alerts, {counts['code']} code findings (from {source})"
    return {"state": "issues" if total else "ok", "counts": counts, "link": _gl_project_link() + "/-/security/vulnerability_report", "items": items[:200], "summary": text}


def _k6():
    pipe, jobs = _gl_latest_jobs()
    job = next((j for j in jobs if j.get("name") == "k6"), None)
    if not job:
        return {"state": "error", "counts": {}, "link": _gl_project_link() + "/-/pipelines", "items": [],
                "summary": "No k6 job in the latest pipeline. Add the k6 job from .gitlab-ci.yml and run the pipeline on the default branch."}
    link = job.get("web_url", "")
    if job.get("status") in ("created", "pending", "running", "waiting_for_resource", "preparing"):
        return {"state": "ok", "counts": {}, "link": link, "items": [], "summary": "k6 load test is running"}
    try:
        data = json.loads(_gl_get(f"/jobs/{job['id']}/artifacts/reports/k6-summary.json", raw=True))
    except urllib.error.HTTPError:
        return {"state": "error", "counts": {}, "link": link, "items": [], "summary": f"The k6 job finished ({job.get('status')}) but saved no result file. Open the job log."}
    m = {k: (v.get("values", v) if isinstance(v, dict) else {}) for k, v in (data.get("metrics") or {}).items()}
    p95 = float(m.get("http_req_duration", {}).get("p(95)", 0))
    avg = float(m.get("http_req_duration", {}).get("avg", 0))
    fail = float(m.get("http_req_failed", {}).get("value", m.get("http_req_failed", {}).get("rate", 0)))
    reqs = int(m.get("http_reqs", {}).get("count", 0))
    rps = float(m.get("http_reqs", {}).get("rate", 0))
    items = []
    if fail >= 0.02:
        items.append({"verdict": "decide", "how": "More than 2% of requests failed under load. Check the backend and ingress logs for errors (5xx, timeouts) during the run time, then run the test again.",
                      "severity": "MAJOR", "type": "LOAD", "file": "Failed requests", "line": 0, "message": f"{fail * 100:.1f}% of requests failed (limit 2%).", "rule": "k6-failed", "link": link})
    if p95 >= 1500:
        items.append({"verdict": "decide", "how": "The slowest 5% of requests took 1.5 s or more. Look for slow queries or too few backend workers/replicas, then run the test again.",
                      "severity": "MAJOR", "type": "LOAD", "file": "Response time", "line": 0, "message": f"95% of requests finished within {p95:.0f} ms (limit 1500 ms).", "rule": "k6-p95", "link": link})
    text = f"{reqs} requests ({rps:.1f}/s), average {avg:.0f} ms, p95 {p95:.0f} ms, {fail * 100:.2f}% failed"
    return {"state": "issues" if items else "ok", "counts": {"failed_percent": round(fail * 100, 2), "p95_ms": round(p95)}, "link": link, "items": items, "summary": text}



RUN = {"dependencies": _dependencies, "ci": _ci, "sonarqube": _sonarqube, "django": _django, "headers": _headers, "github": _github, "gitlab": _gitlab, "k6": _k6}


def last(key):
    raw = SystemConfiguration.get(f"secscan_{key}", "")
    return json.loads(raw) if raw else None


def _why(exc):
    """Say what went wrong in words the Administrator can act on."""
    if isinstance(exc, RuntimeError):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        hint = {401: "the access token is missing or wrong", 403: "the access token may not have permission, or the rate limit was reached",
                404: "the address or repository name is wrong, or the repository is private and needs an access token"}.get(exc.code, "check the address and token")
        return f"The service answered {exc.code}: {hint}. Open Edit settings to fix it."
    if isinstance(exc, urllib.error.URLError):
        return "The server could not reach the address. Check it is spelled right and reachable from the server (Edit settings)."
    return f"Could not run the check ({type(exc).__name__})"


def run(key, notify_admins=True):
    """Run one check, store it, and tell the Administrators when it newly finds issues."""
    if not configured(key):
        return {"state": "not_configured", "summary": SETUP[key], "counts": {}, "link": "", "checked_at": None}
    try:
        res = RUN[key]()
    except Exception as exc:
        res = {"state": "error", "summary": _why(exc), "counts": {}, "link": ""}
    res["checked_at"] = timezone.now().isoformat()
    before = last(key)
    SystemConfiguration.objects.update_or_create(key=f"secscan_{key}", defaults={"value": json.dumps(res), "description": f"Last {key} security check"})
    if notify_admins and res["state"] == "issues" and (not before or before.get("state") != "issues" or before.get("counts") != res["counts"]):
        from accounts.models import Role, User, roles_with_base
        from .notifications import notify
        label = next(l for k, l, _ in CHECKS if k == key)
        notify(User.objects.filter(role__in=roles_with_base(Role.SUPER_ADMIN), is_active=True),
               f"Security check: {label} found issues. {res['summary']}"[:300], "/staff/settings")
    return res


def overview():
    out = []
    for key, label, about in CHECKS:
        cur = last(key) if configured(key) else None
        out.append({"key": key, "label": label, "about": about, "configured": configured(key), "setup": SETUP[key], "fields": fields_for(key),
                    **(cur or {"state": "not_configured" if not configured(key) else "never", "summary": SETUP[key] if not configured(key) else "Not checked yet", "counts": {}, "link": "", "checked_at": None})})
    return out


def run_all():
    return {k: run(k) for k, _, _ in CHECKS}


def solve(check=None):
    """Start the "Auto fix" GitHub workflow, which opens a pull request with the fixes. Returns (ok, message, link)."""
    what = {None: "all", "": "all", "dependencies": "packages", "sonarqube": "code"}.get(check)
    if what is None:
        return False, "This check cannot be fixed automatically. Open its report and fix what it lists.", ""
    repo, token = _env("GITHUB_REPO"), _env("GITHUB_TOKEN")
    if not repo or not token:
        return False, "Enter the GitHub repository and an access token (with Actions: read and write) in the CI pipeline settings first.", ""
    api = f"https://api.github.com/repos/{repo}"
    hdr = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        branch = _json(api, hdr)["default_branch"]
        body = {"ref": branch, "inputs": {"what": what, "sonar_url": _env("SONARQUBE_URL").rstrip("/"), "sonar_project": _env("SONARQUBE_PROJECT")}}
        urllib.request.urlopen(urllib.request.Request(f"{api}/actions/workflows/auto-fix.yml/dispatches", data=json.dumps(body).encode(),
                                                      headers={**hdr, "Content-Type": "application/json"}, method="POST"), timeout=20)
    except urllib.error.HTTPError as exc:
        why = {401: "the token is not accepted", 403: "the token needs the permission Actions: read and write", 404: "the workflow auto-fix.yml was not found on the default branch (push it first) or the token cannot see the repository", 422: "GitHub refused the request (is auto-fix.yml on the default branch?)"}.get(exc.code, f"GitHub answered {exc.code}")
        return False, f"Could not start the fix: {why}.", ""
    except Exception as exc:
        return False, f"Could not reach GitHub ({type(exc).__name__}).", ""
    return True, "The fix has started. In a few minutes a pull request appears on GitHub. Review it, merge it, then redeploy.", f"https://github.com/{repo}/actions/workflows/auto-fix.yml"


TODO = {
    "ci": "Open the failing pipeline (link below), read the red step, fix the code or the test, and push again. The check turns green when the next run passes.",
    "sonarqube": "Open the project in SonarQube (link below), look at the failed conditions of the quality gate (bugs, vulnerabilities, security hotspots), fix those lines in the code and run the analysis again.",
    "django": "Open the list of server settings (Settings > Security scan) and set each one in the server environment or config/settings.py, then redeploy.",
    "headers": "Add the missing headers in the web server (nginx) or the app settings, redeploy, then run the check again.",
    "gitlab": "Open the GitLab vulnerability report (link below). Rotate any exposed secret first, then upgrade the vulnerable packages and fix the code findings.",
    "k6": "Open the k6 job (link below). If requests failed or were slow, check the backend and ingress logs and the pod resources, fix the cause, then run the pipeline again.",
    "github": "Open the GitHub security page (link below). Rotate any exposed secret first, then update the vulnerable packages and fix the code alerts.",
    "dependencies": "Update the packages listed below to the shown version, run the tests, then rebuild and redeploy the images.",
}
ERROR_TODO = "The check could not run. In Settings > Security scan, open Edit settings and check the address, project and token, and make sure the tool is running and reachable from the server."


def letterhead():
    """The BICMA letterhead: the national emblem on the left, the authority name in the middle, the BICMA logo on the right.
    If assets/letterhead.png (the full artwork, with the Dzongkha lines) exists it is used as it is."""
    from pathlib import Path
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Image, Paragraph, Table, TableStyle
    assets = Path(__file__).resolve().parent / "assets"

    def img(name, height=None, width=None):
        path = assets / name
        if not path.exists():
            return ""
        im = Image(str(path))
        ratio = im.imageWidth / im.imageHeight
        if width:
            im.drawWidth, im.drawHeight = width, width / ratio
        else:
            im.drawHeight, im.drawWidth = height, height * ratio
        return im

    full = img("letterhead.png", width=523)
    if full:
        return full
    name = ParagraphStyle("lh", fontName="Times-Bold", fontSize=10.5, leading=15, alignment=TA_CENTER)
    t = Table([[img("bhutan-emblem.png", 72), [Paragraph("BHUTAN INFOCOMM &amp; MEDIA AUTHORITY", name), Paragraph("MINISTRY OF INDUSTRY, COMMERCE AND EMPLOYMENT", name)], img("bicma-logo.png", 72)]],
              colWidths=[80, 363, 80])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, 0), "LEFT"), ("ALIGN", (2, 0), (2, 0), "RIGHT"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return t


def report_title(title, now, by=""):
    """The report name and the date, centred under the letterhead."""
    import html
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import HRFlowable, Paragraph, Spacer
    big = ParagraphStyle("rt", fontName="Helvetica-Bold", fontSize=17, leading=21, alignment=TA_CENTER, spaceAfter=4)
    sub = ParagraphStyle("rs", fontName="Helvetica", fontSize=10, leading=14, alignment=TA_CENTER, textColor=colors.HexColor("#444444"))
    return [HRFlowable(width="100%", thickness=0.75, color=colors.grey, spaceAfter=10), Paragraph(title, big),
            Paragraph(f"<b>Date:</b> {now:%d %B %Y}, {now:%H:%M}" + (f"<br/>Made for {html.escape(by)}" if by else ""), sub), Spacer(1, 6)]


def report_pdf(by=""):
    """A PDF listing everything that is not clear, and what to update or fix for each item."""
    import html
    import io
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from . import depscan
    e = lambda v: html.escape(str(v or ""))
    st = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=st["BodyText"], fontSize=8, leading=10)
    mono = ParagraphStyle("mono", parent=small, fontName="Courier", fontSize=7.5, leading=9.5)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title="Security report", leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    now = timezone.localtime()
    flow = [letterhead(), Spacer(1, 12), *report_title("Security report", now, by)]
    problems = [c for c in overview() if c["state"] in ("issues", "error")]
    if not problems:
        flow.append(Paragraph("Everything that is set up is clear. Nothing needs updating.", st["Heading2"]))
    else:
        rows = [[Paragraph("<b>Check</b>", small), Paragraph("<b>Result</b>", small), Paragraph("<b>What to do</b>", small)]]
        for c in problems:
            rows.append([Paragraph(e(c["label"]), small), Paragraph(e(c["summary"]), small), Paragraph(e(TODO[c["key"]] if c["state"] == "issues" else ERROR_TODO), small)])
        t = Table(rows, colWidths=[90, 150, 300], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        flow += [Paragraph("What needs attention", st["Heading2"]), t]
        for c in problems:
            if c["link"]:
                flow.append(Paragraph(f"{e(c['label'])} report: {e(c['link'])}", small))
    sonar = (last("sonarqube") or {}).get("items") or []
    if sonar:
        titles = {"auto": "Solve can fix these", "decide": "Needs your decision", "safe": "Not a real problem: mark as Safe in SonarQube"}
        flow += [Spacer(1, 12), Paragraph("Code issues (SonarQube)", st["Heading2"]),
                 Paragraph(f"{len(sonar)} issues. Grouped by what to do about them.", small)]
        for verdict in ("auto", "decide", "safe"):
            groups = {}
            for it in sonar:
                if it["verdict"] == verdict:
                    groups.setdefault(it["rule"], []).append(it)
            if not groups:
                continue
            flow += [Spacer(1, 8), Paragraph(f"{titles[verdict]} ({sum(len(v) for v in groups.values())})", st["Heading3"])]
            rows = [[Paragraph(f"<b>{h}</b>", small) for h in ("Problem", "Where", "What to do")]]
            for rule, its in groups.items():
                where = "<br/>".join(f"{e(i['file'])}:{i['line']}" for i in its[:12]) + (f"<br/>and {len(its) - 12} more" if len(its) > 12 else "")
                rows.append([Paragraph(f"{e(its[0]['message'])[:200]}<br/>({e(rule)}, {e(its[0]['severity'].lower())})", small), Paragraph(where, small), Paragraph(e(its[0]["how"]), small)])
            t = Table(rows, colWidths=[170, 150, 220], repeatRows=1)
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            flow.append(t)
    scan = depscan.last() or {}
    finds = scan.get("findings") or []
    if finds:
        flow += [Spacer(1, 12), Paragraph("Packages to update", st["Heading2"]),
                 Paragraph(f"{len(finds)} known vulnerabilities in {scan.get('packages', '?')} packages. Highest severity first.", small), Spacer(1, 4)]
        order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
        rows = [[Paragraph(f"<b>{h}</b>", small) for h in ("Package", "Severity", "Issue", "Update to")]]
        for f in sorted(finds, key=lambda f: order.get(f["severity"], 4)):
            rows.append([Paragraph(f"{e(f['package'])} {e(f['version'])}<br/>({e(f['ecosystem'])})", small), Paragraph(e(f["severity"]), small),
                         Paragraph(f"{e(f['id'])}<br/>{e(f['summary'])[:200]}", small), Paragraph(e(f["fixed_in"]) or "No fixed version yet", small)])
        t = Table(rows, colWidths=[110, 55, 275, 100], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        flow.append(t)
        cmds = list(dict.fromkeys(f["fix"] for f in finds if f.get("fix")))
        if cmds:
            flow += [Spacer(1, 12), Paragraph("Commands to run in the project folder", st["Heading2"]),
                     Paragraph("Run these, then run the tests, rebuild the images and redeploy.", small)]
            flow += [Paragraph(e(c), mono) for c in cmds]
    doc.build(flow)
    return buf.getvalue()
