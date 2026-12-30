# Alumnx Assistant

A WhatsApp-style AI agent for Alumnx AI Labs: grounded answers, resume-based job matches, an analytics dashboard, and **Third Tick**, which goes back to users when a fee or date they were told changes or passes.

Built for the Alumnx FDE Talent Hunt.

- **Live URL:** https://alumnx-assistant-42nl.onrender.com
- **Test login (Chat `/chat`):** `judge_test` / `testpass123` (new names also register automatically)
- **Admin Dashboard (`/admin`):** passcode `alumnx-judge-2026`

## Status
| Part | State |
|---|---|
| Fact store, Third Tick ledger, cost receipts, redaction, MCP guard, chunking, retrieval, tool-calling agent loop | Written, unit-tested |
| Gemini (`gemini-3.1-flash-lite`) and embeddings (`gemini-embedding-001`) | Verified against FDE Talent Hunt gateway (`https://fde-talent-hunt-geminikeys.onrender.com`) |
| Step 1: API, auth, chat, memory, token receipts, React chat UI | Built, unit-tested, verified at 360 px locally |
| Step 2: Resume parsing, redaction, gates, job ranking, job cards | Built, unit-tested, and verified live against `ALUMNX_MCP_URL` at 360 px & desktop |
| Step 3: Feedback ratings, AI sentiment, `/admin` dashboard | Built, unit-tested, verified at 360 px locally |
| Step 4: Third Tick fact editor, KB sync, notice approval, 20 s chat polling | Built, unit-tested, verified at 360 px locally |
| Step 5: Gatecheck (`/whatif`), Demand Mirror, lazy 3D landing hero (`/`) | Built, unit-tested, verified at 360 px locally |
| Eval (`eval/questions.jsonl`) | Run against live `gemini-3.1-flash-lite` + `gemini-embedding-001`: 25/25 answerable, 5/5 out-of-scope/injection refused (total cost `$0.0189`) |
| Deployment | Deployed and verified live on Render at https://alumnx-assistant-42nl.onrender.com |

## 1. The Problem
People exploring Alumnx ask about fees, dates, programs, and jobs in chat. Three things go wrong with a typical bot:
1. **It guesses when it does not know.** A standard chatbot invents fees or dates instead of admitting a gap.
2. **It lists jobs without showing why they fit.** Job seekers get a list of links with no clear match reasons or missing skills.
3. **It never goes back to people when facts change.** If a fee changes or a deadline passes after someone asked, nobody follows up with the users who were told the old value.

## 2. The Solution
Alumnx Assistant solves all three problems with code-enforced rules around a tool-calling Gemini agent:
1. **Grounded answers with receipts:** Every Alumnx answer comes only from `backend/data/knowledge_base.md` and `backend/data/facts.yaml`. Out-of-scope questions are refused with the support email (`support@alumnx.com`). Every reply shows per-stage token counts and paid-equivalent cost estimates.
2. **Explained job matching (Step 2):** Resumes are parsed locally, contact details are stripped before any model call, and jobs from the Alumnx MCP portal are checked against experience/location gates and ranked with matched skills and gaps.
3. **Third Tick correction loop (Step 4):** Whenever an answer quotes a tracked fee or date, the system records which user and message saw it. If that fact is edited or its date passes, a draft correction is created. Once a human approves it, the correction appears in that user's chat and the original reply's tick turns amber.

## 3. How the User Must Experience It
1. **Sign in and chat:** A user (like Asha) signs in with a name and passcode, starts a chat or reopens an old one, and asks a question (or picks a starter prompt).
2. **See grounded replies and cost:** The reply arrives from the knowledge base. Clicking **details** expands the token receipt (stage, model, input tokens, output tokens, and estimated cost in USD and INR).
3. **Upload a resume (Step 2):** A job seeker (like Ravi) attaches a PDF or DOCX resume. Contact details are stripped locally, and job cards appear with portal links, matched skills, and missing skills.
4. **Rate replies and view analytics (Step 3):** Users can rate replies (Happy, Neutral, Not happy). Unrated idle conversations get an AI sentiment evaluation, kept visibly separate from human ratings on the admin dashboard.
5. **Receive a Third Tick update (Step 4):** When the Alumnx team updates a fee or a deadline passes, the team approves the drafted notice in the dashboard. Asha sees the correction inside her chat, and her original message tick turns amber with an "Updated" label.

