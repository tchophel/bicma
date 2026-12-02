import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../../api";
import { useAuth } from "../../auth";
import { Loader } from "../../components/Loader";
import { ndiAlert } from "../../alert";
import type { User } from "../../types";

interface Poll { status: "pending" | "verified" | "failed" | "expired" | "no_account" | "mismatch"; detail?: string; user?: User }

/** Where the Bhutan NDI wallet sends the user back after they share their proof (same-device sign-in).
 *  The thread id is the one this browser's session remembers, so the page only has to ask the server and wait for the result. */
export function NdiReturn() {
  const { acceptUser } = useAuth();
  const navigate = useNavigate();
  const [message, setMessage] = useState("");

  useEffect(() => {
    let alive = true;
    const until = Date.now() + 120_000;
    const poll = async () => {
      try {
        const r = await api<Poll>("/auth/ndi/status/");
        if (!alive) return;
        if (r.status === "verified" && r.user) { sessionStorage.removeItem("ndi-pending"); await acceptUser(r.user); navigate("/staff", { replace: true }); return; }
        if (r.status !== "pending") { sessionStorage.removeItem("ndi-pending"); setMessage(r.detail ?? "Sign-in did not complete."); void ndiAlert(r.status, r.detail); return; }
      } catch (x) {
        if (!alive) return;
        // The sign-in may already have been completed by the page that was open before the wallet: if so, just go in.
        try { const me = await api<User>("/auth/me/"); if (alive && me) { sessionStorage.removeItem("ndi-pending"); await acceptUser(me); navigate("/staff", { replace: true }); return; } } catch { /* not signed in */ }
        if (!alive) return;
        const m = (x as ApiError).message || "";
        setMessage(!m || m === "Unknown sign-in request." ? "We could not match this return to your sign-in. Please open the sign-in page in the same browser you started from and try again." : m);
        return;
      }
      if (Date.now() > until) { setMessage("This sign-in request has expired."); return; }
      window.setTimeout(poll, 1500);
    };
    void poll();
    return () => { alive = false; };
  }, [acceptUser, navigate]);

  return (
    <div className="card" style={{ maxWidth: 440, width: "calc(100% - 24px)", margin: "clamp(1rem, 6vh, 3rem) auto", textAlign: "center", overflowWrap: "anywhere" }}>
      {message
        ? <><p className="error" role="alert">{message}</p><Link className="btn" to="/staff">Back to sign in</Link></>
        : <Loader label="Completing your sign-in" />}
    </div>
  );
}
