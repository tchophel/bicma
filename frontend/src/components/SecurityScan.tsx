import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { Icon } from "./Icon";
import { Modal } from "./Modal";
import { useList } from "../useList";
import { useToast } from "./Toast";
import { fmt } from "./ui";
import { focusOnMount } from "./focus";
import { ZapScans } from "./ZapScans";

type Finding = { package: string; ecosystem: string; version: string; id: string; aliases: string[]; severity: string; summary: string; fixed_in: string; fix: string };
type Field = { key: string; label: string; secret: boolean; placeholder: string; value: string; set: boolean };
type Item = { verdict: string; how: string; severity: string; type: string; file: string; line: number; message: string; rule: string; link: string };
type Check = { items?: Item[]; packages?: { name: string; version: string; ecosystem: string; bad: boolean }[]; fields: Field[]; key: string; label: string; about: string; configured: boolean; setup: string; state: string; summary: string; link: string; checked_at: string | null };
const STATE: Record<string, [string, string]> = { ok: ["ok", "All clear"], issues: ["bad", "Issues found"], error: ["warn", "Check failed"], never: ["plain", "Not checked yet"], running: ["warn", "Running…"], not_configured: ["plain", "Not set up"] };
type Scan = { scanned_at?: string; packages?: number; frontend_included?: boolean; findings?: Finding[]; counts?: Record<string, number> };
const TONE: Record<string, string> = { CRITICAL: "bad", HIGH: "bad", MEDIUM: "warn", LOW: "plain", UNKNOWN: "plain" };

