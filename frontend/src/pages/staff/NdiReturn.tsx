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
      } catch (x) { if (alive) setMessage((x as ApiError).message || "Sign-in did not complete."); return; }
      if (Date.now() > until) { setMessage("This sign-in request has expired."); return; }
      window.setTimeout(poll, 1500);
    };
    void poll();
    return () => { alive = false; };
  }, [acceptUser, navigate]);

  return (
    <div className="card" style={{ maxWidth: 440, margin: "3rem auto", textAlign: "center" }}>
      {message
        ? <><p className="error" role="alert">{message}</p><Link className="btn" to="/staff">Back to sign in</Link></>
        : <Loader label="Completing your sign-in" />}
    </div>
  );
}
