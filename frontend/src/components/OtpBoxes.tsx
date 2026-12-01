import { useRef, type ClipboardEvent, type KeyboardEvent } from "react";
import "../styles/OtpBoxes.css";

/** A one-time code entered in separate boxes: one digit each, auto-advance, backspace goes back, paste fills them all. */
export function OtpBoxes({ value, onChange, length = 6, label = "One-time code", focusFirst = false, invalid = false, describedBy }: {
  value: string; onChange: (v: string) => void; length?: number; label?: string; focusFirst?: boolean; invalid?: boolean; describedBy?: string;
}) {
  const refs = useRef<(HTMLInputElement | null)[]>([]);
  const digits = Array.from({ length }, (_, i) => value[i] ?? "");
  const focus = (i: number) => refs.current[Math.max(0, Math.min(length - 1, i))]?.focus();
  const set = (i: number, d: string) => {
    const next = digits.slice();
    next[i] = d;
    onChange(next.join("").slice(0, length));
  };
  function onInput(i: number, raw: string) {
    const typed = raw.replace(/\D/g, "");
    if (!typed) { set(i, ""); return; }
    if (typed.length > 1) {  // several digits at once (autofill or fast typing): spread them from this box
      const next = digits.slice();
      typed.slice(0, length - i).split("").forEach((d, k) => { next[i + k] = d; });
      onChange(next.join("").slice(0, length));
      focus(i + typed.length);
      return;
    }
    set(i, typed);
    focus(i + 1);
  }
  function onKey(i: number, e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Backspace" && !digits[i]) { e.preventDefault(); set(Math.max(0, i - 1), ""); focus(i - 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); focus(i - 1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); focus(i + 1); }
  }
  function onPaste(e: ClipboardEvent<HTMLInputElement>) {
    const pasted = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, length);
    if (!pasted) return;
    e.preventDefault();
    onChange(pasted);
    focus(pasted.length);
  }
  return (
    <div className="otp-boxes" role="group" aria-label={label}>
      {digits.map((d, i) => (
        <span className="otp-box-slot" key={i} style={{ animationDelay: `${i * 75}ms` }}>
        <input ref={(el) => { refs.current[i] = el; if (el && i === 0 && focusFirst && !el.dataset.focused) { el.dataset.focused = "1"; el.focus(); } }} className={`otp-box${invalid ? " invalid" : ""}${d ? " filled" : ""}`} value={d} inputMode="numeric" aria-invalid={invalid} aria-describedby={describedBy}
          autoComplete={i === 0 ? "one-time-code" : "off"} maxLength={length} pattern="\d" aria-label={`${label}, digit ${i + 1} of ${length}`}
          onChange={(e) => onInput(i, e.target.value)} onKeyDown={(e) => onKey(i, e)} onPaste={onPaste} onFocus={(e) => e.target.select()} />
        </span>
      ))}
    </div>
  );
}
