import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { FontAwesomeIcon } from "@fortawesome/react-fontawesome";
import { faPhoneVolume } from "@fortawesome/free-solid-svg-icons";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import type { User } from "../types";
import { Loader } from "./Loader";
import { ndiAlert } from "../alert";
import "../styles/NdiLogin.css";

interface Start { threadId: string; deepLinkURL: string; qr: string; expiresIn: number; resumed?: boolean }
interface Poll { status: "pending" | "verified" | "failed" | "expired" | "no_account" | "mismatch"; detail?: string; user?: User }

// Official Bhutan NDI links. The video guide and store pages are the NDI defaults: replace with the exact tutorial / app URLs if GovTech gives them.
const VIDEO_GUIDE = "https://www.youtube.com/@BhutanNDI/playlists";
const PLAY_STORE = "https://play.google.com/store/search?q=Bhutan%20NDI&c=apps";
const APP_STORE = "https://apps.apple.com/us/search?term=Bhutan%20NDI";
const PENDING = "ndi-pending"; // {threadId, until}: lets the page pick the sign-in up again after the phone's browser was paused or reloaded while the wallet was open
const isMobile = () => typeof window !== "undefined" && window.matchMedia("(max-width: 700px), (pointer: coarse)").matches;

const Title = ({ children }: { children: ReactNode }) => <h2 className="ndi-title">{children}</h2>;

