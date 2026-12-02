import Swal from "sweetalert2";
import "./styles/Alert.css";

type Kind = "error" | "warning" | "info" | "success";

/** A centred SweetAlert2 auto-close pop-up for messages the user must read (for example why a Bhutan NDI sign-in was refused). */
export function showAlert(kind: Kind, title: string, text: string) {
  // Auto-close alert: closes itself after a few seconds (a progress bar shows the time left; hovering pauses it).
  return Swal.fire({
    icon: kind, title, text, timer: 6000, customClass: { popup: `bicma-alert bicma-alert-${kind}`, title: "bicma-alert-title" }, timerProgressBar: true, showConfirmButton: false, allowOutsideClick: true,
    didOpen: (el) => { el.addEventListener("mouseenter", Swal.stopTimer); el.addEventListener("mouseleave", Swal.resumeTimer); },
  });
}

/** The pop-up for a finished-but-refused NDI sign-in: no account, details that do not match, declined or expired. */
export function ndiAlert(status: string, detail?: string) {
  const text = detail ?? "Sign-in did not complete.";
  if (status === "no_account") return showAlert("error", "No account found", text);
  if (status === "mismatch") return showAlert("warning", "Details do not match", text);
  if (status === "expired") return showAlert("info", "Sign-in expired", text);
  return showAlert("error", "Sign-in failed", text);
}
