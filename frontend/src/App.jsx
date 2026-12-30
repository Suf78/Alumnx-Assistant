import { Suspense, lazy, useEffect, useRef, useState } from "react";
import Admin from "./Admin.jsx";

const Landing = lazy(() => import("./Landing.jsx"));

const INR_PER_USD = 92.35;
const SUGGESTIONS = [
  "What is the fee for the AI FDE Accelerator?",
  "When does the next Accelerator cohort start?",
  "Who founded Alumnx AI Labs?",
  "Tell me about Personalised AI Mentorship.",
];

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function formatUsd(usd) {
  if (!usd) return "$0.0000";
  return `$${usd.toFixed(4)} (₹${(usd * INR_PER_USD).toFixed(2)})`;
}

function renderFormattedText(text) {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={i}>{part.slice(2, -2)}</strong>
    ) : (
      part
    )
  );
}

function Ticks({ amber }) {
  const color = amber ? "var(--amber)" : "var(--pine)";
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 4, color: amber ? "var(--amber-text)" : "var(--muted)" }}>
      <svg width="18" height="12" viewBox="0 0 18 12" fill="none" aria-hidden="true">
        <path d="M1 6.5L4 9.5L9.5 2.5" stroke={color} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M5.5 6.5L8.5 9.5L14 2.5" stroke={color} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        {amber && <circle cx="15.5" cy="9" r="2" fill={color} />}
      </svg>
      {amber && <strong>Updated</strong>}
    </span>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [name, setName] = useState("");
  const [passcode, setPasscode] = useState("");
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  const [convs, setConvs] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [totals, setTotals] = useState({ input_tokens: 0, output_tokens: 0, est_usd: 0 });
  const [notices, setNotices] = useState([]);
  const [openDetails, setOpenDetails] = useState({});
  const [openEvidence, setOpenEvidence] = useState({});
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [chatError, setChatError] = useState("");
  const [mobileView, setMobileView] = useState("thread"); // "list" | "thread"
  const [route, setRoute] = useState(() => window.location.pathname);
  const [whatIfSkill, setWhatIfSkill] = useState("");
  const [whatIfResult, setWhatIfResult] = useState(null);
  const [whatIfBusy, setWhatIfBusy] = useState(false);

  const isAdmin = route === "/admin";
  const isLanding = route === "/";

  const bottomRef = useRef(null);
  const skipNextFetchRef = useRef(false);
  const fileInputRef = useRef(null);

  useEffect(() => {
    api("/auth/me")
      .then((d) => setUser(d.user))
      .catch(() => setUser(null))
      .finally(() => setCheckingAuth(false));
  }, []);

  async function refreshConvs(selectId = null) {
    const d = await api("/conversations");
    setConvs(d.conversations);
    if (selectId) {
      setActiveId(selectId);
    } else if (!activeId && d.conversations.length > 0) {
      setActiveId(d.conversations[0].id);
    }
  }

  useEffect(() => {
    if (user) {
      refreshConvs().catch(() => {});
    }
  }, [user]);

  useEffect(() => {
    if (!user || !activeId) {
      setMessages([]);
      setTotals({ input_tokens: 0, output_tokens: 0, est_usd: 0 });
      setNotices([]);
      return;
    }
    if (skipNextFetchRef.current) {
      skipNextFetchRef.current = false;
      return;
    }
    api(`/conversations/${activeId}/messages`)
      .then((d) => {
        setMessages(d.messages);
        setTotals(d.totals);
        setNotices(d.notices || []);
      })
      .catch((e) => setChatError(e.message));
  }, [user, activeId]);

  useEffect(() => {
    if (!user || !activeId || isAdmin) return;
    const id = setInterval(() => {
      api(`/conversations/${activeId}/messages`)
        .then((d) => setNotices(d.notices || []))
        .catch(() => {});
    }, 20000);
    return () => clearInterval(id);
  }, [user, activeId, isAdmin]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function handleLogin(e) {
    e.preventDefault();
    setAuthError("");
    setAuthBusy(true);
    try {
      const d = await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ name, passcode }),
      });
      setUser(d.user);
      setPasscode("");
    } catch (err) {
      setAuthError(err.message);
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleNewChat() {
    const d = await api("/conversations", { method: "POST", body: JSON.stringify({}) });
    await refreshConvs(d.conversation.id);
    setMobileView("thread");
  }

  async function handleSend(textToSend) {
    const text = (textToSend ?? draft).trim();
    if (!text || sending) return;
    setChatError("");
    setSending(true);
    if (!textToSend) setDraft("");

    let cid = activeId;
    try {
      if (!cid) {
        const created = await api("/conversations", { method: "POST", body: JSON.stringify({}) });
        cid = created.conversation.id;
        skipNextFetchRef.current = true;
        setActiveId(cid);
      }
      const tempUser = { id: `tmp_${Date.now()}`, role: "user", text, receipts: [] };
      setMessages((m) => [...m, tempUser]);

      const res = await api(`/conversations/${cid}/messages`, {
        method: "POST",
        body: JSON.stringify({ text }),
      });
      setMessages((m) => [
        ...m.filter((x) => x.id !== tempUser.id && x.id !== res.user_message.id),
        res.user_message,
        res.model_message,
      ]);
      setTotals(res.conversation_totals);
      await refreshConvs(cid);
    } catch (err) {
      setChatError(err.message);
    } finally {
      setSending(false);
    }
  }

  async function handleResumeUpload(e) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || sending) return;
    setChatError("");
    if (file.size > 2 * 1024 * 1024) {
      setChatError("Resume must be 2 MB or smaller.");
      return;
    }
    setSending(true);
    let cid = activeId;
    try {
      if (!cid) {
        const created = await api("/conversations", { method: "POST", body: JSON.stringify({}) });
        cid = created.conversation.id;
        skipNextFetchRef.current = true;
        setActiveId(cid);
      }
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`/conversations/${cid}/resume`, {
        method: "POST",
        credentials: "include",
        body: form,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Upload failed (${res.status})`);
      }
      setMessages((m) => [...m, data.user_message, data.model_message]);
      setTotals(data.conversation_totals);
      await refreshConvs(cid);
    } catch (err) {
      setChatError(err.message);
    } finally {
      setSending(false);
    }
  }

  async function handleLogout() {
    await api("/auth/logout", { method: "POST" });
    setUser(null);
    setConvs([]);
    setActiveId(null);
  }

  async function handleDeleteMe() {
    if (!window.confirm("Delete your account and all conversation history?")) return;
    await api("/me", { method: "DELETE" });
    setUser(null);
    setConvs([]);
    setActiveId(null);
  }

  async function handleRate(msgId, value) {
    try {
      const res = await api(`/messages/${msgId}/feedback`, {
        method: "POST",
        body: JSON.stringify({ value }),
      });
      setMessages((prev) =>
        prev.map((m) =>
          m.id === msgId
            ? { ...m, feedback: { ...(m.feedback || {}), human: res.feedback } }
            : m
        )
      );
    } catch (err) {
      setChatError(err.message);
    }
  }

  async function handleWhatIf(e) {
    e.preventDefault();
    const skill = whatIfSkill.trim();
    if (!skill || whatIfBusy) return;
    setChatError("");
    setWhatIfBusy(true);
    try {
      const res = await api("/whatif", {
        method: "POST",
        body: JSON.stringify({ skill }),
      });
      setWhatIfResult(res);
    } catch (err) {
      setChatError(err.message);
    } finally {
      setWhatIfBusy(false);
    }
  }

  function navigate(path) {
    window.history.pushState({}, "", path);
    setRoute(path);
  }

  if (isAdmin) {
    return <Admin onBack={() => navigate("/chat")} />;
  }

  if (isLanding) {
    return (
      <Suspense fallback={<div className="login-shell"><p>Loading…</p></div>}>
        <Landing onStart={() => navigate("/chat")} />
      </Suspense>
    );
  }

  if (checkingAuth) {
    return <div className="login-shell"><p>Loading…</p></div>;
  }

  if (!user) {
    return (
      <main className="login-shell">
        <form className="login-card" onSubmit={handleLogin}>
          <h1>Alumnx Assistant</h1>
          <p className="login-sub">Sign in with your name and a passcode. New names register automatically.</p>
          {authError && <div className="error-banner" role="alert">{authError}</div>}
          <div className="field">
            <label htmlFor="name">Name</label>
            <input id="name" value={name} onChange={(e) => setName(e.target.value)} required autoComplete="username" />
          </div>
          <div className="field">
            <label htmlFor="passcode">Passcode</label>
            <input id="passcode" type="password" value={passcode} onChange={(e) => setPasscode(e.target.value)} required autoComplete="current-password" />
          </div>
          <button className="btn-primary" type="submit" disabled={authBusy}>
            {authBusy ? "Signing in…" : "Continue to chat"}
          </button>
        </form>
      </main>
    );
  }

  const activeConv = convs.find((c) => c.id === activeId);
  const noticeMsgIds = new Set(notices.map((n) => n.message_id));

  return (
    <div className={`app-shell ${mobileView === "list" ? "show-list" : "show-thread"}`}>
      <aside className="sidebar" aria-label="Conversations">
        <div className="sidebar-head">
          <span className="brand">Alumnx</span>
          <button className="btn-small pine" type="button" onClick={handleNewChat}>+ New chat</button>
        </div>
        <div className="conv-list">
          {convs.length === 0 && (
            <p style={{ color: "var(--muted)", fontSize: "0.875rem", padding: "12px" }}>
              No conversations yet.
            </p>
          )}
          {convs.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`conv-item ${c.id === activeId ? "active" : ""}`}
              onClick={() => { setActiveId(c.id); setMobileView("thread"); }}
            >
              <span className="conv-title">{c.title}</span>
              <span className="conv-meta">
                {c.totals.input_tokens + c.totals.output_tokens} tok · {formatUsd(c.totals.est_usd)}
              </span>
            </button>
          ))}
        </div>
        <div className="sidebar-foot">
          <span>{user.name}</span>
          <div>
            <button
              className="btn-link"
              type="button"
              onClick={() => navigate("/admin")}
            >
              Admin
            </button>
            <button className="btn-link danger" type="button" onClick={handleDeleteMe}>Delete my data</button>
            <button className="btn-link" type="button" onClick={handleLogout}>Sign out</button>
          </div>
        </div>
      </aside>

      <main className="thread-pane">
        <header className="thread-head">
          <div className="thread-head-left">
            <button className="btn-small mobile-only" type="button" onClick={() => setMobileView("list")}>
              Chats
            </button>
            <span className="thread-title">{activeConv ? activeConv.title : "New chat"}</span>
          </div>
          <span className="thread-totals" title="Conversation token totals">
            {totals.input_tokens} in · {totals.output_tokens} out · {formatUsd(totals.est_usd)}
          </span>
        </header>

        <section className="messages" aria-live="polite">
          {messages.length === 0 && !sending && (
            <div className="empty-state">
              <h2>Ask about Alumnx</h2>
              <p>Answers come only from the Alumnx knowledge base, with token receipts on every reply.</p>
              <div className="suggestions">
                {SUGGESTIONS.map((q) => (
                  <button key={q} type="button" className="suggestion-btn" onClick={() => handleSend(q)}>
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => {
            const isModel = m.role === "model";
            const msgTotal = (m.receipts || []).reduce(
              (acc, r) => ({
                in: acc.in + r.input_tokens,
                out: acc.out + r.output_tokens,
                usd: acc.usd + r.est_usd,
              }),
              { in: 0, out: 0, usd: 0 }
            );
            const showDetails = !!openDetails[m.id];
            return (
              <div key={m.id} className={`msg-row ${m.role}`}>
                <div className="bubble">{renderFormattedText(m.text)}</div>
                {isModel && m.meta?.jobs?.length > 0 && (
                  <div className="job-list">
                    {m.meta.jobs.map((job, jIdx) => {
                      const pct = Math.round((job.score || 0) * 100);
                      const evKey = `${m.id}_${jIdx}`;
                      const showEv = !!openEvidence[evKey];
                      return (
                        <article key={job.link || jIdx} className="job-card">
                          <div className="job-head">
                            <span className="job-title">{job.title}</span>
                            <span className="job-score">{pct}% match</span>
                          </div>
                          <div className="score-bar"><div className="score-fill" style={{ width: `${pct}%` }} /></div>
                          <div className="chip-row">
                            <span className={`chip ${job.gates?.experience || ""}`}>
                              Exp: {job.gates?.experience || "unknown"}
                            </span>
                            <span className={`chip ${job.gates?.location || ""}`}>
                              Loc: {job.gates?.location || "unknown"}
                            </span>
                            {(job.matched_skills || []).map((s) => (
                              <span key={s} className="chip pass">{s}</span>
                            ))}
                            {(job.missing_skills || []).map((s) => (
                              <span key={s} className="chip fail">Missing: {s}</span>
                            ))}
                          </div>
                          {job.reason && <p className="job-reason">{job.reason}</p>}
                          {showEv && (job.resume_quote || job.job_quote) && (
                            <div className="job-quotes">
                              {job.resume_quote && <div><strong>Resume:</strong> “{job.resume_quote}”</div>}
                              {job.job_quote && <div><strong>Job:</strong> “{job.job_quote}”</div>}
                            </div>
                          )}
                          <div className="job-actions">
                            {(job.resume_quote || job.job_quote) ? (
                              <button
                                type="button"
                                className="btn-link"
                                onClick={() => setOpenEvidence((o) => ({ ...o, [evKey]: !o[evKey] }))}
                              >
                                {showEv ? "Hide evidence" : "Evidence"}
                              </button>
                            ) : <span />}
                            {job.link && job.link.startsWith("https://") && (
                              <a className="btn-open-job" href={job.link} target="_blank" rel="noopener noreferrer">
                                Open job
                              </a>
                            )}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                )}
                {isModel && (
                  <>
                    <div className="msg-meta">
                      <Ticks amber={noticeMsgIds.has(m.id)} />
                      <span>{msgTotal.in} in / {msgTotal.out} out · {formatUsd(msgTotal.usd)}</span>
                      <button
                        type="button"
                        className="btn-link"
                        onClick={() => setOpenDetails((d) => ({ ...d, [m.id]: !d[m.id] }))}
                      >
                        {showDetails ? "hide details" : "details"}
                      </button>
                    </div>
                    <div className="rate-row" role="group" aria-label="Rate reply">
                      {[
                        ["happy", "Happy"],
                        ["neutral", "Neutral"],
                        ["not_happy", "Not happy"],
                      ].map(([val, label]) => (
                        <button
                          key={val}
                          type="button"
                          className={`rate-btn ${m.feedback?.human?.value === val ? "active" : ""}`}
                          onClick={() => handleRate(m.id, val)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    {showDetails && (
                      <div className="receipt-box">
                        {(m.receipts || []).map((r, idx) => (
                          <div key={idx} className="receipt-row">
                            <span>{r.stage} ({r.model})</span>
                            <span>{r.input_tokens} in / {r.output_tokens} out · ${r.est_usd.toFixed(6)}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            );
          })}

          {notices.map((n, i) => (
            <div key={`notice_${i}`} className="msg-row model">
              <div className="bubble" style={{ borderColor: "var(--amber)" }}>
                <strong>Correction:</strong> {n.body}
              </div>
            </div>
          ))}

          {sending && (
            <div className="msg-row model">
              <div className="bubble">
                <span className="typing">
                  <span className="dots"><span /><span /><span /></span>
                  Checking the knowledge base…
                </span>
              </div>
            </div>
          )}

          {chatError && <div className="error-banner" role="alert">{chatError}</div>}

          {whatIfResult && (
            <div className="job-card" style={{ borderColor: "var(--pine)" }}>
              <div className="job-head">
                <span className="job-title">Gatecheck: What if I learn {whatIfResult.skill}?</span>
                <button className="btn-link" type="button" onClick={() => setWhatIfResult(null)}>Dismiss</button>
              </div>
              <p className="job-reason">{whatIfResult.curriculum}</p>
              {whatIfResult.jobs?.length > 0 && (
                <div className="chip-row">
                  {whatIfResult.jobs.map((j) => (
                    <span key={j.link} className="chip pass">
                      {j.title}: {Math.round(j.score * 100)}%
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          <div ref={bottomRef} />
        </section>

        <form className="whatif-bar" onSubmit={handleWhatIf}>
          <input
            aria-label="What if I learn a skill"
            placeholder="Gatecheck: What if I learn…"
            value={whatIfSkill}
            onChange={(e) => setWhatIfSkill(e.target.value)}
          />
          <button className="btn-small" type="submit" disabled={whatIfBusy || !whatIfSkill.trim()}>
            {whatIfBusy ? "Checking…" : "What if?"}
          </button>
        </form>

        <div className="privacy-note">
          PDF or DOCX (max 2 MB). Contact details are stripped before any AI call; names may remain. File is not stored.
        </div>
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            handleSend();
          }}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx"
            hidden
            onChange={handleResumeUpload}
          />
          <button
            type="button"
            className="btn-attach"
            disabled={sending}
            onClick={() => fileInputRef.current?.click()}
            title="Upload PDF or DOCX resume"
          >
            Resume
          </button>
          <textarea
            rows={1}
            aria-label="Ask a question"
            placeholder="Ask about Alumnx…"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
          />
          <button className="btn-send" type="submit" disabled={sending || !draft.trim()}>
            Send
          </button>
        </form>
      </main>
    </div>
  );
}
