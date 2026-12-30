import { Suspense, lazy } from "react";

const TickHero = lazy(() => import("./TickHero.jsx"));

const SCENES = [
  {
    step: "1. You ask",
    title: "Ground every fee and date in the knowledge base.",
    body: "No guessing. Out-of-scope questions are refused with the support email, and every reply shows its token receipt.",
  },
  {
    step: "2. It checks",
    title: "Match your resume with clear reasons and gaps.",
    body: "Contact details are stripped locally before any AI call. Jobs are checked against experience and location gates.",
  },
  {
    step: "3. Things change",
    title: "A fee is edited or a deadline passes.",
    body: "Third Tick tracks which facts each person saw and drafts a correction for team approval.",
  },
  {
    step: "4. It tells you",
    title: "The third tick turns amber.",
    body: "Once approved, the update arrives right inside your chat so you never act on stale information.",
  },
];

export default function Landing({ onStart }) {
  return (
    <div className="landing-shell">
      <header className="landing-nav">
        <span className="brand">Alumnx Assistant</span>
        <button className="btn-small pine" type="button" onClick={onStart}>
          Start chatting
        </button>
      </header>

      <section className="landing-hero">
        <div className="hero-copy">
          <h1>Answers that come back to you.</h1>
          <p className="hero-sub">
            Grounded Alumnx program answers, privacy-first job matching, and Third Tick corrections when fees or dates change.
          </p>
          <button className="btn-primary" style={{ maxWidth: 220 }} type="button" onClick={onStart}>
            Start chatting
          </button>
        </div>
        <div className="hero-canvas">
          <Suspense fallback={<div className="hero-fallback" aria-hidden="true">✓ ✓ ✓</div>}>
            <TickHero />
          </Suspense>
        </div>
      </section>

      <section className="scene-grid" aria-label="How it works">
        {SCENES.map((s) => (
          <article key={s.step} className="scene-card">
            <span className="scene-step">{s.step}</span>
            <h2>{s.title}</h2>
            <p>{s.body}</p>
          </article>
        ))}
      </section>
    </div>
  );
}
