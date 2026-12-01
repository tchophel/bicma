import Swal from "sweetalert2";

type Kind = "error" | "warning" | "info" | "success";

/** A centred SweetAlert2 pop-up for messages the user must read (for example why a Bhutan NDI sign-in was refused). */
export function showAlert(kind: Kind, title: string, text: string) {
  return Swal.fire({ icon: kind, title, text, confirmButtonText: "OK", confirmButtonColor: "#e8590c", allowOutsideClick: true });
}

/** The pop-up for a finished-but-refused NDI sign-in: no account, details that do not match, declined or expired. */
export function ndiAlert(status: string, detail?: string) {
  const text = detail ?? "Sign-in did not complete.";
  if (status === "no_account") return showAlert("error", "No account found", text);
  if (status === "mismatch") return showAlert("warning", "Details do not match", text);
  if (status === "expired") return showAlert("info", "Sign-in expired", text);
  return showAlert("error", "Sign-in failed", text);
}
