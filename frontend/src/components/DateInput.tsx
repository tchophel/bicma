import { useEffect, useRef, useState, type InputHTMLAttributes } from "react";
import { Icon } from "./Icon";

/** A date field that always reads day / month / year (DD/MM/YYYY), whatever the phone or browser language is.
 *  It takes and gives the date as YYYY-MM-DD (what the server stores), like a normal date input. */

const toText = (iso: string) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  return m ? `${m[3]}/${m[2]}/${m[1]}` : "";
};

const toIso = (text: string) => {
  const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(text);
  if (!m) return null;
  const [d, mo, y] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const date = new Date(Date.UTC(y, mo - 1, d));
  if (y < 1900 || date.getUTCFullYear() !== y || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== d) return null;  // 31/02/2000 etc.
  return `${m[3]}-${m[2]}-${m[1]}`;
};

/** Digits only, with the slashes put in as the person types: 02011999 -> 02/01/1999. */
const mask = (raw: string) => {
  const d = raw.replace(/\D/g, "").slice(0, 8);
  return d.length > 4 ? `${d.slice(0, 2)}/${d.slice(2, 4)}/${d.slice(4)}` : d.length > 2 ? `${d.slice(0, 2)}/${d.slice(2)}` : d;
};

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "onChange" | "min" | "max"> & {
  value: string;
  onChange: (e: { target: { value: string } }) => void;
  min?: string;
  max?: string;
  /** Adds a calendar button that opens the browser's date picker; typing DD/MM/YYYY still works. */
  picker?: boolean;
};

export function DateInput({ value, onChange, min, max, onBlur, picker, ...rest }: Props) {
  const [text, setText] = useState(toText(value));
  const [bad, setBad] = useState("");
  // The value changed from outside (form reset, saved record loaded): show it.
  useEffect(() => { if (toIso(text) !== (value || null) && !(value === "" && text !== "" && toIso(text) === null)) setText(toText(value)); }, [value]);  // eslint-disable-line react-hooks/exhaustive-deps

  const nativeRef = useRef<HTMLInputElement>(null);
  const problem = (iso: string) => (min && iso < min ? "That date is too early." : max && iso > max ? "That date is in the future." : "");

  const field = (
    <input {...rest} type="text" inputMode="numeric" autoComplete="off" placeholder="DD/MM/YYYY" maxLength={10} value={text}
      pattern="\d{2}/\d{2}/\d{4}" title="Day/Month/Year, for example 02/01/1999" aria-invalid={bad ? true : undefined}
      onChange={(e) => {
        const t = mask(e.target.value);
        setText(t);
        if (t === "") { setBad(""); e.target.setCustomValidity(""); onChange({ target: { value: "" } }); return; }
        const iso = toIso(t);
        if (!iso) { e.target.setCustomValidity("Enter the date as DD/MM/YYYY."); setBad(""); if (value) onChange({ target: { value: "" } }); return; }
        const p = problem(iso);
        e.target.setCustomValidity(p);
        setBad(p);
        onChange({ target: { value: p ? "" : iso } });
      }}
      onBlur={(e) => { onBlur?.(e); if (bad) e.target.reportValidity(); }} />
  );
  if (!picker) return field;
  // The calendar is the browser's own date picker on a hidden date input; what is picked fills the typed box.
  return (
    <span className="date-picker-wrap">
      {field}
      <input ref={nativeRef} type="date" className="date-picker-native" tabIndex={-1} aria-hidden="true" min={min} max={max} value={value || ""}
        onChange={(e) => { const iso = e.target.value; setText(toText(iso)); setBad(""); onChange({ target: { value: iso } }); }} />
      <button type="button" className="date-picker-btn" aria-label="Choose a date from the calendar" title="Choose a date"
        onClick={() => { const n = nativeRef.current; if (!n) return; try { n.showPicker(); } catch { n.focus(); n.click(); } }}>
        <Icon name="calendar" size={18} />
      </button>
    </span>
  );
}
