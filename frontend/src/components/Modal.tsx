import { useEffect, useId, useRef, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import "../styles/Modal.css";

/** Popup dialog for create/edit forms. Closes on Esc, the close button or a click outside (unless `busy`). */
export function Modal({ open, onClose, title, icon = "plus", busy = false, wide = false, children }: {
  open: boolean; onClose: () => void; title: string; icon?: IconName; busy?: boolean; wide?: boolean; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  const busyRef = useRef(busy); busyRef.current = busy;
  const closeRef = useRef(onClose); closeRef.current = onClose;
  // Click on the backdrop (the dialog element itself) closes it. Wired outside JSX: the dialog is not an interactive control.
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    const h = (e: MouseEvent) => { if (e.target === d && !busyRef.current) closeRef.current(); };
    d.addEventListener("click", h);
    return () => d.removeEventListener("click", h);
  }, []);
  return (
    <dialog ref={ref} className={`modal ${wide ? "wide" : ""}`} aria-labelledby={titleId}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      {open && (
        <div className="modal-card">
          <header className="modal-head">
            <span className="icon-tile" aria-hidden="true"><Icon name={icon} size={20} /></span>
            <h2 id={titleId}>{title}</h2>
            <button type="button" className="icon-btn" aria-label="Close" disabled={busy} onClick={onClose}><Icon name="close" size={18} /></button>
          </header>
          <div className="modal-body">{children}</div>
        </div>
      )}
    </dialog>
  );
}
