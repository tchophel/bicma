import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import "./styles/AuthFeedback.css";
import { api, ensureCsrf } from "./api";
import type { User } from "./types";
import { applyTheme } from "./theme";
import { showAlert } from "./alert";

/** A signed-in person who has not touched the page for this long is signed out. */
const IDLE_LIMIT_MS = 60 * 60 * 1000;
const ACTIVITY_KEY = "bicma-last-activity";  // shared by every open tab, so activity in one tab keeps the others signed in
const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "scroll", "touchstart"] as const;

interface AuthState {
  user: User | null;
  setUser: (u: User | null) => void;
  loading: boolean;
  login: (email: string, password: string, rememberMe?: boolean) => Promise<void>;
  logout: () => Promise<void>;
  /** Accept a user the server has already signed in (for example through Bhutan NDI). */
  acceptUser: (u: User) => Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [feedback, setFeedback] = useState<{ kind: "login" | "logout"; id: number; progress: number; complete: boolean } | null>(null);
  const finishAnimation = useRef<(() => void) | null>(null);
  const waitForAnimation = useCallback(() => new Promise<void>((resolve) => {
    finishAnimation.current = resolve;
    setFeedback((f) => f && { ...f, complete: true });
  }), []);
  useEffect(() => {
    if (!feedback || feedback.progress < 100) return;
    const timer = setTimeout(() => {
      setFeedback(null);
      finishAnimation.current?.();
      finishAnimation.current = null;
    }, 100);
    return () => clearTimeout(timer);
  }, [feedback]);
  const feedbackId = feedback?.id;
  const feedbackComplete = feedback?.complete;
  useEffect(() => {
    if (feedbackId === undefined) return;
    const timer = setInterval(() => {
      setFeedback((f) => {
        if (!f || f.id !== feedbackId || f.progress >= (f.complete ? 100 : 95)) return f;
        return { ...f, progress: f.progress + 1 };
      });
    }, 25);
    return () => clearInterval(timer);
  }, [feedbackId, feedbackComplete]);
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => { applyTheme(user?.theme); }, [user?.theme]);  // each person sees their own dashboard colour; signed out = default

  // Sign out after an hour without use. Only the person's own actions count: the page's background refreshes do not.
  useEffect(() => {
    if (!user) return;
    const read = () => Number(localStorage.getItem(ACTIVITY_KEY)) || 0;
    // A page reopened after the limit (for example a remembered session) must not start a fresh hour.
    if (!read() || Date.now() - read() > IDLE_LIMIT_MS) localStorage.setItem(ACTIVITY_KEY, String(Date.now()));
    let last = 0;
    const touch = () => {
      const now = Date.now();
      if (now - last < 15000) return;  // at most one write every 15 s
      last = now;
      localStorage.setItem(ACTIVITY_KEY, String(now));
    };
    let ended = false;
    const check = () => {
      if (ended || Date.now() - read() < IDLE_LIMIT_MS) return;
      ended = true;
      localStorage.removeItem(ACTIVITY_KEY);
      void api("/auth/logout/", { method: "POST" }).catch(() => { /* the session may already be gone */ }).then(() => ensureCsrf().catch(() => {})).finally(() => {
        setUser(null);
        void showAlert("info", "Signed out", "You were signed out because the dashboard was not used for 1 hour. Please sign in again.");
      });
    };
    ACTIVITY_EVENTS.forEach((e) => window.addEventListener(e, touch, { passive: true }));
    const timer = setInterval(check, 30000);
    const onShow = () => { if (document.visibilityState === "visible") check(); };
    document.addEventListener("visibilitychange", onShow);
    window.addEventListener("focus", check);
    check();
    return () => {
      ACTIVITY_EVENTS.forEach((e) => window.removeEventListener(e, touch));
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
      window.removeEventListener("focus", check);
    };
  }, [user]);

  useEffect(() => {
    // Never overwrite a user who signed in while this first check was still running.
    // The CSRF cookie and "who am I" do not depend on each other, so ask for both at once.
    Promise.all([ensureCsrf(), api<User>("/auth/me/")])
      .then(([, u]) => setUser((prev) => prev ?? u))
      .catch(() => { /* not signed in: user stays null */ })
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (email: string, password: string, rememberMe = false) => {
    setFeedback({ kind: "login", id: Date.now(), progress: 1, complete: false });
    try {
      await ensureCsrf();
      const signedInUser = await api<User>("/auth/login/", { json: { email, password, remember_me: rememberMe } });
      await ensureCsrf(); // CSRF token rotates on login
      await waitForAnimation();
      setUser(signedInUser);
    } catch (error) {
      setFeedback(null);
      throw error;
    }
  }, [waitForAnimation]);

  const acceptUser = useCallback(async (u: User) => {
    setFeedback({ kind: "login", id: Date.now(), progress: 1, complete: false });
    try {
      await ensureCsrf();
      await waitForAnimation();
      setUser(u);
    } catch (error) {
      setFeedback(null);
      throw error;
    }
  }, [waitForAnimation]);

  const logout = useCallback(async () => {
    setFeedback({ kind: "logout", id: Date.now(), progress: 1, complete: false });
    try {
      await api("/auth/logout/", { method: "POST" });
      await ensureCsrf();
      await waitForAnimation();
      setUser(null);
    } catch (error) {
      setFeedback(null);
      throw error;
    }
  }, [waitForAnimation]);

  return <Ctx.Provider value={{ user, setUser, loading, login, logout, acceptUser }}>{children}
    {feedback && createPortal(<div className="auth-feedback" key={feedback.id}>
      <div className={`auth-feedback-card ${feedback.kind}`} role="status" aria-live="polite">
        <svg className="auth-feedback-orbit" viewBox="0 0 300 300" aria-hidden="true">
          <circle cx="150" cy="150" r="145" fill="none" stroke="#ffa768" strokeWidth="2" />
          <g className="auth-feedback-droplet" style={{ transform: `rotate(${feedback.progress * 3.6}deg)` }}>
            <path d="M150 5 C137 5 126 7 116 12" fill="none" stroke="#bcefff" strokeWidth="3" strokeLinecap="round" opacity=".55" />
            <path d="M150 5 C157 -1 168 0 168 5 C168 10 157 11 150 5Z" fill="#e3faff" />
          </g>
          <text className="auth-feedback-orbit-percent"
            x={150 + 123 * Math.sin(feedback.progress * Math.PI / 50)}
            y={150 - 123 * Math.cos(feedback.progress * Math.PI / 50)}
            textAnchor="middle" dominantBaseline="central">{feedback.progress}%</text>
        </svg>
        {feedback.kind === "logout"
          ? <img className="auth-feedback-wave" src="/goodbye-wave.gif" alt="" width="132" height="132" />
          : <img className="auth-feedback-wave" src="/bhutanese-greeting-bow.gif" alt="" width="132" height="132" />}
        <strong>{feedback.progress < 100
          ? feedback.kind === "login" ? "Initializing…" : "See You Again"
          : feedback.kind === "login" ? "Welcome back!" : "See You Again"}</strong>
        <span>{feedback.progress < 100
          ? feedback.kind === "login" ? "Preparing your session" : "Ending your session"
          : feedback.kind === "login" ? "You’re signed in." : "You’re signed out."}</span>
        <div className="auth-feedback-progress" role="progressbar" aria-label={feedback.kind === "login" ? "Login progress" : "Logout progress"} aria-valuemin={0} aria-valuemax={100} aria-valuenow={feedback.progress}>
        </div>
      </div>
    </div>, document.body)}
  </Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
