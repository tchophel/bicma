import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import "../styles/NdiLogin.css";

// iPhone browsers other than Safari (Chrome, Firefox, Edge, Opera): the wallet reopens the return link in Safari, which did not start the sign-in.
const iosOtherBrowser = () => typeof navigator !== "undefined" && /iPhone|iPad|iPod/.test(navigator.userAgent) && /CriOS|FxiOS|EdgiOS|OPiOS|GSA\//.test(navigator.userAgent);

/** "Continue with Bhutan NDI": asks our backend for a proof request, then sends this tab to NDI's hosted verification page.
 *  The user comes back to /ndi/return. Without `rememberMe` the earlier choice is kept. */
export function NdiLogin({ onError, rememberMe }: { onError: (message: string) => void; rememberMe?: boolean }) {
  const [starting, setStarting] = useState(false);

  // Back button from the NDI page can restore this page as it was left: make the button usable again.
  useEffect(() => {
    const restored = (e: PageTransitionEvent) => { if (e.persisted) setStarting(false); };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);

  const begin = async () => {
    setStarting(true);
    try {
      const { hostedPageUrl } = await api<{ hostedPageUrl: string }>("/auth/ndi/start/", { json: { remember_me: rememberMe } });
      window.location.assign(hostedPageUrl);  // same tab, exactly as NDI returned it
    } catch (x) { setStarting(false); onError((x as ApiError).message); }
  };

  return (
    <>
      <button type="button" className="ndi-btn" onClick={begin} disabled={starting}>
        <img src="/ButtonNDILogo.svg" alt="" width={34} height={34} />
        <span>Continue with Bhutan NDI</span>
      </button>
      {iosOtherBrowser() && <p className="ndi-note">On iPhone, open this page in Safari to sign in with Bhutan NDI.</p>}
    </>
  );
}
