import { Component, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, ensureCsrf } from "../../api";
import { useAuth } from "../../auth";
import { Loader } from "../../components/Loader";
import { ndiAlert } from "../../alert";
import type { User } from "../../types";

interface Poll { status: "pending" | "verified" | "failed" | "expired" | "no_account" | "mismatch"; detail?: string; user?: User }

/** Where the Bhutan NDI wallet sends the user back after they share their proof (same-device sign-in).
 *  The thread id is the one this browser's session remembers, so the page only has to ask the server and wait for the result. */
const BACK_HINT = "If you have a BICMA account, go back to the browser you started the sign-in from (for example Chrome) and you will be signed in there. If you do not have an account, contact your Administrator.";

/** Never leave the return page blank: if anything in it throws, show the same hint instead. */
class ReturnGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <div className="card" style={{ maxWidth: 440, width: "calc(100% - 24px)", margin: "clamp(1rem, 6vh, 3rem) auto", textAlign: "center" }}><p>{BACK_HINT}</p><Link className="btn" to="/staff">Back to sign in</Link></div>
      : this.props.children;
  }
}

export function NdiReturn() {
  return <ReturnGuard><NdiReturnInner /></ReturnGuard>;
}

function NdiReturnInner() {
  const { acceptUser } = useAuth();
  const navigate = useNavigate();
  const [message, setMessage] = useState("");
  // The wallet adds a one-time response_code to this address. It is kept in memory only: the address bar is cleaned right away
  // so it does not stay in the history, and it is only ever sent to our own backend.
  const code = useRef(new URLSearchParams(window.location.search).get("response_code") ?? "");

  useEffect(() => {
    if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
    let alive = true;
    const until = Date.now() + 120_000;
    const poll = async () => {
      try {
        if (code.current) {  // a fresh browser (e.g. Safari after starting in Chrome) has no CSRF cookie yet
          if (!document.cookie.includes("csrftoken=")) await ensureCsrf();
          // ask the backend to confirm the proof with NDI and fetch the verified result
          const c = await api<{ status: Poll["status"] | "stored" | "unknown" | "elsewhere"; detail?: string; elsewhere?: boolean }>("/auth/ndi/return/", { json: { response_code: code.current } });
          if (!alive) return;
          if (c.elsewhere) {  // this browser did not start the sign-in (iPhone Safari): show the outcome, never sign in here
            if (c.status === "pending") { if (Date.now() > until) setMessage(BACK_HINT); else window.setTimeout(poll, 2000); return; }
            code.current = "";
            setMessage(c.detail || BACK_HINT);
            if (c.status !== "elsewhere") void ndiAlert(c.status as Poll["status"], c.detail);
            return;
          }
          if (c.status !== "pending") code.current = "";  // the code is single-use: only repeat while NDI says it is not finished
          if (c.status === "mismatch" || c.status === "unknown") { sessionStorage.removeItem("ndi-pending"); setMessage("This return does not match the sign-in you started. Please start again from the sign-in page."); return; }
        }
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
        const noSession = [403, 404].includes((x as ApiError).status);  // 403 = no CSRF/session cookie, 404 = unknown sign-in: this browser did not start it
        setMessage(!m || noSession ? `This browser did not start the sign-in. ${BACK_HINT}` : m);
        return;
      }
      if (Date.now() > until) { setMessage("This sign-in request has expired."); return; }
      window.setTimeout(poll, 2000);
    };
    void poll();
    return () => { alive = false; };
  }, [acceptUser, navigate]);

  return (
    <div className="card" style={{ maxWidth: 440, width: "calc(100% - 24px)", margin: "clamp(1rem, 6vh, 3rem) auto", textAlign: "center", overflowWrap: "anywhere" }}>
      {message
        ? <><p className="error" role="alert">{message}</p><Link className="btn" to="/staff">Back to sign in</Link></>
        : <><Loader label="Completing your sign-in" /><p style={{ marginTop: "1rem", fontSize: "0.9rem" }}>{BACK_HINT}</p></>}
    </div>
  );
}