/** Bhutan NDI sign-in (follows "Bhutan NDI UI Specifications v3"): shows a QR code (and a wallet deep link), then polls until the wallet result arrives. */
export function NdiLogin({ onError, rememberMe = false }: { onError: (message: string) => void; rememberMe?: boolean }) {
  const { acceptUser } = useAuth();
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState<Start | null>(null);
  const [message, setMessage] = useState("");
  const [starting, setStarting] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  const stop = useCallback(() => { window.clearTimeout(timer.current); timer.current = undefined; }, []);

  const begin = useCallback(async () => {
    stop(); setMessage(""); setStart(null); setStarting(true); setOpen(true);
    try {
      const st = await api<Start>("/auth/ndi/start/", { json: { remember_me: rememberMe } });
      sessionStorage.setItem(PENDING, JSON.stringify({ threadId: st.threadId, until: Date.now() + st.expiresIn * 1000 }));
      setStart(st);
    }
    catch (x) { setOpen(false); onError((x as ApiError).message); }
    finally { setStarting(false); }
  }, [onError, stop]);

  // Come back from the phone's wallet app: pick up a sign-in that was started before the browser was paused or reloaded.
  useEffect(() => {
    try {
      const p = JSON.parse(sessionStorage.getItem(PENDING) ?? "null") as { threadId: string; until: number } | null;
      if (p && p.until > Date.now()) { setStart({ threadId: p.threadId, deepLinkURL: "", qr: "", expiresIn: (p.until - Date.now()) / 1000, resumed: true }); setOpen(true); }
      else sessionStorage.removeItem(PENDING);
    } catch { sessionStorage.removeItem(PENDING); }
  }, []);

  const pollNow = useRef<() => void>(() => {});
  useEffect(() => {
    if (!open || !start) return;
    const until = Date.now() + start.expiresIn * 1000;
    let running = false;
    const poll = async () => {
      if (running) return;
      running = true; window.clearTimeout(timer.current);
      try {
        const r = await api<Poll>(`/auth/ndi/status/?threadId=${encodeURIComponent(start.threadId)}`);
        if (r.status === "verified" && r.user) { stop(); sessionStorage.removeItem(PENDING); setOpen(false); await acceptUser(r.user); return; }
        if (r.status !== "pending") { sessionStorage.removeItem(PENDING); stop(); setOpen(false); void ndiAlert(r.status, r.detail); return; }
      } catch (x) { sessionStorage.removeItem(PENDING); setMessage((x as ApiError).message); return; }
      finally { running = false; }
      if (Date.now() > until) { sessionStorage.removeItem(PENDING); stop(); setOpen(false); void ndiAlert("expired", "This sign-in request has expired. Start again."); return; }
      timer.current = window.setTimeout(poll, 2000);
    };
    pollNow.current = poll;
    timer.current = window.setTimeout(poll, start.resumed ? 0 : 2000);
    return () => { stop(); pollNow.current = () => {}; };
  }, [open, start, acceptUser, stop]);

  // Back on the page (after approving in the wallet app): check straight away instead of waiting for the paused timer.
  useEffect(() => {
    const back = () => { if (document.visibilityState === "visible") pollNow.current(); };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("pageshow", back);
    window.addEventListener("focus", back);
    return () => { document.removeEventListener("visibilitychange", back); window.removeEventListener("pageshow", back); window.removeEventListener("focus", back); };
  }, []);

  const close = () => { stop(); sessionStorage.removeItem(PENDING); setOpen(false); };
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  const closeRef = useRef(close); closeRef.current = close;
  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    const h = (e: MouseEvent) => { if (e.target === d) closeRef.current(); };
    d.addEventListener("click", h);
    return () => d.removeEventListener("click", h);
  }, []);
  const mobile = open && isMobile();
  return (
    <>
      <button type="button" className="ndi-btn" onClick={begin} disabled={starting}>
        <img src="/ButtonNDILogo.svg" alt="" width={34} height={34} />
        <span>Login with Bhutan NDI</span>
      </button>
      <dialog ref={dialog} className="ndi-popup" aria-label="Login with Bhutan NDI"
        onCancel={(e) => { e.preventDefault(); close(); }}>
        {open && (
          <div className="ndi-card">
            <button type="button" className="ndi-close" aria-label="Close" onClick={close}>×</button>
            {mobile
              ? <Title>Login with <span>Bhutan NDI</span> Wallet</Title>
              : <Title>Scan with <span>Bhutan NDI</span> Wallet</Title>}
            {(!start || start.resumed) && !message && <Loader label={start ? "Checking your sign-in" : "Preparing your sign-in"} />}
            {mobile && start && !start.resumed && !message && (
              <>
                <a className="ndi-open" href={start.deepLinkURL}>Open Bhutan NDI Wallet</a>
                <div className="ndi-or" aria-hidden="true"><span>OR</span></div>
              </>
            )}
            {start && !start.resumed && !message && (start.qr
              ? <div className="ndi-qr-frame"><img src={start.qr} alt="QR code to scan with the Bhutan NDI wallet" width={190} height={190} /></div>
              : <p className="error" role="alert">The QR code could not be drawn.{start.deepLinkURL ? " Use Open Bhutan NDI Wallet." : ""}</p>)}
            {message && (
              <div className="ndi-message">
                <p className="error" role="alert">{message}</p>
                <button type="button" className="ndi-open" onClick={begin}>Try again</button>
              </div>
            )}
            <ol className="ndi-steps">
              <li>Open Bhutan NDI Wallet on your phone</li>
              <li>Tap the Scan button <img src="/ndi-scan.png" alt="" width={27} height={27} /> located on the menu bar and scan the QR code</li>
            </ol>
            <a className="ndi-video" href={VIDEO_GUIDE} target="_blank" rel="noreferrer">Watch video guide
              <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="10" fill="currentColor" /><path d="M8 6.2v7.6l6-3.8z" fill="#f8f8f8" /></svg>
            </a>
            <p className="ndi-download">Don’t have the Bhutan NDI Wallet? <strong>Download Now!</strong></p>
            <div className="ndi-stores">
              <a className="ndi-store" href={PLAY_STORE} target="_blank" rel="noreferrer" aria-label="Get it on Google Play">
                <svg width="26" height="28" viewBox="0 0 26 28" aria-hidden="true"><path d="M1 1.5v25L14 14z" fill="#00d7fe" /><path d="M1 1.5 18.5 11 14 14z" fill="#00f076" /><path d="M1 26.5 18.5 17 14 14z" fill="#ff3a44" /><path d="M18.5 11l5 3-5 3L14 14z" fill="#ffd500" /></svg>
                <span><small>GET IT ON</small>Google Play</span>
              </a>
              <a className="ndi-store" href={APP_STORE} target="_blank" rel="noreferrer" aria-label="Download on the App Store">
                <svg width="22" height="26" viewBox="0 0 24 24.5" aria-hidden="true"><path fill="#fff" d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701" /></svg>
                <span><small>Download on the</small>App Store</span>
              </a>
            </div>
            <p className="ndi-support-title">Get Support</p>
            <p className="ndi-support">
              <a href="mailto:ndifeedback@bhutanndi.bt"><svg width="18" height="18" fill="#5AC994" viewBox="0 0 16 16" aria-hidden="true"><path d="M0 4a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2zm2-1a1 1 0 0 0-1 1v.217l7 4.2 7-4.2V4a1 1 0 0 0-1-1zm13 2.383-4.708 2.825L15 11.105zm-.034 6.876-5.64-3.471L8 9.583l-1.326-.795-5.64 3.47A1 1 0 0 0 2 13h12a1 1 0 0 0 .966-.741M1 11.105l4.708-2.897L1 5.383z" /></svg>ndifeedback@bhutanndi.bt</a>
              <a href="tel:1199"><FontAwesomeIcon icon={faPhoneVolume} color="#5AC994" fixedWidth />1199</a>
            </p>
          </div>
        )}
      </dialog>
    </>
  );
}
