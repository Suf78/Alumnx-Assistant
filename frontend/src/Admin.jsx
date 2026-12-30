import { useEffect, useState } from "react";

const INR_PER_USD = 92.35;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function SentimentCard({ title, subtitle, counts }) {
  const total = (counts?.happy || 0) + (counts?.neutral || 0) + (counts?.not_happy || 0);
  const rows = [
    { key: "happy", label: "Happy", cls: "pine" },
    { key: "neutral", label: "Neutral", cls: "muted" },
    { key: "not_happy", label: "Not happy", cls: "clay" },
  ];
  return (
    <section className="dash-card">
      <h3>{title}</h3>
      <p className="dash-sub">{subtitle} ({total} total)</p>
      <div className="bar-list">
        {rows.map((r) => {
          const val = counts?.[r.key] || 0;
          const pct = total ? Math.round((val / total) * 100) : 0;
          return (
            <div key={r.key} className="bar-row">
              <div className="bar-label">
                <span>{r.label}</span>
                <span>{val} ({pct}%)</span>
              </div>
              <div className="bar-track">
                <div className={`bar-fill ${r.cls}`} style={{ width: `${pct}%` }} />
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

export default function Admin({ onBack }) {
  const [authed, setAuthed] = useState(false);
  const [checking, setChecking] = useState(true);
  const [passcode, setPasscode] = useState("");
  const [err, setErr] = useState("");
  const [stats, setStats] = useState(null);
  const [selectedConv, setSelectedConv] = useState(null);
  const [tab, setTab] = useState("overview"); // "overview" | "corrections" | "demand"
  const [factsList, setFactsList] = useState([]);
  const [factEdits, setFactEdits] = useState({});
  const [noticesList, setNoticesList] = useState([]);
  const [noticeMsg, setNoticeMsg] = useState("");
  const [demand, setDemand] = useState({ unanswered: [], missing_skills: [] });

  async function loadStats() {
    const [d, f, n, dem] = await Promise.all([
      api("/admin/stats"),
      api("/admin/facts"),
      api("/admin/notices"),
      api("/admin/demand"),
    ]);
    setStats(d);
    setFactsList(f.facts || []);
    setNoticesList(n.notices || []);
    setDemand(dem || { unanswered: [], missing_skills: [] });
  }

  useEffect(() => {
    api("/admin/me")
      .then(() => {
        setAuthed(true);
        return loadStats();
      })
      .catch(() => setAuthed(false))
      .finally(() => setChecking(false));
  }, []);

  async function handleLogin(e) {
    e.preventDefault();
    setErr("");
    try {
      await api("/admin/login", { method: "POST", body: JSON.stringify({ passcode }) });
      setAuthed(true);
      setPasscode("");
      await loadStats();
    } catch (e2) {
      setErr(e2.message);
    }
  }

  async function openConv(convId) {
    const d = await api(`/admin/conversations/${convId}`);
    setSelectedConv(d);
  }

  async function handleRunSentiment() {
    setErr("");
    try {
      await api("/admin/sentiment/run?idle_minutes=0", { method: "POST" });
      await loadStats();
    } catch (e2) {
      setErr(e2.message);
    }
  }

  async function handleSaveFact(factId) {
    const val = (factEdits[factId] || "").trim();
    if (!val) return;
    setErr("");
    setNoticeMsg("");
    try {
      const res = await api(`/admin/facts/${encodeURIComponent(factId)}`, {
        method: "PUT",
        body: JSON.stringify({ value: val }),
      });
      setFactEdits((prev) => ({ ...prev, [factId]: "" }));
      setNoticeMsg(`Updated ${factId} (${res.drafted} draft notice${res.drafted === 1 ? "" : "s"} created).`);
      await loadStats();
    } catch (e2) {
      setErr(e2.message);
    }
  }

  async function handleScanExpired() {
    setErr("");
    setNoticeMsg("");
    try {
      const res = await api("/admin/notices/scan", { method: "POST" });
      setNoticeMsg(`Scanned for expired dates (${res.drafted} new draft${res.drafted === 1 ? "" : "s"}).`);
      await loadStats();
    } catch (e2) {
      setErr(e2.message);
    }
  }

  async function handleApproveNotice(noticeId) {
    setErr("");
    try {
      await api(`/admin/notices/${noticeId}/approve`, { method: "POST" });
      await loadStats();
    } catch (e2) {
      setErr(e2.message);
    }
  }

  if (checking) return <div className="login-shell"><p>Loading dashboard…</p></div>;

  if (!authed) {
    return (
      <main className="login-shell">
        <form className="login-card" onSubmit={handleLogin}>
          <h1>Admin Dashboard</h1>
          <p className="login-sub">Enter the team passcode to view analytics and sentiment.</p>
          {err && <div className="error-banner" role="alert">{err}</div>}
          <div className="field">
            <label htmlFor="admin-pass">Admin Passcode</label>
            <input id="admin-pass" type="password" value={passcode} onChange={(e) => setPasscode(e.target.value)} required />
          </div>
          <button className="btn-primary" type="submit">Sign in to dashboard</button>
          <button className="btn-link" type="button" onClick={onBack} style={{ marginTop: 12 }}>Back to chat</button>
        </form>
      </main>
    );
  }

  const usd = stats?.tokens?.est_usd || 0;
  const humanTotal = (stats?.human_sentiment?.happy || 0) + (stats?.human_sentiment?.neutral || 0) + (stats?.human_sentiment?.not_happy || 0);
  const aiTotal = (stats?.ai_sentiment?.happy || 0) + (stats?.ai_sentiment?.neutral || 0) + (stats?.ai_sentiment?.not_happy || 0);

  return (
    <div className="dash-shell">
      <header className="dash-head">
        <div>
          <h1>Alumnx Analytics</h1>
          <p className="dash-sub">Human ratings and AI-evaluated sentiment are kept strictly separate.</p>
        </div>
        <div className="dash-actions">
          <button
            className={`btn-small ${tab === "overview" ? "pine" : ""}`}
            type="button"
            onClick={() => setTab("overview")}
          >
            Overview
          </button>
          <button
            className={`btn-small ${tab === "corrections" ? "pine" : ""}`}
            type="button"
            onClick={() => setTab("corrections")}
          >
            Corrections ({noticesList.filter((n) => n.status === "draft").length})
          </button>
          <button
            className={`btn-small ${tab === "demand" ? "pine" : ""}`}
            type="button"
            onClick={() => setTab("demand")}
          >
            Demand Mirror
          </button>
          <button className="btn-small" type="button" onClick={handleRunSentiment}>Evaluate idle chats</button>
          <button className="btn-small" type="button" onClick={onBack}>Back to chat</button>
        </div>
      </header>

      {err && <div className="error-banner" role="alert">{err}</div>}
      {noticeMsg && <div className="chip pass" style={{ padding: "8px 12px", borderRadius: 10 }}>{noticeMsg}</div>}

      {tab === "demand" ? (
        <div className="dash-two-col">
          <section className="dash-card">
            <h3>Unanswered Questions</h3>
            <p className="dash-sub">Questions where the knowledge base lacked an answer.</p>
            <div className="fact-list">
              {(demand.unanswered || []).length === 0 && <p className="dash-sub">No unanswered questions logged yet.</p>}
              {(demand.unanswered || []).map((u) => (
                <div key={u.id} className="fact-row">
                  <span>{u.question}</span>
                </div>
              ))}
            </div>
          </section>
          <section className="dash-card">
            <h3>Curriculum Gaps (Demand Mirror)</h3>
            <p className="dash-sub">Skills requested by cached jobs that are missing from the knowledge base.</p>
            <div className="fact-list">
              {(demand.missing_skills || []).length === 0 && <p className="dash-sub">No missing skills detected yet.</p>}
              {(demand.missing_skills || []).map((s) => (
                <div key={s.skill} className="fact-row">
                  <strong>{s.skill}</strong>
                  <span className="chip">{s.job_count} job{s.job_count === 1 ? "" : "s"}</span>
                </div>
              ))}
            </div>
          </section>
        </div>
      ) : tab === "corrections" ? (
        <>
          <section className="dash-card">
            <div className="dash-head" style={{ marginBottom: 8 }}>
              <div>
                <h3>Fact Editor (Third Tick)</h3>
                <p className="dash-sub">Editing a value updates the knowledge base and drafts notices for users told the old value.</p>
              </div>
              <button className="btn-small" type="button" onClick={handleScanExpired}>Scan expired dates</button>
            </div>
            <div className="fact-list">
              {factsList.map((f) => (
                <div key={f.id} className="fact-row">
                  <div className="fact-info">
                    <strong>{f.label}</strong>
                    <span className="dash-sub">
                      Current: <code>{f.value}</code> · {f.told_users} {f.told_users === 1 ? "person" : "people"} told this
                    </span>
                  </div>
                  <div className="fact-edit">
                    <input
                      aria-label={`New value for ${f.label}`}
                      placeholder={f.value}
                      value={factEdits[f.id] ?? ""}
                      onChange={(e) => setFactEdits((prev) => ({ ...prev, [f.id]: e.target.value }))}
                    />
                    <button className="btn-small pine" type="button" onClick={() => handleSaveFact(f.id)}>
                      Save
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className="dash-card">
            <h3>Correction Notices Queue</h3>
            {noticesList.length === 0 && <p className="dash-sub">No correction notices yet.</p>}
            <div className="fact-list">
              {noticesList.map((n) => (
                <div key={n.id} className="fact-row">
                  <div className="fact-info">
                    <span>
                      <strong>{n.user_name}</strong> · <span className={`chip ${n.status === "sent" ? "pass" : ""}`}>{n.status}</span> · {n.kind}
                    </span>
                    <span>{n.body}</span>
                  </div>
                  {n.status === "draft" && (
                    <button className="btn-small pine" type="button" onClick={() => handleApproveNotice(n.id)}>
                      Approve &amp; send
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>
        </>
      ) : (
        <>

      <div className="bento-grid">
        <div className="bento-tile">
          <span className="tile-label">Conversations</span>
          <strong className="tile-val">{stats?.counts?.conversations || 0}</strong>
          <span className="tile-meta">{stats?.counts?.users || 0} users · {stats?.counts?.messages || 0} msgs</span>
        </div>
        <div className="bento-tile">
          <span className="tile-label">Estimated Cost</span>
          <strong className="tile-val">${usd.toFixed(4)}</strong>
          <span className="tile-meta">₹{(usd * INR_PER_USD).toFixed(2)} · {(stats?.tokens?.input_tokens || 0) + (stats?.tokens?.output_tokens || 0)} tok</span>
        </div>
        <div className="bento-tile">
          <span className="tile-label">Human Ratings</span>
          <strong className="tile-val">{humanTotal}</strong>
          <span className="tile-meta">{stats?.human_sentiment?.happy || 0} happy</span>
        </div>
        <div className="bento-tile">
          <span className="tile-label">AI Sentiment</span>
          <strong className="tile-val">{aiTotal}</strong>
          <span className="tile-meta">{stats?.ai_sentiment?.happy || 0} happy (idle chats)</span>
        </div>
      </div>

      <div className="dash-two-col">
        <SentimentCard
          title="Human Ratings"
          subtitle="Direct user clicks on replies"
          counts={stats?.human_sentiment}
        />
        <SentimentCard
          title="AI-Evaluated Sentiment"
          subtitle="Automatic evaluation on unrated idle chats"
          counts={stats?.ai_sentiment}
        />
      </div>

      <div className="dash-two-col">
        <section className="dash-card">
          <h3>Question Categories</h3>
          <div className="bar-list">
            {(stats?.categories || []).length === 0 && <p className="dash-sub">No categorized questions yet.</p>}
            {(stats?.categories || []).map((c) => {
              const max = Math.max(1, ...(stats?.categories || []).map((x) => x.count));
              const pct = Math.round((c.count / max) * 100);
              return (
                <div key={c.category} className="bar-row">
                  <div className="bar-label"><span>{c.category}</span><span>{c.count}</span></div>
                  <div className="bar-track"><div className="bar-fill pine" style={{ width: `${pct}%` }} /></div>
                </div>
              );
            })}
          </div>
        </section>

        <section className="dash-card">
          <h3>Tokens by Stage</h3>
          <div className="table-wrap">
            <table className="dash-table">
              <thead>
                <tr><th>Stage</th><th>Input</th><th>Output</th><th>Est. USD</th></tr>
              </thead>
              <tbody>
                {(stats?.by_stage || []).map((s) => (
                  <tr key={s.stage}>
                    <td>{s.stage}</td>
                    <td>{s.input_tokens}</td>
                    <td>{s.output_tokens}</td>
                    <td>${s.est_usd.toFixed(5)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="dash-card">
        <h3>Conversations</h3>
        <div className="table-wrap">
          <table className="dash-table">
            <thead>
              <tr><th>User</th><th>Title</th><th>Human</th><th>AI</th><th>Cost</th></tr>
            </thead>
            <tbody>
              {(stats?.conversations || []).map((c) => (
                <tr key={c.id} onClick={() => openConv(c.id)} style={{ cursor: "pointer" }}>
                  <td>{c.user_name}</td>
                  <td>{c.title}</td>
                  <td>{c.human_sentiments.join(", ") || "—"}</td>
                  <td>{c.ai_sentiments.join(", ") || "—"}</td>
                  <td>${c.est_usd.toFixed(4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {selectedConv && (
        <section className="dash-card">
          <div className="dash-head" style={{ marginBottom: 8 }}>
            <h3>{selectedConv.user.name}: {selectedConv.conversation.title}</h3>
            <button className="btn-small" type="button" onClick={() => setSelectedConv(null)}>Close</button>
          </div>
          {selectedConv.messages.map((m) => (
            <div key={m.id} className="conv-detail-msg">
              <strong>{m.role}:</strong> {m.text}
              {m.feedback?.human && <span className="chip pass" style={{ marginLeft: 8 }}>Human: {m.feedback.human.value}</span>}
              {m.feedback?.ai && <span className="chip" style={{ marginLeft: 8 }}>AI: {m.feedback.ai.value}</span>}
            </div>
          ))}
        </section>
      )}
        </>
      )}
    </div>
  );
}
