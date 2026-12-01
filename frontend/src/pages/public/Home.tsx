import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Icon, type IconName } from "../../components/Icon";
import css from "../../styles/Home.module.css";

const STEPS: { icon: IconName; title: string; text: string; ok?: boolean }[] = [
  { icon: "edit", title: "Submit", text: "Lodge your complaint online or through BICMA officials." },
  { icon: "search", title: "Track", text: "Use your reference number to check the status." },
  { icon: "gear", title: "Process", text: "BICMA reviews, investigates and takes necessary action." },
  { icon: "check", title: "Resolution", text: "Receive the final decision and communication.", ok: true },
];
const READY: { icon: IconName; title: string; text: string }[] = [
  { icon: "user", title: "Your contact details", text: "Have your CID, phone number and email ready." },
  { icon: "category", title: "The right category", text: "Choose the closest match so your complaint reaches the right team." },
  { icon: "complaint", title: "What happened", text: "Include the place, key details and the outcome you’re looking for." },
  { icon: "plus", title: "Supporting documents", text: "Have bills, screenshots or letters ready, if available." },
];
const SERVICES = ["Telecommunications", "Internet", "Cable television", "Broadcasting", "Online media"];

const FILE_STEPS = [
  { label: "Choose your file", tone: "tTotal" },
  { label: "Virus scan", tone: "tWait" },
  { label: "Safe, ready to submit", tone: "tDone" },
];

export function Home() {
  const nav = useNavigate();
  const [ref, setRef] = useState("");
  function quickTrack(e: FormEvent) {
    e.preventDefault();
    nav(ref.trim() ? `/track?ref=${encodeURIComponent(ref.trim())}&send=1` : "/track");  // send=1: the Track page emails the code at once
  }
  return (
    <>
      <section className={css.hero}>
        <div className={css.art} aria-hidden="true" />
        <div className={css.inner}>
          <div className={css.copy}>
            <span className={css.eyebrow}><i />Bhutan InfoComm and Media Authority</span>
            <h1 className={css.title}>BICMA <span>Complaint Portal</span></h1>
            <p className={css.lead}>Register and track complaints on telecommunications, internet, cable television, broadcasting and online media services in Bhutan.</p>
            <div className={css.actions}>
              <Link to="/submit" className={css.btnYellow}><Icon name="plus" size={20} />Submit a Complaint</Link>
              <Link to="/track" className={css.btnGlass}><Icon name="search" size={20} />Track a Complaint</Link>
            </div>
          </div>
          <form className={css.quick} onSubmit={quickTrack} aria-labelledby="quick-title">
            <span className={css.quickIcon}><Icon name="search" size={22} /></span>
            <h2 id="quick-title">Track your complaint</h2>
            <p>Use your reference number or CID to check the status. We will email you a code.</p>
            <label className="sr-only" htmlFor="quick-ref">Reference number or CID</label>
            <div className={css.quickRow}>
              <input id="quick-ref" value={ref} onChange={(e) => setRef(e.target.value)} placeholder="Reference number or CID" autoComplete="off" />
              <button type="submit" aria-label="Track and send me a code"><Icon name="right" size={20} /></button>
            </div>
            <div className={css.glance} aria-labelledby="glance">
              <div className={css.glanceHead}>
                <div><span className={css.kicker}>Safe uploads</span><h3 id="glance">How your files are checked</h3></div>
              </div>
              <ol className={css.stats}>
                {FILE_STEPS.map((st, i) => (
                  <li key={st.label} className={`${css.stat} ${css[st.tone]}`}>
                    <strong aria-hidden="true">{i + 1}</strong><span>{st.label}</span>
                  </li>
                ))}
              </ol>
              <p className={css.note}>Every file is scanned for viruses and harmful content before it is attached.</p>
            </div>
          </form>
        </div>
        <svg className={css.wave} viewBox="0 0 1440 90" preserveAspectRatio="none" aria-hidden="true"><path d="M0 90V48C180 8 360 8 540 40s360 40 540 12 260-34 360-14V90Z" fill="#fcf6f1" /></svg>
      </section>

      <div className={css.wrap}>
        <section className={css.steps4} aria-label="Process overview">
          {STEPS.map((f, i) => (
            <div className={css.step} key={f.title} style={{ animationDelay: `${i * 90}ms` }}>
              <span className={`${css.stepIcon} ${f.ok ? css.ok : ""}`}><Icon name={f.icon} size={30} /></span>
              <span className={css.stepNo}>0{i + 1}</span>
              <h3>{f.title}</h3>
              <p>{f.text}</p>
            </div>
          ))}
        </section>

        <section className={css.services} aria-label="Services covered">
          <span>We handle complaints about</span>
          <ul>{SERVICES.map((s) => <li key={s}>{s}</li>)}</ul>
        </section>

        <section className={css.ready} aria-labelledby="ready">
          <div className={css.readyHead}>
            <div><span className={css.kicker}>Get ready</span><h2 id="ready">Before you start</h2></div>
          </div>
          <ul className={css.readyGrid}>
            {READY.map((r, i) => (
              <li key={r.title} className={css[`r${i}`]}>
                <span><Icon name={r.icon} size={22} /></span>
                <div><strong>{r.title}</strong><p>{r.text}</p></div>
              </li>
            ))}
          </ul>
        </section>

        <div className={css.lower}>
          <section className={css.panel} aria-labelledby="how">
            <span className={css.kicker}>Simple and transparent</span>
            <h2 id="how">How It Works</h2>
            <ol className={css.timeline}>
              <li><span className={css.num}>1</span><p>Submit your complaint and receive a reference number.</p></li>
              <li><span className={css.num}>2</span><p>BICMA screens it and assigns it to the responsible team.</p></li>
              <li><span className={css.num}>3</span><p>Use your reference number to check its status at any time.</p></li>
            </ol>
          </section>
          <aside className={`${css.panel} ${css.help}`} aria-labelledby="help">
            <span className={css.helpIcon}><Icon name="help" size={28} /></span>
            <h2 id="help">Need Help?</h2>
            <Link to="/track" className={css.link}><Icon name="search" /><span>Track your complaint</span><Icon name="chev" /></Link>
            <Link to="/submit" className={css.link}><Icon name="edit" /><span>Submit a complaint</span><Icon name="chev" /></Link>
          </aside>
        </div>
      </div>
    </>
  );
}