/** Settings > Security scan: check the packages the system runs on for known vulnerabilities and show how to fix each one. */
export function SecurityScan() {
  const toast = useToast();
  const { data, reload } = useList<Scan>("/admin/security-scan/");
  const checks = useList<{ checks: Check[] }>("/admin/security-checks/");
  const [running, setRunning] = useState("");
  // The k6 load test runs in the background: look again every few seconds until it has finished.
  const k6Running = (checks.data?.checks ?? []).some((c) => c.state === "running");
  useEffect(() => {
    if (!k6Running) return;
    const t = setInterval(() => checks.reload(), 4000);
    return () => clearInterval(t);
  }, [k6Running]);  // eslint-disable-line react-hooks/exhaustive-deps
  async function runCheck(key: string) {
    setRunning(key || "all");
    try { await api("/admin/security-checks/", { method: "POST", json: key ? { check: key } : {} }); checks.reload(); reload(); }
    catch (e) { setErr((e as ApiError).message); }
    finally { setRunning(""); }
  }
  // Scan everything: every check that is set up, one after another, then an OWASP ZAP baseline scan of the default target.
  const [all, setAll] = useState<{ step: number; total: number; label: string } | null>(null);
  const [zapTick, setZapTick] = useState(0);
  async function scanEverything() {
    const list = (checks.data?.checks ?? []).filter((c) => c.configured && c.key !== "k6");  // a load test is only started by hand
    const total = list.length + 1;
    setErr(""); setSolveLink("");
    try {
      for (const [i, c] of list.entries()) {
        setAll({ step: i + 1, total, label: c.label });
        await api("/admin/security-checks/", { method: "POST", json: { check: c.key } });
      }
      setAll({ step: total, total, label: "OWASP ZAP scan" });
      try { await api("/admin/zap/", { method: "POST", json: { scan_type: "baseline" } }); setZapTick((n) => n + 1); }
      catch (e) { toast.info(`ZAP scan not started: ${(e as ApiError).message}`); }
      checks.reload(); reload();
      toast.success("All checks finished. The ZAP scan keeps running below.");
    } catch (e) { setErr((e as ApiError).message); }
    finally { setAll(null); }
  }
  const [pendingSolve, setPendingSolve] = useState<string | null>(null);
  async function solve(check: string) {
    if (running) return;
    setPendingSolve(null);
    setRunning(check ? `solve-${check}` : "solve"); setErr("");
    try { const r = await api<{ message: string; link: string }>("/admin/security-solve/", { method: "POST", json: { check } }); toast.success(r.message); setSolveLink(r.link); }
    catch (e) { setErr((e as ApiError).message); }
    finally { setRunning(""); }
  }
  const [solveLink, setSolveLink] = useState("");
  const [editing, setEditing] = useState("");
  const [vals, setVals] = useState<Record<string, string>>({});
  async function saveConfig(c: Check) {
    setRunning(c.key); setErr("");
    try {
      await api("/admin/security-checks/config/", { method: "POST", json: { check: c.key, values: vals } });
      toast.success("Saved and checked."); setEditing(""); checks.reload();
    } catch (e) { setErr((e as ApiError).message); }
    finally { setRunning(""); }
  }
  const [scan, setScan] = useState<Scan | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const cur = scan ?? data;
  const findings = cur?.findings ?? [];
  const fixes = [...new Set(findings.map((f) => f.fix).filter(Boolean))];

  async function run() {
    setBusy(true); setErr("");
    try { setScan(await api<Scan>("/admin/security-scan/", { method: "POST", json: {} })); reload(); }
    catch (e) { setErr((e as ApiError).message); }
    finally { setBusy(false); }
  }
  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); toast.success("Copied."); } catch { toast.error("Could not copy. Select the text instead."); }
  }

  return (
    <section className="card settings-section settings-security" aria-labelledby="settings-scan">
      <header className="settings-section-header"><span className="icon-tile"><Icon name="lock" size={22} /></span>
        <div><span className="settings-eyebrow">SECURITY</span><h2 id="settings-scan">Security scan</h2>
          <p>Checks the packages this system runs on against the public vulnerability database (OSV) and shows how to fix each finding. Only package names and versions are sent.</p></div></header>
      <div className="scan-checks">
        <div className="scan-checks-head"><h3>Automated checks</h3>
          <button type="button" className="btn" disabled={!!running || !!all} onClick={scanEverything}><Icon name="refresh" />{all ? `Step ${all.step} of ${all.total}: ${all.label}…` : "Scan everything"}</button>
          {(findings.length > 0 || (checks.data?.checks ?? []).some((c) => c.state === "issues" || c.state === "error")) &&
            <button type="button" className="btn" disabled={!!running} onClick={() => setPendingSolve("")}><Icon name="check" />{running === "solve" ? "Starting…" : "Solve"}</button>}
          {(findings.length > 0 || (checks.data?.checks ?? []).some((c) => c.state === "issues" || c.state === "error")) &&
            <a className="btn secondary" href="/api/admin/security-report/" download><Icon name="send" />Download PDF: what to fix</a>}</div>
        {(() => { const bad = (checks.data?.checks ?? []).filter((c) => c.state === "issues" || c.state === "error");
          return (findings.length > 0 || bad.length > 0) && (
            <div role="alert" className="scan-emergency error">
              <span className="scan-emergency-icon" aria-hidden="true"><Icon name="alert" size={26} /></span>
              <div>
                <strong>EMERGENCY: security problems found</strong>
                <p>{bad.length ? bad.map((c) => c.label).join(", ") : "Packages"}{findings.length ? `: ${findings.length} vulnerable ${findings.length === 1 ? "package" : "packages"}` : ""}.</p>
                <small>Press Solve to start an automatic fix. Packages and simple code issues are fixed without AI; the rest are listed under each check for you to decide.</small>
              </div>
            </div>); })()}
        {solveLink && <p role="status" className="notice"><Icon name="check" size={16} /> Fix started. <a href={solveLink} target="_blank" rel="noreferrer">Watch it on GitHub</a>, then open the pull request it creates.</p>}
        <p className="muted">Checked automatically every day. The Administrators get a notification when a check newly finds issues.</p>
        <div className="scan-cards">{checks.data?.checks.map((c) => {
          const [tone, label] = STATE[c.state] ?? STATE.never;
          return (
            <div key={c.key} className={`scan-card scan-state-${c.state}`}>
              <div className="scan-card-title"><strong>{c.label}</strong><span className={`badge ${tone}`}>{label}</span></div>
              <p className="muted">{c.about}</p>
              <p>{c.summary}</p>
              {c.checked_at && <small className="muted">Checked {fmt(c.checked_at)}</small>}
              {!!c.items?.length && (
                <details className="scan-items"><summary>Show the {c.items.length} issues to fix</summary>
                  <ul>{c.items.map((i, n) => (
                    <li key={n}><span className={`badge ${["BLOCKER", "CRITICAL", "HIGH"].includes(i.severity) ? "bad" : ["MAJOR", "MEDIUM"].includes(i.severity) ? "warn" : "plain"}`}>{i.severity.toLowerCase()}</span>{" "}
                      {i.link ? <a href={i.link} target="_blank" rel="noreferrer"><code>{i.file}{i.line ? `:${i.line}` : ""}</code></a> : <code>{i.file}{i.line ? `:${i.line}` : ""}</code>}<br /><small>{i.message}</small><br />
                      <small className="scan-how"><strong>{i.verdict === "auto" ? "Solve can fix this." : i.verdict === "safe" ? "Safe to accept." : "Needs your decision."}</strong> {i.how}</small></li>))}</ul>
                </details>)}
              {!!c.packages?.length && (
                <details className="scan-packages"><summary>Show the {c.packages.length} packages checked{c.packages.some((p) => p.bad) ? ` (${c.packages.filter((p) => p.bad).length} with a problem)` : ""}</summary>
                  <ul>{[...c.packages].sort((a, b) => Number(b.bad) - Number(a.bad)).map((p) => (
                    <li key={`${p.ecosystem}:${p.name}`} className={p.bad ? "pkg-bad" : "pkg-ok"}><code>{p.name} {p.version}</code> <small>{p.ecosystem}</small> <span className={`badge ${p.bad ? "bad" : "ok"}`}>{p.bad ? "vulnerable" : "ok"}</span></li>))}</ul>
                </details>)}
              {editing === c.key && (
                <form className="scan-config" onSubmit={(e) => { e.preventDefault(); void saveConfig(c); }}>
                  {c.fields.map((f) => (
                    <label key={f.key}><span>{f.label}</span>
                      <input type={f.secret ? "password" : "text"} autoComplete="off" value={vals[f.key] ?? ""} placeholder={f.secret && f.set ? "Saved. Leave blank to keep it." : f.placeholder}
                        onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></label>
                  ))}
                  <div className="scan-card-actions"><button type="submit" className="btn" disabled={!!running}>{running === c.key ? "Saving…" : "Save and check"}</button>
                    <button type="button" className="linklike" onClick={() => setEditing("")}>Cancel</button></div>
                </form>)}
              <div className="scan-card-actions">
                {c.state === "issues" && (c.key === "dependencies" || (c.key === "sonarqube" && !!c.items?.some((i) => i.verdict === "auto"))) && <button type="button" className="btn" disabled={!!running} onClick={() => setPendingSolve(c.key)}>{running === `solve-${c.key}` ? "Starting…" : "Solve"}</button>}
                {c.configured && c.key === "k6"
                  ? <button type="button" className="btn secondary" disabled={!!running || c.state === "running"} onClick={() => runCheck(c.key)}>{c.state === "running" ? "Running…" : "Run load test"}</button>
                  : c.configured && <button type="button" className="btn secondary" disabled={!!running} onClick={() => runCheck(c.key)}>{running === c.key ? "Checking…" : "Check now"}</button>}
                {c.fields.length > 0 && editing !== c.key && <button type="button" className={c.configured ? "linklike" : "btn"} onClick={() => { setEditing(editing === c.key ? "" : c.key); setVals(Object.fromEntries(c.fields.map((f) => [f.key, f.value]))); }}>{c.configured ? "Edit settings" : "Set up"}</button>}
                {c.link && <a href={c.link} target="_blank" rel="noreferrer">Open report</a>}
              </div>
            </div>);
        })}</div>
      </div>
      <ZapScans refresh={zapTick} />
      <h3 className="scan-details-heading">Dependency details</h3>
      <div className="scan-bar">
        <button type="button" className="btn" disabled={busy} onClick={run}><Icon name="refresh" />{busy ? "Scanning…" : "Scan now"}</button>
        {cur?.scanned_at && <span className="muted">Last scan {fmt(cur.scanned_at)} · {cur.packages} packages{cur.frontend_included ? "" : " (backend only: the frontend package list is not available to this server)"}</span>}
      </div>
      {err && <p className="error" role="alert">{err}</p>}
      {cur?.scanned_at && (findings.length === 0
        ? <p className="notice" role="status"><Icon name="check" size={16} /> No known vulnerabilities found.</p>
        : <>
          <div className="scan-counts">{(["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"] as const).filter((s) => cur.counts?.[s]).map((s) => <span key={s} className={`badge ${TONE[s]}`}>{cur.counts?.[s]} {s.toLowerCase()}</span>)}</div>
          <div className="table-wrap"><table>
            <thead><tr><th>Package</th><th>Severity</th><th>Issue</th><th>Fix</th></tr></thead>
            <tbody>{findings.map((f) => (
              <tr key={`${f.package}-${f.id}`}>
                <td><strong>{f.package}</strong><small className="muted cell-sub">{f.ecosystem} · {f.version}</small></td>
                <td><span className={`badge ${TONE[f.severity] ?? "plain"}`}>{f.severity.toLowerCase()}</span></td>
                <td>{f.summary || f.id}<small className="muted cell-sub">{[f.id, ...f.aliases].join(" · ")}</small></td>
                <td>{f.fix ? <><code>{f.fix}</code> <button type="button" className="linklike" onClick={() => copy(f.fix)}>Copy</button></> : <span className="muted">No fixed version yet</span>}</td>
              </tr>))}</tbody>
          </table></div>
          {fixes.length > 0 && <div className="scan-plan">
            <h3>How to fix</h3>
            <p className="muted">Applying a fix changes the packages the system is built from, so it is done in the code and then redeployed, not on the live server. Run these in the project folder, then rebuild and redeploy the images.</p>
            <pre>{fixes.join("\n")}</pre>
            <button type="button" className="btn secondary" onClick={() => copy(fixes.join("\n"))}><Icon name="check" />Copy all fix commands</button>
          </div>}
        </>)}
      <Modal open={pendingSolve !== null} onClose={() => setPendingSolve(null)} title="Start automatic fix?" icon="gear">
        <p>Solve starts an automatic fix on GitHub. It fixes this problem in a copy of the code and opens a pull request for you to review.</p>
        <p className="notice"><Icon name="lock" size={16} />Nothing changes on the live system until you merge it and redeploy.</p>
        <div className="modal-actions">
          <button type="button" className="btn secondary" onClick={() => setPendingSolve(null)} ref={focusOnMount}>Cancel</button>
          <button type="button" className="btn" disabled={!!running} onClick={() => { if (pendingSolve !== null) void solve(pendingSolve); }}><Icon name="check" size={16} />Start fix</button>
        </div>
      </Modal>
    </section>
  );
}
