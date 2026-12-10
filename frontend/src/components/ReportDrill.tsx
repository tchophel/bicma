import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Icon } from "./Icon";
import { Loader } from "./Loader";
import { Modal } from "./Modal";
import { EmptyState, StatusBadge, fmtDate } from "./ui";
import type { ComplaintRow, Page } from "../types";

const LIMIT = 200;

/** What a figure in the report stands for: a heading and the complaint-list filters that give exactly that number. */
export interface Drill { title: string; subtitle: string; params: string }

const initials = (name: string | null) => (name ?? "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("");

/** Pressing a figure in the Summary report opens this: the number, how it splits by status and Dzongkhag, and a card for each complaint. */
export function ReportDrill({ drill, onClose }: { drill: Drill | null; onClose: () => void }) {
  const [data, setData] = useState<Page<ComplaintRow> | null>(null);
  const [err, setErr] = useState("");
  const [status, setStatus] = useState("");
  const [place, setPlace] = useState("");
  const [q, setQ] = useState("");
  const params = drill?.params ?? "";
  useEffect(() => { setStatus(""); setPlace(""); setQ(""); }, [params]);
  useEffect(() => {
    if (!params) return;
    let live = true;
    setData(null); setErr("");
    api<Page<ComplaintRow>>(`/complaints/?${params}&page_size=${LIMIT}`)
      .then((d) => { if (live) setData(d); })
      .catch((x) => { if (live) setErr((x as Error).message); });
    return () => { live = false; };
  }, [params]);

  const rows = data?.results ?? [];
  const byStatus = useMemo(() => {
    const m = new Map<string, { label: string; n: number }>();
    for (const c of rows) m.set(c.internal_status, { label: c.internal_status_display, n: (m.get(c.internal_status)?.n ?? 0) + 1 });
    return [...m.entries()].sort((a, b) => b[1].n - a[1].n);
  }, [rows]);
  const byPlace = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of rows) { const k = c.dzongkhag_name ?? "Not stated"; m.set(k, (m.get(k) ?? 0) + 1); }
    return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [rows]);
  const topPlace = byPlace[0]?.[1] ?? 1;
  const needle = q.trim().toLowerCase();
  const shown = rows.filter((c) =>
    (!status || c.internal_status === status) && (!place || (c.dzongkhag_name ?? "Not stated") === place) &&
    (!needle || `${c.reference} ${c.subject} ${c.assigned_to_name ?? ""} ${c.category_name}`.toLowerCase().includes(needle)));
  const total = data?.count ?? 0;

  return (
    <Modal open={!!drill} onClose={onClose} wide title={drill?.title ?? ""} icon="complaint">
      {drill && (
        <div className="rd">
          <div className="rd-hero">
            <div className="rd-number"><strong>{data ? total.toLocaleString() : "…"}</strong><span>complaint{total === 1 ? "" : "s"}</span></div>
            <p>{drill.subtitle}</p>
          </div>
          {err && <p className="error" role="alert">{err}</p>}
          {!data && !err && <Loader />}
          {data && rows.length === 0 && <EmptyState icon="complaint">No complaints found.</EmptyState>}
          {data && rows.length > 0 && (
            <>
              <div className="rd-split">
                <section aria-label="By status">
                  <h3>By status</h3>
                  <div className="rd-statusbar" role="img" aria-label="Share of each status">
                    {byStatus.map(([k, v]) => <span key={k} className={`rd-seg st-${k}`} style={{ flexGrow: v.n }} title={`${v.label}: ${v.n}`} />)}
                  </div>
                  <div className="rd-chips">
                    {byStatus.map(([k, v]) => (
                      <button key={k} type="button" className={`rd-chip${status === k ? " on" : ""}`} aria-pressed={status === k} onClick={() => setStatus(status === k ? "" : k)}>
                        <i className={`rd-dot st-${k}`} aria-hidden="true" />{v.label}<b>{v.n}</b>
                      </button>
                    ))}
                  </div>
                </section>
                <section aria-label="By Dzongkhag">
                  <h3>By Dzongkhag</h3>
                  <ul className="rd-places">
                    {byPlace.slice(0, 6).map(([name, n]) => (
                      <li key={name}>
                        <button type="button" className={place === name ? "on" : ""} aria-pressed={place === name} onClick={() => setPlace(place === name ? "" : name)}>
                          <span className="rd-place-name">{name}</span>
                          <span className="rd-place-bar"><i style={{ width: `${Math.max(6, (n / topPlace) * 100)}%` }} /></span>
                          <b>{n}</b>
                        </button>
                      </li>
                    ))}
                  </ul>
                  {byPlace.length > 6 && <p className="muted rd-more">+ {byPlace.length - 6} more Dzongkhags</p>}
                </section>
              </div>

              <div className="rd-tools">
                <label className="rd-search"><Icon name="search" size={16} /><input type="search" aria-label="Search these complaints" placeholder="Search reference, subject or officer" value={q} onChange={(e) => setQ(e.target.value)} /></label>
                {(status || place || q) && <button type="button" className="rd-clear" onClick={() => { setStatus(""); setPlace(""); setQ(""); }}><Icon name="close" size={14} />Clear</button>}
                <span className="rd-shown">{shown.length === rows.length ? `${rows.length} shown` : `${shown.length} of ${rows.length}`}</span>
              </div>

              {shown.length === 0 ? <EmptyState icon="search">Nothing matches.</EmptyState> : (
                <ul className="rd-cards">
                  {shown.map((c) => (
                    <li key={c.id}>
                      <Link className="rd-card" to={`/staff/complaints?open=${c.id}`}>
                        <div className="rd-card-top"><code>{c.reference}</code><StatusBadge value={c.internal_status} label={c.internal_status_display} /></div>
                        <p className="rd-subject">{c.subject || c.category_name}</p>
                        <div className="rd-tags"><span>{c.category_name}</span>{c.dzongkhag_name && <span><Icon name="pin" size={12} />{c.dzongkhag_name}</span>}</div>
                        <div className="rd-card-foot">
                          <span className="rd-who">{c.assigned_to_name ? <><i aria-hidden="true">{initials(c.assigned_to_name)}</i>{c.assigned_to_name}</> : <em>Not assigned yet</em>}</span>
                          <time>{fmtDate(c.created_at)}</time>
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
              <div className="rd-foot">
                {total > rows.length && <p className="muted">Showing the first {rows.length} of {total}. Open the Complaints list to see all of them.</p>}
                <Link className="btn secondary" to={`/staff/complaints?${params}`}><Icon name="complaint" size={16} />Open in Complaints list</Link>
              </div>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
