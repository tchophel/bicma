import { Icon } from "../../components/Icon";
import { Loader } from "../../components/Loader";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../../auth";
import { EmptyState, PageHeader, StatusBadge, fmtDate } from "../../components/ui";
import { type ComplaintRow, type Meta, type Page } from "../../types";
import { useList } from "../../useList";
import { ComplaintPanel } from "./ComplaintPopup";
import { RowActions } from "../../components/RowActions";
import "../../styles/Complaints.css";
import { DateInput } from "../../components/DateInput";

/** How long a complaint has been open: green under a week, orange up to two weeks, red beyond. Finished cases show the time taken, in grey. */
const DAY = 86400000;
const PAGE_SIZE = 20;  // the server sends 20 complaints at a time

/** "BICMA-2026-1-4704" -> "4704": the list shows only the running number; the full reference is in the tooltip and everywhere else. */
const shortRef = (ref: string) => ref.split("-").pop() || ref;

export function DaysOpen({ c }: { c: ComplaintRow }) {
  const done = c.closed_at ?? (["resolved", "closed", "not_within_mandate"].includes(c.internal_status) ? c.resolved_at : null);
  const days = Math.max(0, Math.floor(((done ? new Date(done).getTime() : Date.now()) - new Date(c.created_at).getTime()) / DAY));
  const tone = done ? "plain" : days < 7 ? "ok" : days <= 14 ? "warn" : "bad";
  return <span className={`badge ${tone}`} title={`Received ${fmtDate(c.created_at)}${c.resolution_due_at ? `, due ${fmtDate(c.resolution_due_at)}` : ""}`}>{days === 0 ? "Today" : `${days} ${days === 1 ? "day" : "days"}`}</span>;
}

