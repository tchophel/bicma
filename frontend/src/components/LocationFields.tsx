import type { Meta } from "../types";
import { Field } from "./ui";

/** Dzongkhag, then a Gewog of that Dzongkhag, then a free-text specific place. Nothing is preselected; Dzongkhag and Gewog are required. */
export function LocationFields({ meta, dzongkhag, gewog, detail, onChange, errors, labelPrefix = "", detailLabel = "Specific location", detailHint = "Optional. Village, landmark or street, so officials can find the place.", required = true, gewogRequired = required }: {
  meta: Meta; dzongkhag: string; gewog: string; detail: string;
  onChange: (patch: { dzongkhag?: string; gewog?: string; detail?: string }) => void;
  errors: { dzongkhag?: string; gewog?: string; detail?: string };
  labelPrefix?: string; detailLabel?: string; detailHint?: string; required?: boolean; gewogRequired?: boolean;
}) {
  const gewogs = (meta.gewogs ?? []).filter((g) => g.dzongkhag === dzongkhag);
  return (
    <>
      <Field label={`${labelPrefix}Location (Dzongkhag)`} required={required} error={errors.dzongkhag}>
        <select required={required} value={dzongkhag} onChange={(e) => onChange({ dzongkhag: e.target.value, gewog: "" })}>
          <option value="">Select Dzongkhag</option>{meta.dzongkhags.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </Field>
      <Field label={`${labelPrefix}Gewog`} required={gewogRequired} error={errors.gewog} hint={dzongkhag ? undefined : "Choose the Dzongkhag first."}>
        <select required={gewogRequired} disabled={!dzongkhag} value={gewog} onChange={(e) => onChange({ gewog: e.target.value })}>
          <option value="">{dzongkhag ? "Select Gewog" : "Select Dzongkhag first"}</option>{gewogs.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
      </Field>
      <Field label={`${labelPrefix}${detailLabel}`} error={errors.detail} hint={detailHint}>
        <input maxLength={200} autoComplete="off" value={detail} onChange={(e) => onChange({ detail: e.target.value })} />
      </Field>
    </>
  );
}