### Screenshots and Architecture
- **Architecture diagram:**
  ![Architecture](assets/architecture.png)
- **Desktop chat with sidebar history and expanded token receipts:**
  ![Desktop Chat and Token Receipts](assets/chat-desktop.png)
- **Live Alumnx MCP resume job match cards (desktop):**
  ![Live Job Match Cards](assets/jobs-desktop.png)
- **Mobile 360 px chat view:**
  ![Mobile 360px Chat](assets/chat-360px.png)
- **Mobile 360 px Admin Corrections (Third Tick) view:**
  ![Admin Third Tick Corrections 360px](assets/admin-corrections-360px.png)

## 4. Architecture and Layers
![Architecture](assets/architecture.png)

The system is split into 8 strict layers so the language model never has unchecked power:

| Layer | Name | What it does | What it must never do |
|---|---|---|---|
| 1 | Channel (React) | Renders chat, receipts, and dashboard | Hold any API keys or secrets |
| 2 | API (FastAPI) | Auth, rate limits, routing, per-user isolation | Contain system prompts |
| 3 | Guard | Redacts contact info, validates uploads, frames untrusted text | Call AI models |
| 4 | Orchestrator & Tools | Runs the tool-calling loop, hybrid search, and MCP calls | Write to the job portal |
| 5 | Third Tick Ledger | Tracks told facts, drafts corrections on change/expiry | Send corrections without approval or call models |
| 6 | Evaluation | AI sentiment on idle chats, offline eval set | Overwrite human ratings |
| 7 | Observability | Per-stage token/cost receipts and safe logs | Log raw resume text |
| 8 | Storage | Postgres (hosted) / SQLite (local) | Store uploaded resume files |

### Non-Code Logic (How the Rules Work Together)
- **No model call for Third Tick:** Tracking what a user was told and detecting when a fee changes or a date expires is pure database logic. It costs zero tokens and cannot hallucinate.
- **Human-in-the-loop approval:** A wrong correction is worse than no correction, so `ledger.scan()` only creates drafts. An admin must click approve before any notice enters a user's inbox.
- **Prompt injection defense:** Text from users, resumes, and job posts is treated strictly as data. The model has no write tool (`post_job` is blocked in code), so injected instructions cannot modify data or post jobs.

## 5. Why This Approach (and Why It Is Better Than Alternatives)
| Decision | Why we chose it | Why it is better than the alternative |
|---|---|---|
| **Retrieve top 4 chunks (hybrid BM25 + embeddings) instead of sending the whole 31 KB KB** | Keeps input around 2,600 characters per query | Much lower token cost and faster replies than stuffing the entire knowledge base into every prompt |
| **Plain Python tool loop (`agent.py`) instead of a heavy agent framework** | Easy to read, debug, and cap at 3 rounds | Avoids framework overhead, hidden prompts, and extra dependencies; simple to change |
| **Typed facts (`facts.yaml`) alongside prose (`knowledge_base.md`)** | Exact string and timestamp checks for fees and dates | LLMs are bad at exact date math and tracking who saw old numbers; typed facts make Third Tick deterministic |
| **Local PDF/DOCX parsing + regex redaction before calling Gemini** | Strips emails, phones, and links on our server first | Sending raw files to a free-tier LLM exposes personal contact details; local parsing protects user privacy |
| **Code-level MCP allowlist (`jobs_mcp.ALLOWED`)** | Blocks `post_job` in Python before any network call | Relying on a system prompt alone can be bypassed by prompt injection; code enforcement cannot |
| **Human approval gate for Third Tick notices** | Admins review drafted updates before delivery | Auto-sending corrections risks spamming users if an edit was a typo or test |

## 6. Code Snippets at the Heart of the Problem
**1. Code-level guards around the agent (`backend/app/agent.py`)**
If the model logs a knowledge gap, returns nothing, or outputs numbers without calling a search tool, code forces the fixed refusal:
```python
if not reply or "record_unanswered" in called or (not called and any(c.isdigit() for c in reply)):
    return UNKNOWN, set(), called, receipts
```