export function Complaints() {
  const { user } = useAuth();
  const [sp, setSp] = useSearchParams();
  const f = { q: sp.get("q") ?? "", scope: sp.get("scope") ?? "", status: sp.get("status") ?? "", category: sp.get("category") ?? "", division: sp.get("division") ?? "", provider: sp.get("provider") ?? "", dzongkhag: sp.get("dzongkhag") ?? "", priority: sp.get("priority") ?? "", date_from: sp.get("date_from") ?? "", date_to: sp.get("date_to") ?? "" };
  const page = Number(sp.get("page") ?? 1);
  const update = (patch: Record<string, string>) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) (v ? next.set(k, v) : next.delete(k));
    setSp(next, { replace: true });
  };
  const setPage = (n: number) => update({ page: n > 1 ? String(n) : "" });
  const openId = sp.get("open");
  const closePanel = () => { update({ open: "" }); reload(); };  // reload so the row loses its "not yet opened" colour
  useEffect(() => {
    if (!openId) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") closePanel(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openId]);
  const meta = useList<Meta>("/meta/");
  const qs = new URLSearchParams({ page: String(page), ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) }).toString();
  const { data, err, loading, reload } = useList<Page<ComplaintRow>>(`/complaints/?${qs}`);
  const pages = data ? Math.max(1, Math.ceil(data.count / PAGE_SIZE)) : 1;
  const pager = (
    <div className="pager-buttons">
      <span className="complaints-page-number">Page {page} of {pages}</span>
      <button type="button" className="btn secondary" disabled={!data?.previous} onClick={() => setPage(page - 1)}><Icon name="left" size={16} />Previous</button>
      <button type="button" className="btn secondary" disabled={!data?.next} onClick={() => setPage(page + 1)}>Next<Icon name="right" size={16} /></button>
    </div>
  );
  const set = (k: string) => (e: { target: { value: string } }) => update({ [k]: e.target.value, page: "" });
  const filtered = Object.values(f).some(Boolean);
  const advanced = [f.scope, f.status, f.priority, f.provider, f.dzongkhag, f.date_from, f.date_to, f.category].filter(Boolean).length;
  const [showFilters, setShowFilters] = useState(advanced > 0);
  const STATUSES = ["received", "triage", "assigned", "investigating", "awaiting_information", "referred", "submitted", "pending_approval", "management_rejected", "resolved", "not_within_mandate", "closed"];
  const canRegister = !!user?.permissions?.includes("register_complaint");
  return (
    <div className="complaints-page">
      <PageHeader icon="complaint" title="Complaints" subtitle="Search and filter every complaint you are permitted to see.">
        {canRegister && <Link className="btn" to="/staff/register"><Icon name="plus" />Register complaint</Link>}
      </PageHeader>
      <section className="complaints-filters" aria-label="Search and filter complaints">
      <div className="mail-search">
        <Icon name="search" size={20} />
        <input type="search" aria-label="Search complaints" value={f.q} onChange={set("q")} placeholder="Search by reference, subject or name" />
        {f.q && <button type="button" className="mail-search-clear" aria-label="Clear search" onClick={() => update({ q: "", page: "" })}><Icon name="close" size={16} /></button>}
        <button type="button" className={`mail-filter-toggle${showFilters ? " open" : ""}`} aria-expanded={showFilters} aria-controls="complaint-filter-panel" onClick={() => setShowFilters((x) => !x)}>
          <Icon name="filter" size={18} />Filters{advanced > 0 && <span className="mail-filter-count">{advanced}</span>}
        </button>
      </div>
      <div id="complaint-filter-panel" className="filter-bar" hidden={!showFilters}>
        <label><span>Scope</span>
          <select value={f.scope} onChange={set("scope")}>
            <option value="">All I can see</option>
            <option value="mine">Assigned to me</option>
            <option value="triage">Triage queue (oldest first)</option>
            <option value="pending">Pending (open)</option>
            <option value="overdue">Overdue</option>
            <option value="due_soon">Due soon</option>
            <option value="resolved">Resolved (including closed)</option>
            <option value="closed">Closed</option>
            {canRegister && <option value="drafts">My drafts</option>}
            {user?.division && <option value="division">My division</option>}
          </select>
        </label>
        <label><span>Status</span>
          <select value={f.status} onChange={set("status")}>
            <option value="">Any</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s === "investigating" ? "under review" : s === "submitted" ? "submitted for approval" : s === "pending_approval" ? "awaiting supervisor approval" : s === "management_rejected" ? "returned by supervisor" : s.replace(/_/g, " ")}</option>)}
          </select>
        </label>
        <label><span>Priority</span>
          <select value={f.priority} onChange={set("priority")}><option value="">Any</option>{meta.data?.priorities.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
        </label>
        <label><span>Provider</span>
          <select value={f.provider} onChange={set("provider")}><option value="">Any</option>{meta.data?.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
        </label>
        <label><span>Dzongkhag</span>
          <select value={f.dzongkhag} onChange={set("dzongkhag")}><option value="">Any</option>{meta.data?.dzongkhags.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
        </label>
        <label><span>Received from</span><DateInput value={f.date_from} onChange={set("date_from")} /></label>
        <label><span>Received to</span><DateInput value={f.date_to} onChange={set("date_to")} /></label>
        <label><span>Category</span>
          <select value={f.category} onChange={set("category")}>
            <option value="">Any</option>
            {meta.data?.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
      </div>
      </section>
      {filtered && (
        <div className="chips" aria-label="Active filters">
          {f.q && <span className="chip plain">Search: {f.q}</span>}
          {f.scope && <span className="chip plain">Scope: {f.scope}</span>}
          {f.status && <span className="chip plain">Status: {f.status.replace(/_/g, " ")}</span>}
          {f.category && <span className="chip plain">Category: {meta.data?.categories.find((c) => String(c.id) === f.category)?.name ?? f.category}</span>}
          {f.division && <span className="chip plain">One division</span>}
          {(f.provider || f.dzongkhag || f.priority || f.date_from || f.date_to) && <span className="chip plain">More filters</span>}
          <button type="submit" className="chip" onClick={() => setSp({})}><Icon name="close" size={14} />Clear all filters</button>
        </div>
      )}
      {err && <p className="error" role="alert">{err}</p>}
      <section className="complaints-results" aria-label="Complaint results" aria-busy={loading}>
      <header className="complaints-results-heading"><div><h2>{f.scope === "triage" ? "Triage queue" : "Complaint register"}</h2><span className="complaints-count">{data ? `${data.count} complaint${data.count === 1 ? "" : "s"}` : "Loading…"}</span></div><p>{f.scope === "triage" ? "Oldest complaints first" : "Select a reference to view the complaint"}</p>{data && data.count > PAGE_SIZE && <div className="pager-top">{pager}</div>}</header>
      <div className="table-wrap" role="region" aria-label="Complaints table">
        <table>
          <thead><tr><th>Reference</th><th>Subject</th><th>Assigned to</th><th>Status</th><th>Days open</th><th className="row-actions-head">Actions</th></tr></thead>
          <tbody>
            {data?.results.map((c, i) => (
              <tr key={c.id} style={{ "--i": Math.min(i, 14) } as React.CSSProperties} className={`clickable ${String(c.id) === openId ? "row-active" : ""}${c.viewed === false ? " row-unviewed" : ""}`} onClick={() => update({ open: String(c.id) })}>
                <td><button type="button" className="ref-link linklike" aria-label={`Open ${c.reference}`} title={c.reference} onClick={(e) => { e.stopPropagation(); update({ open: String(c.id) }); }}>{shortRef(c.reference)}</button></td>
                <td className="complaint-subject">{c.subject}
                  <small className="muted cell-sub">{c.category_name}{c.priority_name ? ` · ${c.priority_name}` : ""}</small></td>
                <td>{c.assigned_to_name ?? "—"}<small className="muted cell-sub">{c.division_name ?? "Unassigned"}</small></td>
                <td><StatusBadge value={c.internal_status} label={c.internal_status_display} /></td>
                <td><DaysOpen c={c} /></td>
                <td className="row-actions" onClick={(e) => e.stopPropagation()}>
                  {c.awaiting && <span className="awaiting"><small>{c.awaiting.returned ? "Returned to" : "Awaiting approval by"} {c.awaiting.role}</small><strong>{c.awaiting.names.join(", ") || "No one assigned"}</strong></span>}
                  {c.resolved_by && <span className="awaiting"><small>{c.resolved_by.action} by</small><strong>{c.resolved_by.name}</strong></span>}
                  <RowActions c={c} onDone={reload} /></td>
              </tr>
            ))}
            {loading && <tr><td colSpan={6}><Loader size={40} /></td></tr>}
          </tbody>
        </table>
        {!loading && data?.results.length === 0 && <EmptyState icon="search">No complaints match your filters.</EmptyState>}
      </div>
      {data && (
        <div className="pager">
          <span>{data.count} complaint{data.count === 1 ? "" : "s"}</span>
          {pager}
        </div>
      )}
      </section>
      {openId && <ComplaintPanel key={openId} id={openId} onClose={closePanel} onChanged={reload} />}
    </div>
  );
}
