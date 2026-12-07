import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { Icon } from "./Icon";
import { useToast } from "./Toast";
import { fmt } from "./ui";
import "../styles/ZapScans.css";

// ZAP sends HTML text. Reading it as a document and taking its text is linear-time and never runs scripts (a tag-stripping regex can backtrack badly).
const plainText = (html: string) => new DOMParser().parseFromString(html ?? "", "text/html").body.textContent ?? "";

type Counts = Record<string, number>;
type Scan = { id: string; target: string; scan_type: string; authenticated: boolean; openapi_url: string; status: string; stage: string; progress: number; error: string; counts: Counts;
  created_at: string; finished_at: string | null; started_by: string; retest_of: string | null };
type Finding = { id: string; alert: string; risk: string; confidence: string; url: string; method: string; param: string; evidence: string; description: string; solution: string; reference: string; cwe: string; status: string; note: string; reopened: boolean };
type Detail = Scan & { findings: Finding[] };
type Field = { key: string; label: string; secret: boolean; placeholder: string; value: string; set: boolean };
type Overview = { configured: boolean; fields: Field[]; allowed_targets: string[]; active_targets: string[]; exclusions: string[]; authenticated_available: boolean; scans: Scan[] };

const TYPES: [string, string, string][] = [
  ["baseline", "Baseline (passive)", "Crawls the site and reads the responses. Sends no attack traffic."],
  ["openapi", "API (OpenAPI / Swagger)", "Loads the API definition so every endpoint is checked, then checks the responses."],
  ["active", "Active (staging only)", "Sends attack traffic to find real vulnerabilities. Only for approved staging addresses."],
];
const RISK: Record<string, string> = { High: "bad", Medium: "warn", Low: "plain", Informational: "plain" };
const STATUS: Record<string, [string, string]> = { queued: ["plain", "Queued"], running: ["warn", "Running"], completed: ["ok", "Completed"], failed: ["bad", "Failed"], cancelled: ["plain", "Cancelled"] };
const FSTATUS: Record<string, string> = { open: "Open", fixed: "Marked fixed", verified: "Verified fixed", accepted: "Risk accepted" };
const kind = (s: Scan) => `${TYPES.find((t) => t[0] === s.scan_type)?.[1] ?? s.scan_type}${s.authenticated ? ", signed in" : ""}`;

