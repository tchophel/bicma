import { useMemo, useState, type FormEvent } from "react";
import { api, ApiError } from "../../api";
import { useConfirm } from "../../components/Confirm";
import { Icon } from "../../components/Icon";
import { Loader } from "../../components/Loader";
import { useToast } from "../../components/Toast";
import { EmptyState, Field } from "../../components/ui";
import { YesNoBoxes } from "../../components/YesNoBoxes";
import type { Category, FormField, Meta, Page } from "../../types";
import { useList } from "../../useList";
import "../../styles/ComplaintForm.css";
import "../../styles/FormBuilder.css";
import { focusOnMount } from "../../components/focus";

type Kind = "text" | "textarea" | "select" | "checks" | "yesno" | "date";
type Question = { id: string; key: string; division: string; division_name: string; category: string | null; category_name: string; label: string; kind: Kind; options: string[]; required: boolean; hint: string; position: number; is_active: boolean };
const KINDS: { value: Kind; label: string; icon: "edit" | "category" | "check" | "calendar" | "complaint"; sample: string }[] = [
  { value: "text", label: "Short text", icon: "edit", sample: "A single line answer" },
  { value: "textarea", label: "Long text", icon: "complaint", sample: "A longer written answer" },
  { value: "select", label: "Dropdown", icon: "category", sample: "Choose one from a list" },
  { value: "checks", label: "Tick boxes", icon: "check", sample: "Tick all that apply" },
  { value: "yesno", label: "Yes / No", icon: "check", sample: "Yes or No" },
  { value: "date", label: "Date", icon: "calendar", sample: "Pick a date" },
];

const FIELD_KIND: Record<FormField["type"], string> = { text: "Short text", textarea: "Long text", select: "Dropdown", checks: "Tick boxes", yesno: "Yes / No", date: "Date", provider: "Provider list", provider_checks: "Operator tick boxes" };