**2. Detecting who needs a correction (`backend/app/ledger.py`)**
Third Tick checks every recorded fact against the latest `facts.yaml` and current timestamp:
```python
elif f.value != row["value_seen"]:
    kind, new = "changed", f.value
    body = f"Update: {f.label} is now {f.value}. I told you {row['value_seen']} earlier."
elif f.expired(now) and not row["expired_when_told"]:
    kind, new = "expired", f.value
    body = f"Heads-up: {f.label} ({f.value}) has now passed."
```

**3. Enforcing read-only job portal access (`backend/app/jobs_mcp.py`)**
The portal can only be searched, never written to:
```python
ALLOWED = frozenset({"search_jobs_by_keyword", "search_jobs_by_resume"})
if tool not in ALLOWED:
    raise ForbiddenTool(tool)
```

**4. Stripping contact details before any model call (`backend/app/redact.py`)**
Emails, links, and phone numbers are replaced locally while keeping years and salary figures intact:
```python
def redact(text: str) -> str:
    for pattern, token in _RULES:
        text = pattern.sub(token, text)
    return text
```

## 7. Tech Stack
| Area | Choice |
|---|---|
| Model | Gemini `gemini-3.1-flash-lite`, `gemini-embedding-001` |
| Jobs | Alumnx Jobs MCP via the `mcp` 2.x Python SDK |
| Backend | Python, FastAPI, SQLAlchemy |
| Data | Postgres (hosted), SQLite (local), YAML facts, Markdown knowledge base |
| Frontend | React, Vite (Paper and Ink design) |
| Hosting | Render free tier (`render.yaml`) |

## 8. Technical Glossary
- **BM25:** A classic keyword-scoring algorithm that ranks text chunks by how often rare query words appear in them.
- **Embeddings:** Numeric vectors (`768` numbers from `gemini-embedding-001`) that capture the meaning of text so semantically similar sections match even when exact words differ.
- **RRF (Reciprocal Rank Fusion):** A simple formula (`1 / (60 + rank)`) that merges BM25 keyword rankings and embedding similarity rankings into one combined top-4 list.
- **Typed Facts (`facts.yaml`):** Structured key-value records (with optional `expires_at` timestamps) for fees, dates, and limits that must stay exact and trigger Third Tick updates.
- **Third Tick:** The correction system that tracks which facts each user was told, drafts notices when a fact changes or expires, and delivers approved notices into their chat (turning the message tick amber).
- **MCP (Model Context Protocol):** The standard protocol used by `backend/app/jobs_mcp.py` to query the external Alumnx job portal.
- **Redaction:** Replacing emails, phone numbers, and URLs with placeholders (`[email]`, `[phone]`, `[link]`) locally before resume text is sent to Gemini.
- **Token Receipts:** Per-stage records (`embed`, `agent`) showing input tokens, output/thinking tokens, and paid-equivalent cost in USD and INR.
- **Gatecheck:** A "what if I learn X?" feature (`POST /whatif`) that re-ranks cached jobs with the new skill and names the Accelerator week that teaches it.
- **Demand Mirror:** An admin dashboard tab (`GET /admin/demand`) highlighting unanswered user questions and job-market skills missing from the curriculum.

## 9. Run Locally and Deploy
```bash
git clone <your-repo-url> && cd <repo>
cp .env.example .env            # fill in GEMINI_API_KEY and secrets; never commit it
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
To rebuild the React frontend:
```bash
cd frontend && npm install && npm run build
```
For Render deployment, use [render.yaml](render.yaml) and set `GEMINI_API_KEY`, `DATABASE_URL` (`postgresql+psycopg://...`), `ADMIN_PASSCODE`, and `ALUMNX_MCP_URL` in Render's environment settings.

## 10. Limits
- Redaction removes emails, phones, and links, not reliably names or street addresses.
- Scanned (image-only) resumes are not supported.
- Cost figures are paid-equivalent estimates.
- Third Tick corrections cover only facts listed in `backend/data/facts.yaml`.

## 11. Prior Work
Retracting outdated answers is not new; see [Recall Notice](https://github.com/aravind-dumpeti/recall-notice). This project applies the idea to typed facts, calendar expiry, and in-chat delivery.