/** Settings > Security scan > OWASP ZAP: start scans, follow them, track each alert until a retest confirms the fix. */
export function ZapScans({ refresh = 0 }: { refresh?: number }) {
  const toast = useToast();
  const [ov, setOv] = useState<Overview | null>(null);
  const [err, setErr] = useState("");
  const [target, setTarget] = useState("");
  const [type, setType] = useState("baseline");
  const [auth, setAuth] = useState(false);
  const [spec, setSpec] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Detail | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState(false);
  const [vals, setVals] = useState<Record<string, string>>({});
  async function saveSettings(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { await api("/admin/security-checks/config/", { method: "POST", json: { check: "zap", values: vals } }); toast.success("ZAP settings saved."); setEditing(false); setTarget(""); await load(); }
    catch (x) { setErr((x as ApiError).message); }
    finally { setBusy(false); }
  }

  const load = async () => { try { setOv(await api<Overview>("/admin/zap/")); } catch (e) { setErr((e as ApiError).message); } };
  useEffect(() => { void load(); }, [refresh]);
  const running = ov?.scans.some((s) => s.status === "queued" || s.status === "running");
  useEffect(() => {  // follow a running scan
    if (!running) return;
    const t = window.setInterval(() => { void load(); if (open && (open.status === "running" || open.status === "queued")) void show(open.id); }, 4000);
    return () => window.clearInterval(t);
  });
  useEffect(() => { if (ov && !target) setTarget(ov.allowed_targets[0] ?? ""); }, [ov, target]);

  async function show(id: string) { try { setOpen(await api<Detail>(`/admin/zap/${id}/`)); } catch (e) { setErr((e as ApiError).message); } }
  async function start(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { const s = await api<Scan>("/admin/zap/", { method: "POST", json: { target, scan_type: type, authenticated: auth, openapi_url: spec, authorized } }); toast.success("Scan started."); setOpen(null); await load(); void s; }
    catch (x) { setErr((x as ApiError).message); }
    finally { setBusy(false); }
  }
  async function act(id: string, action: "cancel" | "retest") {
    setErr("");
    try { await api(`/admin/zap/${id}/${action}/`, { method: "POST", json: { authorized: true } }); toast.success(action === "retest" ? "Retest started." : "Scan cancelled."); setOpen(null); await load(); }
    catch (x) { setErr((x as ApiError).message); }
  }
  async function mark(f: Finding, status: string) {
    setErr("");
    try { await api(`/admin/zap/findings/${f.id}/`, { method: "PATCH", json: { status, note: notes[f.id] ?? f.note } }); if (open) await show(open.id); }
    catch (x) { setErr((x as ApiError).message); }
  }

  if (!ov) return null;
  const sel = TYPES.find((t) => t[0] === type);
  return (
    <div className="zap">
      <h3 className="scan-details-heading">OWASP ZAP scans</h3>
      <p className="muted">ZAP does the scanning. Scans only run against the approved targets set under Edit settings below, and active scans only against the staging addresses listed there. Alerts are kept here until a retest confirms they are fixed.</p>
      <div className="zap-actions zap-settings-bar">
        <button type="button" className={ov.configured ? "linklike" : "btn"} onClick={() => { setEditing(!editing); setVals(Object.fromEntries(ov.fields.map((f) => [f.key, f.value]))); }}>{editing ? "Close settings" : ov.configured ? "Edit settings" : "Set up ZAP"}</button>
      </div>
      {editing && (
        <form className="zap-form" onSubmit={saveSettings}>
          {ov.fields.map((f) => (
            <label key={f.key}><span>{f.label}</span>
              <input type={f.secret ? "password" : "text"} autoComplete="off" value={vals[f.key] ?? ""} placeholder={f.secret && f.set ? "Saved. Leave blank to keep it." : f.placeholder}
                onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></label>
          ))}
          <div className="zap-actions"><button type="submit" className="btn" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
            <button type="button" className="linklike" onClick={() => setEditing(false)}>Cancel</button></div>
        </form>)}
      {!ov.configured
        ? <p className="notice" role="status"><Icon name="lock" size={16} /> ZAP is not set up. Press Set up ZAP and enter the ZAP address, the site it scans and the ZAP API key.</p>
        : <form className="zap-form" onSubmit={start}>
          <label><span>Target</span>
            <input list="zap-targets" value={target} onChange={(e) => setTarget(e.target.value)} placeholder="https://staging.example.bt" required />
            <datalist id="zap-targets">{ov.allowed_targets.map((t) => <option key={t} value={t} />)}</datalist></label>
          <label><span>Scan type</span>
            <select value={type} onChange={(e) => { setType(e.target.value); setAuthorized(false); }}>{TYPES.map((t) => <option key={t[0]} value={t[0]}>{t[1]}</option>)}</select>
            <small className="muted">{sel?.[2]}</small></label>
          {type === "openapi" && <label><span>OpenAPI / Swagger file</span><input value={spec} onChange={(e) => setSpec(e.target.value)} placeholder={`${target || "https://staging.example.bt"}/api/schema/`} required /></label>}
          <label className="zap-check"><input type="checkbox" checked={auth} disabled={!ov.authenticated_available} onChange={(e) => setAuth(e.target.checked)} />
            <span>Sign in with the test account{!ov.authenticated_available && <small className="muted"> (enter the test email and password under Edit settings first)</small>}</span></label>
          {type === "active" && <label className="zap-check zap-warn"><input type="checkbox" checked={authorized} onChange={(e) => setAuthorized(e.target.checked)} />
            <span>I am authorised to run an active scan against this system. It sends attack traffic and can create junk data.</span></label>}
          <div className="zap-actions"><button type="submit" className="btn" disabled={busy || !!running || (type === "active" && !authorized)}><Icon name="send" />{busy ? "Starting…" : running ? "A scan is running" : "Start scan"}</button></div>
        </form>}
      {err && <p className="error" role="alert">{err}</p>}
      {ov.scans.length > 0 && <div className="table-wrap zap-table"><table>
        <thead><tr><th>Started</th><th>Target</th><th>Scan</th><th>Status</th><th>Alerts</th><th /></tr></thead>
        <tbody>{ov.scans.map((s) => {
          const [tone, label] = STATUS[s.status] ?? STATUS.queued;
          return (
            <tr key={s.id} className={open?.id === s.id ? "zap-selected" : ""}>
              <td>{fmt(s.created_at)}<small className="muted cell-sub">{s.started_by || "scheduled"}{s.retest_of ? " · retest" : ""}</small></td>
              <td className="zap-url">{s.target}</td>
              <td>{kind(s)}</td>
              <td><span className={`badge ${tone}`}>{label}</span>
                {(s.status === "running" || s.status === "queued") && <div className="zap-progress" role="progressbar" aria-valuenow={s.progress} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${s.progress}%` }} /><small>{s.stage}</small></div>}
                {s.error && <small className="error cell-sub">{s.error}</small>}</td>
              <td>{s.status === "completed" ? (["High", "Medium", "Low", "Informational"] as const).filter((k) => s.counts[k]).map((k) => <span key={k} className={`badge ${RISK[k]}`}>{s.counts[k]} {k.toLowerCase()}</span>) : null}{s.status === "completed" && !Object.values(s.counts).some(Boolean) && <span className="muted">none</span>}</td>
              <td className="zap-row-actions">
                {s.status === "completed" && <button type="button" className="linklike" onClick={() => (open?.id === s.id ? setOpen(null) : void show(s.id))}>{open?.id === s.id ? "Hide" : "View"}</button>}
                {(s.status === "running" || s.status === "queued") && <button type="button" className="linklike" onClick={() => act(s.id, "cancel")}>Cancel</button>}
              </td>
            </tr>);
        })}</tbody>
      </table></div>}
      {open && (
        <div className="zap-detail">
          <div className="zap-detail-head">
            <div><h4>{kind(open)}: {open.target}</h4><small className="muted">{fmt(open.created_at)}</small></div>
            <div className="zap-actions">
              <a className="btn secondary" href={`/api/admin/zap/${open.id}/report/?type=pdf`} download><Icon name="send" />PDF</a>
              <a className="btn secondary" href={`/api/admin/zap/${open.id}/report/?type=html`} download>HTML</a>
              <a className="btn secondary" href={`/api/admin/zap/${open.id}/report/?type=json`} download>JSON</a>
              <button type="button" className="btn" disabled={!!running} onClick={() => act(open.id, "retest")}><Icon name="refresh" />Retest</button>
            </div>
          </div>
          {open.findings.length === 0 ? <p className="notice" role="status"><Icon name="check" size={16} /> ZAP found no alerts.</p>
            : <ul className="zap-findings">{open.findings.map((f) => (
              <li key={f.id} className={`zap-f zap-f-${f.status}`}>
                <div className="zap-f-head">
                  <span className={`badge ${RISK[f.risk] ?? "plain"}`}>{f.risk.toLowerCase()}</span>
                  <strong>{f.alert}</strong>
                  <span className={`badge ${f.status === "verified" ? "ok" : f.status === "open" ? "bad" : "plain"}`}>{FSTATUS[f.status]}</span>
                  {f.reopened && <span className="badge bad">still there after retest</span>}
                </div>
                <small className="muted zap-f-where">{f.method} {f.url}{f.param ? ` · parameter ${f.param}` : ""}{f.cwe ? ` · CWE-${f.cwe}` : ""}</small>
                <details><summary>Details and what to do</summary>
                  <p>{plainText(f.description)}</p>
                  {f.evidence && <p><small className="muted">Evidence:</small> <code>{f.evidence.slice(0, 300)}</code></p>}
                  <p><strong>What to do:</strong> {plainText(f.solution)}</p>
                </details>
                <div className="zap-f-track">
                  <input aria-label="Note" placeholder="Note (required to accept the risk)" value={notes[f.id] ?? f.note} onChange={(e) => setNotes({ ...notes, [f.id]: e.target.value })} />
                  {f.status !== "fixed" && f.status !== "verified" && <button type="button" className="btn secondary" onClick={() => mark(f, "fixed")}>Mark fixed</button>}
                  {f.status !== "accepted" && f.status !== "verified" && <button type="button" className="btn secondary" onClick={() => mark(f, "accepted")}>Accept risk</button>}
                  {f.status !== "open" && f.status !== "verified" && <button type="button" className="linklike" onClick={() => mark(f, "open")}>Reopen</button>}
                </div>
              </li>))}</ul>}
        </div>)}
    </div>
  );
}