/** What the complaint form already asks for a category: the standard details of the complainant, its own questions and its documents. Read only. */
function BuiltIn({ cat }: { cat: Category }) {
  const form = cat.form;
  const who: string[] = ["Name", "CID number", "Contact number", "Email"];
  if (!form) who.push("Dzongkhag", "Locality", "Entity type");
  else {
    if (form.identity.location) who.push("Location (Dzongkhag)");
    if (form.identity.present_address) who.push("Present address");
    if (form.identity.complaining_for) who.push("Complaining on behalf of");
  }
  return (
    <div className="builtin-body">
      <div className="builtin-block">
        <h4>About the complainant <small>always asked</small></h4>
        <ul className="builtin-chips">{who.map((w) => <li key={w}>{w}</li>)}</ul>
      </div>
      <div className="builtin-block">
        <h4>Questions for this category <small>{form ? `${form.fields.length} built in` : "standard form"}</small></h4>
        {!form && <p className="muted">This category uses the standard form: the service provider, whether the complainant already complained to the provider, and a description.</p>}
        {form && form.fields.length === 0 && <p className="muted">No extra questions. The complainant describes the problem in their own words.</p>}
        {form && form.fields.length > 0 && (
          <ol className="builtin-list">
            {form.fields.map((q) => (
              <li key={q.key}>
                <strong>{q.label}</strong>
                <span className="builder-pill"><Icon name="edit" size={12} />{FIELD_KIND[q.type]}</span>
                {q.required && <span className="builder-pill req">Required</span>}
                {q.when && <span className="builder-pill soft">Only when an earlier answer applies</span>}
                {!!q.options?.length && <div className="builder-options">{q.options.slice(0, 8).map((o) => <span key={o}>{o}</span>)}{q.options.length > 8 && <span>+{q.options.length - 8} more</span>}</div>}
              </li>
            ))}
          </ol>
        )}
        {form?.description && <p className="builtin-line"><Icon name="complaint" size={15} />{form.description.label}{form.description.required ? " (required)" : ""}</p>}
      </div>
      {form && form.docs.length > 0 && (
        <div className="builtin-block">
          <h4>Documents <small>{form.docs.length}</small></h4>
          <ul className="builtin-chips docs">{form.docs.map((d) => <li key={d.key}>{d.label}{d.required === true ? " (required)" : d.required === "when" ? " (sometimes required)" : ""}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

/** One question drawn with the same inputs as the real complaint form (nothing here can be filled in). */
function PreviewInput({ label, type, options, required, hint, onReorder }: { label: string; type: string; options?: string[]; required?: boolean; hint?: string; onReorder?: (from: number, to: number) => void }) {
  const opts = options ?? [];
  const [from, setFrom] = useState<number | null>(null);
  if (type === "checks" || type === "provider_checks") {
    return (
      <fieldset className="field complaint-choice-field">
        <legend style={{ fontWeight: 600, fontSize: ".9rem", marginBottom: 7 }}>{label || "Your question appears here"}{required && <span className="req" aria-hidden="true"> *</span>}</legend>
        <p className="complaint-choice-help"><span>{hint || "Select all that apply"}</span><span /></p>
        <div className="complaint-choice-grid">
          {(opts.length ? opts : ["Choice one", "Choice two"]).slice(0, 12).map((o, i) => <label key={o} className={`complaint-choice${onReorder ? " reorder" : ""}${from === i ? " dragging" : ""}`} draggable={!!onReorder} title={onReorder ? "Drag to change the order" : undefined}
            onDragStart={(e) => { e.stopPropagation(); setFrom(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", o); }}
            onDragOver={(e) => { if (from !== null) { e.preventDefault(); e.stopPropagation(); } }}
            onDrop={(e) => { if (from === null) return; e.preventDefault(); e.stopPropagation(); const f = from; setFrom(null); if (f !== i) onReorder?.(f, i); }}
            onDragEnd={() => setFrom(null)}><input type="checkbox" disabled /><span>{o}</span></label>)}
          {opts.length > 12 && <span className="muted">+{opts.length - 12} more</span>}
        </div>
      </fieldset>
    );
  }
  return (
    <Field label={label || "Your question appears here"} required={required} hint={hint}>
      {type === "textarea" ? <textarea rows={3} disabled />
        : type === "date" ? <input type="date" disabled />
        : type === "yesno" ? <YesNoBoxes name={`pv-${label}`} value="" onChange={() => {}} />
        : type === "select" || type === "provider" ? <select disabled><option>Select</option>{opts.map((o) => <option key={o}>{o}</option>)}</select>
        : <input disabled />}
    </Field>
  );
}

/** The choices of a dropdown or tick boxes: type each one, drag by the handle to change the order, remove or add more. */
function ChoiceList({ label, choices, error, onChange }: { label: string; choices: string[]; error?: string; onChange: (c: string[]) => void }) {
  const [from, setFrom] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [focusLast, setFocusLast] = useState(false);
  const [armed, setArmed] = useState<number | null>(null);  // only the handle starts a drag, so text in the boxes can still be selected
  const drop = (to: number) => {
    if (from === null || from === to) { setFrom(null); setOver(null); return; }
    const next = [...choices]; const [m] = next.splice(from, 1); next.splice(to, 0, m);
    setFrom(null); setOver(null); setArmed(null); onChange(next);
  };
  return (
    <fieldset className="field choice-list">
      <legend>{label}<span className="req" aria-hidden="true"> *</span></legend>
      <ul>
        {choices.map((c, i) => (
          <li key={i} className={`${from === i ? "dragging" : ""} ${over === i && from !== i ? "drop-here" : ""}`} draggable={armed === i}
            onDragStart={(e) => { setFrom(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i)); }}
            onDragOver={(e) => { if (from !== null) { e.preventDefault(); setOver(i); } }} onDrop={(e) => { e.preventDefault(); drop(i); }} onDragEnd={() => { setFrom(null); setOver(null); setArmed(null); }}>
            <span className="builder-grip" aria-hidden="true" title="Drag to change the order" onMouseDown={() => setArmed(i)} onMouseUp={() => setArmed(null)}>⋮⋮</span>
            <input aria-label={`Choice ${i + 1}`} maxLength={150} value={c} placeholder={`Choice ${i + 1}`} ref={focusLast && i === choices.length - 1 ? (el) => { el?.focus(); setFocusLast(false); } : undefined}
              onChange={(e) => onChange(choices.map((x, j) => (j === i ? e.target.value : x)))}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); onChange([...choices.slice(0, i + 1), "", ...choices.slice(i + 1)]); } }} />
            <button type="button" className="choice-x" aria-label={`Remove choice ${i + 1}`} disabled={choices.length <= 2} onClick={() => onChange(choices.filter((_, j) => j !== i))}>×</button>
          </li>
        ))}
      </ul>
      <button type="button" className="btn secondary choice-add" onClick={() => { onChange([...choices, ""]); setFocusLast(true); }}><Icon name="plus" size={14} />Add a choice</button>
      <small>Drag the ⋮⋮ handle to change the order. At least two choices. Press Enter for a new one.</small>
      {error && <small role="alert" style={{ color: "var(--c-accent)" }}>{error}</small>}
    </fieldset>
  );
}

/** The choices of a saved question as chips: drag one to a new place and it is saved at once. */
function OptionChips({ options, onMove }: { options: string[]; onMove: (from: number, to: number) => void }) {
  const [from, setFrom] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  return (
    <div className="builder-options reorderable" title="Drag a choice to change the order">
      {options.map((o, i) => (
        <span key={`${o}-${i}`} draggable role="button" tabIndex={0} aria-label={`${o}. Press Alt with the left or right arrow to move it`}
          onKeyDown={(e) => { if (e.altKey && e.key === "ArrowLeft" && i > 0) { e.preventDefault(); onMove(i, i - 1); } else if (e.altKey && e.key === "ArrowRight" && i < options.length - 1) { e.preventDefault(); onMove(i, i + 1); } }}
          className={`${from === i ? "dragging" : ""} ${over === i && from !== i ? "drop-here" : ""}`}
          onDragStart={(e) => { e.stopPropagation(); setFrom(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", o); }}
          onDragOver={(e) => { if (from !== null) { e.preventDefault(); e.stopPropagation(); setOver(i); } }}
          onDrop={(e) => { if (from === null) return; e.preventDefault(); e.stopPropagation(); const f = from; setFrom(null); setOver(null); if (f !== i) onMove(f, i); }}
          onDragEnd={() => { setFrom(null); setOver(null); }}><i aria-hidden="true">⋮⋮</i>{o}</span>
      ))}
    </div>
  );
}

const blank = { label: "", kind: "text" as Kind, options: ["", ""] as string[], category: "", required: false, hint: "" };

/** Administrator: add inputs, dropdowns and other questions to each division's complaint form. Nothing is deleted, only switched off. */
export function FormBuilderPage() {
  const toast = useToast();
  const ask = useConfirm();
  const meta = useList<Meta>("/meta/");
  const list = useList<Page<Question>>("/admin/form-questions/?page_size=500");
  const [division, setDivision] = useState("");
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [form, setForm] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);
  const divisions = meta.data?.divisions ?? [];
  const current = division || divisions[0]?.id || "";
  const questions = useMemo(() => (list.data?.results ?? []).filter((q) => q.division === current).sort((a, b) => a.position - b.position), [list.data, current]);
  const categories = (meta.data?.categories ?? []).filter((c) => c.default_division === current);
  const counts = (id: string) => (list.data?.results ?? []).filter((q) => q.division === id && q.is_active).length;
  const f = (k: string) => err?.fields[k];
  const [previewCat, setPreviewCat] = useState("");
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [dragKind, setDragKind] = useState<Kind | null>(null);   // an answer type dragged from the palette
  const [insertBefore, setInsertBefore] = useState<string | null>(null);
  const cat = categories.find((c) => c.id === (editing && form.category ? form.category : previewCat)) ?? categories[0];

  function startNew(kind: Kind = "text", before: string | null = null) { setForm({ ...blank, kind }); setInsertBefore(before); setErr(null); setEditing("new"); }
  function dropKind(before: string | null) { const k = dragKind; setDragKind(null); setOver(null); if (k) startNew(k, before); }
  function startEdit(q: Question) { setForm({ label: q.label, kind: q.kind, options: q.options.length ? q.options : ["", ""], category: q.category ?? "", required: q.required, hint: q.hint }); setErr(null); setEditing(q.id); }
  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true); setErr(null);
    const body = { division: current, category: form.category || null, label: form.label, kind: form.kind, options: form.options.map((x) => x.trim()).filter(Boolean), required: form.required, hint: form.hint };
    try {
      if (editing === "new") {
        const made = await api<Question>("/admin/form-questions/", { method: "POST", json: body });
        if (insertBefore && made?.id) {  // dropped between two questions: put it there
          const ids = questions.map((q) => q.id).filter((id) => id !== made.id);
          const at = ids.indexOf(insertBefore);
          ids.splice(at < 0 ? ids.length : at, 0, made.id);
          await Promise.all(ids.map((id, i) => ({ id, pos: i + 1 })).filter(({ id, pos }) => (id === made.id ? made.position : questions.find((q) => q.id === id)?.position) !== pos)
            .map(({ id, pos }) => api(`/admin/form-questions/${id}/`, { method: "PATCH", json: { position: pos } })));
        }
      }
      else await api(`/admin/form-questions/${editing}/`, { method: "PATCH", json: body });
      toast.success(editing === "new" ? "Question added. It appears on the complaint form now." : "Question saved.");
      setEditing(null); list.reload();
    } catch (x) { setErr(x as ApiError); } finally { setBusy(false); }
  }
  async function patch(q: Question, json: Partial<Question>, ok?: string) {
    try { await api(`/admin/form-questions/${q.id}/`, { method: "PATCH", json }); if (ok) toast.success(ok); list.reload(); }
    catch (x) { toast.error((x as ApiError).message); }
  }
  async function remove(q: Question) {
    if (!(await ask("Delete the question"))) return;
    try { await api(`/admin/form-questions/${q.id}/`, { method: "DELETE" }); toast.success("Question deleted."); if (editing === q.id) setEditing(null); list.reload(); }
    catch (x) { toast.error((x as ApiError).message); }
  }
  async function move(i: number, dir: -1 | 1) {
    const a = questions[i], b = questions[i + dir];
    if (!a || !b) return;
    try {
      await api(`/admin/form-questions/${a.id}/`, { method: "PATCH", json: { position: b.position } });
      await api(`/admin/form-questions/${b.id}/`, { method: "PATCH", json: { position: a.position } });
      list.reload();
    } catch (x) { toast.error((x as ApiError).message); }
  }

  const optionList = form.options.map((x) => x.trim()).filter(Boolean);
  // the questions of the previewed category; the one being typed in the editor shows live, in place
  const draft: Question = { id: editing && editing !== "new" ? editing : "draft", key: "", division: current, division_name: "", category: form.category || null, category_name: "", label: form.label, kind: form.kind, options: optionList, required: form.required, hint: form.hint, position: 1e9, is_active: true };
  const forCat = (q: Question) => !q.category || q.category === cat?.id;
  const shown: Question[] = (editing && editing !== "new"
    ? questions.map((q) => (q.id === editing ? draft : q)).filter((q) => q.id === editing || q.is_active)
    : questions.filter((q) => q.is_active).concat(editing === "new" ? [draft] : [])).filter(forCat);

  /** Move one choice of a saved question (dropdown or tick boxes) to a new place and save it. */
  async function moveOption(q: Question, from: number, to: number) {
    if (from === to || !q.options[from]) return;
    const next = [...q.options]; const [m] = next.splice(from, 1); next.splice(to, 0, m);
    await patch(q, { options: next }, "Choices re-ordered.");
  }

  /** Drop the dragged question in front of another one. The new order is saved at once. */
  async function dropOn(targetId: string) {
    const from = drag;
    setDrag(null); setOver(null);
    if (!from || from === targetId) return;
    const ids = questions.map((q) => q.id).filter((id) => id !== from);
    ids.splice(ids.indexOf(targetId), 0, from);
    try {
      await Promise.all(ids.map((id, i) => ({ id, pos: i + 1 })).filter(({ id, pos }) => questions.find((q) => q.id === id)?.position !== pos)
        .map(({ id, pos }) => api(`/admin/form-questions/${id}/`, { method: "PATCH", json: { position: pos } })));
      toast.success("New order saved.");
      list.reload();
    } catch (x) { toast.error((x as ApiError).message); list.reload(); }
  }
  const dnd = (id: string) => ({
    draggable: true,
    onDragStart: (e: React.DragEvent) => { setDrag(id); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", id); },
    onDragOver: (e: React.DragEvent) => { if (drag || dragKind) { e.preventDefault(); setOver(id); } },
    onDragLeave: () => setOver((o) => (o === id ? null : o)),
    onDrop: (e: React.DragEvent) => { e.preventDefault(); if (dragKind) dropKind(id); else void dropOn(id); },
    onDragEnd: () => { setDrag(null); setOver(null); },
  });
  const dndClass = (id: string) => `${drag === id ? "dragging" : ""} ${over === id && drag !== id ? "drop-here" : ""}`;
  const endZone = { onDragOver: (e: React.DragEvent) => { if (dragKind) { e.preventDefault(); setOver("end"); } }, onDragLeave: () => setOver((o) => (o === "end" ? null : o)), onDrop: (e: React.DragEvent) => { e.preventDefault(); dropKind(null); } };

  const needsOptions = form.kind === "select" || form.kind === "checks";
  const divName = divisions.find((d) => d.id === current)?.name ?? "";

  return (
    <div className="builder-page">
      <header className="builder-hero">
        <span className="builder-hero-icon"><Icon name="edit" size={26} /></span>
        <div><h1>Form builder</h1><p>Add inputs, dropdowns, tick boxes and more to the complaint form of each division. They appear for complainants and staff straight away.</p></div>
        <button type="button" className="builder-add" onClick={() => startNew()} disabled={!current}><Icon name="plus" size={18} />Add question</button>
      </header>

      {(meta.err || list.err) && <p className="error" role="alert">{meta.err || list.err}</p>}
      {(meta.loading && !meta.data) && <Loader />}

      <div className="builder-tabs" role="tablist" aria-label="Division">
        {divisions.map((d) => (
          <button key={d.id} type="button" role="tab" aria-selected={d.id === current} className={d.id === current ? "on" : ""} onClick={() => { setDivision(d.id); setEditing(null); }}>
            {d.name}<span>{counts(d.id)}</span>
          </button>
        ))}
      </div>

      {editing && (
        <form className="builder-editor" onSubmit={save} aria-busy={busy} aria-labelledby="builder-editor-title">
          <h2 id="builder-editor-title"><Icon name={editing === "new" ? "plus" : "edit"} size={20} />{editing === "new" ? `New question for ${divName}` : "Edit question"}</h2>
          <div className="builder-grid">
            <div className="builder-fields">
              <Field label="Question" required error={f("label")} hint="What the complainant is asked, for example: Which operator is it?">
                <input required maxLength={200} value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} ref={focusOnMount} />
              </Field>
              <div className="builder-kinds" role="radiogroup" aria-label="Answer type">
                {KINDS.map((k) => (
                  <label key={k.value} className={form.kind === k.value ? "on" : ""}>
                    <input type="radio" name="kind" value={k.value} checked={form.kind === k.value} onChange={() => setForm({ ...form, kind: k.value })} />
                    <Icon name={k.icon} size={18} /><b>{k.label}</b><small>{k.sample}</small>
                  </label>
                ))}
              </div>
              {needsOptions && (
                <ChoiceList label={form.kind === "select" ? "Dropdown choices" : "Tick box choices"} choices={form.options} error={f("options")} onChange={(options) => setForm({ ...form, options })} />
              )}
              <div className="row">
                <Field label="Asked for" error={f("category")} hint="Every category of the division, or just one.">
                  <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
                    <option value="">All categories in {divName}</option>
                    {categories.map((c) => <option key={c.id} value={c.id}>{c.name} only</option>)}
                  </select>
                </Field>
                <Field label="Help text" hint="Optional line shown under the question.">
                  <input maxLength={200} value={form.hint} onChange={(e) => setForm({ ...form, hint: e.target.value })} />
                </Field>
              </div>
              <label className="builder-required"><input type="checkbox" checked={form.required} onChange={(e) => setForm({ ...form, required: e.target.checked })} />Required: the complaint cannot be sent without an answer</label>
            </div>
            <aside className="builder-preview" aria-label="What the complainant sees">
              <span className="builder-preview-tag">PREVIEW</span>
              <div className="field">
                <span>{form.label || "Your question appears here"}{form.required && <span className="req"> *</span>}</span>
                {form.kind === "text" && <input disabled placeholder="Short answer" />}
                {form.kind === "textarea" && <textarea disabled rows={3} placeholder="Longer answer" />}
                {form.kind === "date" && <input disabled type="date" />}
                {form.kind === "yesno" && <div className="builder-yesno"><span>Yes</span><span>No</span></div>}
                {form.kind === "select" && <select disabled><option>Select</option>{optionList.map((o) => <option key={o}>{o}</option>)}</select>}
                {form.kind === "checks" && <div className="builder-checks">{(optionList.length ? optionList : ["Choice one", "Choice two"]).map((o) => <label key={o}><input type="checkbox" disabled />{o}</label>)}</div>}
                {form.hint && <small>{form.hint}</small>}
              </div>
            </aside>
          </div>
          {err && !Object.keys(err.fields).length && <p className="error" role="alert">{err.message}</p>}
          <div className="builder-actions">
            <button type="submit" className="btn" disabled={busy}><Icon name={busy ? "refresh" : "check"} />{busy ? "Saving…" : editing === "new" ? "Add question" : "Save changes"}</button>
            <button type="button" className="btn secondary" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      )}

      <section className="builder-list" aria-label={`Questions for ${divName}`}>
        <h2>Questions for {divName || "this division"} <span>{questions.filter((q) => q.is_active).length} on</span></h2>
        {questions.length > 1 && <p className="muted builder-drag-hint">Drag a question by its ⋮⋮ handle to change the order, or use the arrows.</p>}
        {list.loading && !list.data && <Loader />}
        {!list.loading && questions.length === 0 && <EmptyState icon="edit">No added questions yet. Press “Add question” to add the first input or dropdown.</EmptyState>}
        <ol>
          {questions.map((q, i) => {
            const k = KINDS.find((x) => x.value === q.kind);
            return (
              <li key={q.id} className={`${q.is_active ? "" : "off"} ${dndClass(q.id)}`} style={{ "--i": Math.min(i, 12) } as React.CSSProperties} {...dnd(q.id)}>
                <span className="builder-grip" aria-hidden="true" title="Drag to change the order">⋮⋮</span>
                <span className="builder-num">{i + 1}</span>
                <div className="builder-body">
                  <strong>{q.label}</strong>
                  <div className="builder-meta">
                    <span className="builder-pill"><Icon name={k?.icon ?? "edit"} size={13} />{k?.label}</span>
                    {q.required && <span className="builder-pill req">Required</span>}
                    <span className="builder-pill soft">{q.category ? q.category_name : "All categories"}</span>
                    {!q.is_active && <span className="builder-pill off">Switched off</span>}
                  </div>
                  {q.options.length > 0 && <OptionChips options={q.options} onMove={(a, b) => void moveOption(q, a, b)} />}
                </div>
                <div className="builder-row-actions">
                  <button type="button" className="mv up" aria-label="Move up" title="Move up" disabled={i === 0} onClick={() => void move(i, -1)}><Icon name="left" size={16} /></button>
                  <button type="button" className="mv down" aria-label="Move down" title="Move down" disabled={i === questions.length - 1} onClick={() => void move(i, 1)}><Icon name="right" size={16} /></button>
                  <button type="button" onClick={() => startEdit(q)}><Icon name="edit" size={16} />Edit</button>
                  <button type="button" onClick={() => void patch(q, { is_active: !q.is_active }, q.is_active ? "Switched off. It is no longer asked." : "Switched on.")}>{q.is_active ? "Switch off" : "Switch on"}</button>
                  <button type="button" className="danger" onClick={() => void remove(q)}><Icon name="trash" size={16} />Delete</button>
                </div>
              </li>
            );
          })}
        </ol>
      </section>

      <section className="builder-form" aria-label="The complaint form as it looks">
        <h2>Form preview <span>{cat?.name ?? ""}</span></h2>
        <p className="muted">This is the complaint form as the complainant sees it. {editing ? "Your question shows in it while you type." : "Drag the questions you added (marked ⋮⋮) to place them in a different order."}</p>
        <div className="builder-palette" aria-label="Answer types: drag one into the form">
          <b>Drag into the form:</b>
          {KINDS.map((k) => (
            <button type="button" key={k.value} className="builder-chip" draggable onClick={() => startNew(k.value)} title={`${k.label}: ${k.sample}`}
              onDragStart={(e) => { setDragKind(k.value); e.dataTransfer.effectAllowed = "copy"; e.dataTransfer.setData("text/plain", k.value); }}
              onDragEnd={() => { setDragKind(null); setOver(null); }}>
              <Icon name={k.icon} size={14} />{k.label}
            </button>
          ))}
        </div>
        {categories.length > 1 && (
          <div className="builder-tabs small" role="tablist" aria-label="Category to preview">
            {categories.map((c) => <button key={c.id} type="button" role="tab" aria-selected={c.id === cat?.id} className={c.id === cat?.id ? "on" : ""} onClick={() => setPreviewCat(c.id)}>{c.name}</button>)}
          </div>
        )}
        {!cat && <EmptyState icon="category">No categories in this division yet.</EmptyState>}
        {cat && (
          <div className="card complaint-form builder-live">
            <section className="form-section">
              <div className="complaint-section-heading"><span className="form-section-icon"><Icon name="users" size={23} /></span><div><span className="form-section-step">SECTION 02</span><h2>Your details</h2><p className="section-description">Tell us who is making this complaint and how we can contact you.</p></div></div>
              <div className="row"><PreviewInput label="CID number" type="text" required hint="11 digits. The name is filled in from the citizen registry." /><PreviewInput label="Name" type="text" required /><PreviewInput label="Contact number" type="text" required hint="8-digit Bhutan number" /><PreviewInput label="Email" type="text" hint="Optional. Used for the acknowledgement and updates." /></div>
            </section>
            <section className="form-section complaint-details">
              <div className="complaint-section-heading"><span className="form-section-icon"><Icon name="complaint" size={23} /></span><div><span className="form-section-step">SECTION 03</span><h2>Your complaint</h2><p className="section-description">Share the details and supporting evidence. Submission date and time are recorded automatically.</p></div></div>
              {(cat.form?.fields ?? []).map((q) => <PreviewInput key={q.key} label={q.label} type={q.type} options={q.options} required={!!q.required} hint={q.hint} />)}
              {shown.map((q) => (
                <div key={q.id} className={`sheet-added ${q.id === "draft" || q.id === editing ? "is-draft" : ""} ${dndClass(q.id)}`} {...(q.id === "draft" || q.id === editing ? {} : dnd(q.id))}>
                  {q.id === "draft" || q.id === editing ? <span className="sheet-new">{q.id === "draft" ? "NEW" : "EDITING"}</span> : <span className="builder-grip" aria-hidden="true" title="Drag to change the order">⋮⋮</span>}
                  <PreviewInput label={q.label} type={q.kind} options={q.options} required={q.required} hint={q.hint} onReorder={q.id !== "draft" && q.id !== editing ? (a, b) => void moveOption(q, a, b) : undefined} />
                  {q.id !== "draft" && q.id !== editing && <button type="button" className="sheet-edit" onClick={() => startEdit(q)}><Icon name="edit" size={14} />Edit</button>}
                  {q.id !== "draft" && q.id !== editing && <button type="button" className="sheet-edit danger" onClick={() => void remove(q)}><Icon name="trash" size={14} />Delete</button>}
                </div>
              ))}
              <div className={`sheet-end ${dragKind ? "ready" : ""} ${over === "end" ? "over" : ""}`} {...endZone}>{dragKind ? "Drop here to add the question at the end" : "Drop an answer type here to add a question"}</div>
              <PreviewInput label={cat.form?.description?.label ?? "Detailed description of the complaint"} type="textarea" required={cat.form?.description ? !!cat.form.description.required : true} />
            </section>
          </div>
        )}
      </section>

      <section className="builtin" aria-label={`Built-in questions of ${divName}`}>
        <h2>Built-in questions <span>{categories.length} {categories.length === 1 ? "category" : "categories"}</span></h2>
        <p className="muted">These come with the system for each category and are shown on the complaint form together with the questions you add above. They are fixed here; the ones you add can be changed at any time.</p>
        {categories.length === 0 && <EmptyState icon="category">No categories in this division yet.</EmptyState>}
        {categories.map((c, i) => {
          const added = questions.filter((q) => q.is_active && (!q.category || q.category === c.id)).length;
          return (
            <details key={c.id} className="builtin-cat" style={{ "--i": Math.min(i, 12) } as React.CSSProperties}>
              <summary>
                <span className="builtin-name">{c.name}</span>
                <span className="builder-pill">{c.form ? `${c.form.fields.length} built in` : "Standard form"}</span>
                {added > 0 && <span className="builder-pill soft">+{added} added by you</span>}
              </summary>
              <BuiltIn cat={c} />
            </details>
          );
        })}
      </section>
    </div>
  );
}
