"""Layer 2: FastAPI application for Alumnx Assistant (Step 1: API, auth, chat, memory, receipts)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import yaml
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import errors as genai_errors
from pydantic import BaseModel, Field

from . import agent, auth, cost, eval_sentiment, facts, jobs, jobs_mcp, ledger, retrieval
from .db import Store
from .redact import redact

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def _make_gemini_client():
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_FDE_TALENT_HUNT_KEY")
    if not key:
        return None
    base_url = os.getenv("GEMINI_BASE_URL", "https://fde-talent-hunt-geminikeys.onrender.com")
    opts = {"base_url": base_url} if base_url else None
    return genai.Client(api_key=key, http_options=opts)


class LoginReq(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    passcode: str = Field(min_length=1, max_length=128)


class MessageReq(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ConvReq(BaseModel):
    title: str = Field(default="New chat", min_length=1, max_length=200)


class FeedbackReq(BaseModel):
    value: Literal["happy", "neutral", "not_happy"]


class AdminLoginReq(BaseModel):
    passcode: str = Field(min_length=1, max_length=128)


class FactUpdateReq(BaseModel):
    value: str = Field(min_length=1, max_length=200)


class WhatIfReq(BaseModel):
    skill: str = Field(min_length=1, max_length=80)


def create_app(
    db_url: str | None = None,
    gemini_client=None,
    static_dir: Path | None = None,
    mcp_search_fn=None,
    data_dir: Path | None = None,
) -> FastAPI:
    _load_dotenv()
    url = db_url or os.getenv("DATABASE_URL") or "sqlite:///local.db"
    store = Store(url)
    led = ledger.Ledger.__new__(ledger.Ledger)
    led.engine = store.engine

    d_dir = data_dir or DATA_DIR
    client = gemini_client if gemini_client is not None else _make_gemini_client()
    kb_path = d_dir / "knowledge_base.md"
    facts_path = d_dir / "facts.yaml"
    kb_text = kb_path.read_text(encoding="utf-8")
    fact_map = facts.load_facts(facts_path)
    chunks = retrieval.chunk(kb_text)
    hashes = [hashlib.sha256(c.full.encode("utf-8")).hexdigest() for c in chunks]

    vectors = store.load_kb_vectors(hashes)
    if vectors is None and client is not None and hasattr(getattr(client, "models", None), "embed_content"):
        try:
            vectors, _ = retrieval.embed_with_usage(client, [c.full for c in chunks], is_query=False)
            store.save_kb_vectors(hashes, vectors)
        except Exception:
            vectors = None

    index = retrieval.Index(chunks, vectors)
    secret = auth.get_session_secret()

    async def _run_mcp_match(profile: dict, clean_text: str, extra_receipts: list[cost.Receipt]) -> tuple[list[dict], str | None]:
        fn = mcp_search_fn
        if fn is None:
            if not os.getenv("ALUMNX_MCP_URL"):
                return [], "Jobs portal (ALUMNX_MCP_URL) is not configured yet."
            fn = jobs_mcp.search_jobs

        raw_jobs: list[dict] = []
        try:
            res = await fn("search_jobs_by_resume", clean_text)
            raw_jobs.extend(jobs.parse_mcp_jobs(res))
            keywords = (profile.get("target_roles") or [])[:2] + (profile.get("skills") or [])[:1]
            for kw in keywords[:3]:
                kw_res = await fn("search_jobs_by_keyword", kw)
                raw_jobs.extend(jobs.parse_mcp_jobs(kw_res))
        except Exception:
            return [], "The jobs portal could not be reached right now. Please try again shortly."

        dedup: dict[str, dict] = {}
        for j in raw_jobs:
            dedup.setdefault(j["link"], j)
        all_jobs = list(dedup.values())
        if not all_jobs:
            return [], None

        can_embed = hasattr(getattr(client, "models", None), "embed_content")
        job_vectors: dict[str, list[float]] = {}
        resume_vec = None
        if can_embed:
            cached = store.get_cached_jobs([j["link"] for j in all_jobs])
            to_embed_jobs = []
            for j in all_jobs:
                c = cached.get(j["link"])
                if c and c.get("embedding") is not None and c.get("text") == j["text"]:
                    job_vectors[j["link"]] = c["embedding"]
                else:
                    to_embed_jobs.append(j)
            texts = [clean_text[:6000]] + [f"{j['title']}\n{j['text']}"[:6000] for j in to_embed_jobs]
            vecs, usages = retrieval.embed_with_usage(client, texts, is_query=False)
            for t, u in zip(texts, usages):
                if u is None or not getattr(u, "prompt_token_count", 0):
                    u = SimpleNamespace(prompt_token_count=max(1, len(t) // 4), candidates_token_count=0, thoughts_token_count=0)
                extra_receipts.append(cost.receipt("embed", retrieval.EMBED_MODEL, u))
            resume_vec = vecs[0]
            for j, v in zip(to_embed_jobs, vecs[1:]):
                job_vectors[j["link"]] = v
            store.upsert_job_cache([
                {"link": j["link"], "title": j["title"], "text": j["text"], "embedding": job_vectors.get(j["link"])}
                for j in all_jobs
            ])

        ranked = jobs.rank_jobs(profile, clean_text, all_jobs, job_vectors=job_vectors, resume_vector=resume_vec)
        if not ranked:
            return [], None
        explained, exp_rec = jobs.explain_matches(client, clean_text, profile, ranked)
        if exp_rec:
            extra_receipts.append(exp_rec)
        return explained, None

    app = FastAPI(title="Alumnx Assistant")

    def current_user(request: Request) -> dict:
        token = request.cookies.get(auth.COOKIE_NAME)
        uid = auth.verify_session(token, secret)
        if not uid:
            raise HTTPException(status_code=401, detail="Not signed in")
        user = store.get_user_by_id(uid)
        if not user:
            raise HTTPException(status_code=401, detail="Session expired")
        return user

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/auth/login")
    def login(body: LoginReq, response: Response):
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Name is required")
        existing = store.get_user_by_name(name)
        if existing:
            if not auth.verify_passcode(body.passcode, existing["passcode_hash"]):
                raise HTTPException(status_code=401, detail="Invalid name or passcode")
            user = {"id": existing["id"], "name": existing["name"]}
        else:
            user = store.create_user(name, auth.hash_passcode(body.passcode))
        token = auth.sign_session(user["id"], secret)
        response.set_cookie(
            key=auth.COOKIE_NAME, value=token, httponly=True,
            samesite="lax", max_age=auth.SESSION_TTL, path="/",
        )
        return {"user": user}

    @app.post("/auth/logout")
    def logout(response: Response):
        response.delete_cookie(auth.COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/auth/me")
    def me(user: dict = Depends(current_user)):
        return {"user": {"id": user["id"], "name": user["name"]}}

    @app.delete("/me")
    def delete_me(response: Response, user: dict = Depends(current_user)):
        store.delete_user_data(user["id"])
        response.delete_cookie(auth.COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/conversations")
    def list_conversations(user: dict = Depends(current_user)):
        return {"conversations": store.list_conversations(user["id"])}

    @app.post("/conversations")
    def create_conversation(body: ConvReq | None = None, user: dict = Depends(current_user)):
        title = body.title.strip() if body else "New chat"
        return {"conversation": store.create_conversation(user["id"], title or "New chat")}

    @app.get("/conversations/{conv_id}/messages")
    def get_messages(conv_id: str, user: dict = Depends(current_user)):
        conv = store.get_conversation(conv_id, user["id"])
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        msgs, totals = store.get_messages(conv_id)
        notices = [n for n in led.inbox(user["id"]) if n["conversation_id"] == conv_id]
        return {"conversation": conv, "messages": msgs, "totals": totals, "notices": notices}

    @app.post("/conversations/{conv_id}/messages")
    def post_message(conv_id: str, body: MessageReq, user: dict = Depends(current_user)):
        conv = store.get_conversation(conv_id, user["id"])
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if client is None:
            raise HTTPException(status_code=503, detail="Gemini client is not configured")

        text = body.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Message cannot be empty")

        prev_msgs, _ = store.get_messages(conv_id)
        history = [{"role": m["role"], "text": m["text"]} for m in prev_msgs if m["role"] in ("user", "model")]
        user_msg = store.add_message(
            conv_id, "user", text, category=eval_sentiment.categorize_question(text)
        )

        extra_receipts: list[cost.Receipt] = []
        can_embed = hasattr(getattr(client, "models", None), "embed_content") and index.vectors is not None

        def embed_query(q: str):
            vecs, usages = retrieval.embed_with_usage(client, [q], is_query=True)
            for u in usages:
                if u is None or not getattr(u, "prompt_token_count", 0):
                    u = SimpleNamespace(prompt_token_count=max(1, len(q) // 4), candidates_token_count=0, thoughts_token_count=0)
                extra_receipts.append(cost.receipt("embed", retrieval.EMBED_MODEL, u))
            return vecs[0]

        def tool_search_jobs(keyword: str) -> dict:
            fn = mcp_search_fn or (jobs_mcp.search_jobs if os.getenv("ALUMNX_MCP_URL") else None)
            if fn is None:
                return {"error": "Jobs portal is not configured."}
            try:
                res = asyncio.run(fn("search_jobs_by_keyword", keyword))
                found = jobs.parse_mcp_jobs(res)[:5]
                return {"jobs": [{"title": j["title"], "link": j["link"], "location": j["location"]} for j in found]}
            except Exception:
                return {"error": "Jobs portal is currently unavailable."}

        def tool_match_resume() -> dict:
            prof = store.get_profile(user["id"])
            if not prof:
                return {"error": "No resume uploaded yet. Ask the user to attach a PDF or DOCX resume."}
            matched, err = asyncio.run(_run_mcp_match(prof, prof["redacted_text"], extra_receipts))
            if err:
                return {"error": err}
            return {"jobs": matched}

        tools = {
            "search_knowledge_base": agent.knowledge_tool(index, fact_map, embed_query if can_embed else None),
            "record_unanswered": lambda question: (store.add_unanswered(conv_id, question), {"ok": True})[1],
            "search_jobs": tool_search_jobs,
            "match_jobs_to_resume": tool_match_resume,
        }
        now = datetime.now(timezone.utc).astimezone()
        try:
            reply, used_facts, called, agent_receipts = agent.run_agent(
                client, text, history, tools, fact_map, now
            )
        except genai_errors.APIError as exc:
            if exc.code == 429:
                raise HTTPException(status_code=429, detail="Rate limit or monthly budget reached. Please try again shortly.")
            raise HTTPException(status_code=502, detail="AI service error. Please try again.")

        answerable = 0 if reply == agent.UNKNOWN or "record_unanswered" in called else 1
        model_msg = store.add_message(conv_id, "model", reply, answerable=answerable)
        all_receipts = extra_receipts + agent_receipts
        saved_receipts = store.add_receipts(conv_id, model_msg["id"], all_receipts)
        model_msg["receipts"] = saved_receipts

        if used_facts:
            led.record(
                user_id=user["id"], conversation_id=conv_id,
                message_id=model_msg["id"], fact_ids=used_facts, facts=fact_map, now=now,
            )

        new_title = text[:60] if conv["title"] == "New chat" else None
        store.update_conversation(conv_id, title=new_title)
        _, totals = store.get_messages(conv_id)
        return {
            "user_message": user_msg,
            "model_message": model_msg,
            "receipts": saved_receipts,
            "conversation_totals": totals,
        }

    @app.post("/conversations/{conv_id}/resume")
    async def upload_resume(conv_id: str, file: UploadFile = File(...), user: dict = Depends(current_user)):
        conv = store.get_conversation(conv_id, user["id"])
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if client is None:
            raise HTTPException(status_code=503, detail="Gemini client is not configured")

        data = await file.read()
        try:
            raw_text = jobs.extract_resume_text(data)
        except jobs.ResumeValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        clean_text = redact(raw_text)
        del raw_text, data  # never retain raw resume text or file bytes

        receipts_list: list[cost.Receipt] = []
        try:
            profile, prof_rec = jobs.extract_profile(client, clean_text)
            receipts_list.append(prof_rec)
        except genai_errors.APIError as exc:
            if exc.code == 429:
                raise HTTPException(status_code=429, detail="Rate limit or monthly budget reached. Please try again shortly.")
            raise HTTPException(status_code=502, detail="AI service error while reading resume.")

        store.save_profile(
            user["id"],
            skills=profile["skills"],
            years=profile["years"],
            location=profile["location"],
            target_roles=profile["target_roles"],
            redacted_text=clean_text,
        )

        matched_jobs, mcp_err = await _run_mcp_match(profile, clean_text, receipts_list)
        if mcp_err:
            reply_text = f"I extracted your profile ({len(profile['skills'])} skills), but {mcp_err}"
        elif not matched_jobs:
            reply_text = "I checked the jobs portal against your resume, and no jobs met the minimum match threshold right now."
        else:
            reply_text = f"I found {len(matched_jobs)} matching job{'s' if len(matched_jobs) != 1 else ''} based on your redacted resume."

        filename = (file.filename or "resume").strip()[:80]
        user_msg = store.add_message(conv_id, "user", f"Uploaded resume: {filename}", category="jobs")
        model_msg = store.add_message(
            conv_id, "model", reply_text, answerable=1,
            meta_data={"jobs": matched_jobs, "profile": profile},
        )
        saved_receipts = store.add_receipts(conv_id, model_msg["id"], receipts_list)
        model_msg["receipts"] = saved_receipts

        new_title = f"Resume: {filename}"[:60] if conv["title"] == "New chat" else None
        store.update_conversation(conv_id, title=new_title)
        _, totals = store.get_messages(conv_id)
        return {
            "user_message": user_msg,
            "model_message": model_msg,
            "jobs": matched_jobs,
            "profile": profile,
            "receipts": saved_receipts,
            "conversation_totals": totals,
        }

    @app.post("/messages/{msg_id}/feedback")
    def set_feedback(msg_id: str, body: FeedbackReq, user: dict = Depends(current_user)):
        msg = store.get_message_for_user(msg_id, user["id"])
        if not msg or msg["role"] != "model":
            raise HTTPException(status_code=404, detail="Message not found")
        fb = store.upsert_feedback(msg_id, msg["conversation_id"], body.value, source="human")
        return {"feedback": fb}

    def require_admin(request: Request) -> None:
        token = request.cookies.get(auth.ADMIN_COOKIE_NAME)
        if auth.verify_session(token, secret) != "__admin__":
            raise HTTPException(status_code=401, detail="Admin sign-in required")

    @app.post("/admin/login")
    def admin_login(body: AdminLoginReq, response: Response):
        expected = os.getenv("ADMIN_PASSCODE", "")
        if not expected:
            raise HTTPException(status_code=503, detail="ADMIN_PASSCODE is not configured")
        if not hmac.compare_digest(body.passcode, expected):
            raise HTTPException(status_code=401, detail="Invalid admin passcode")
        token = auth.sign_session("__admin__", secret)
        response.set_cookie(
            key=auth.ADMIN_COOKIE_NAME, value=token, httponly=True,
            samesite="lax", max_age=auth.SESSION_TTL, path="/",
        )
        return {"ok": True}

    @app.post("/admin/logout")
    def admin_logout(response: Response):
        response.delete_cookie(auth.ADMIN_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/admin/me")
    def admin_me(_: None = Depends(require_admin)):
        return {"admin": True}

    def _evaluate_idle(idle_minutes: int = 10) -> int:
        if client is None:
            return 0
        idle_list = store.list_idle_unrated_conversations(idle_minutes=idle_minutes)
        evaluated = 0
        for item in idle_list:
            try:
                val, reason, rec = eval_sentiment.evaluate_sentiment(client, item["messages"])
                store.upsert_feedback(
                    item["last_model_message_id"], item["conversation_id"],
                    val, source="ai", reason=reason,
                )
                store.add_receipts(item["conversation_id"], item["last_model_message_id"], [rec])
                evaluated += 1
            except Exception:
                continue
        return evaluated

    @app.post("/admin/sentiment/run")
    def run_sentiment(idle_minutes: int = 10, _: None = Depends(require_admin)):
        count = _evaluate_idle(idle_minutes=idle_minutes)
        return {"evaluated": count}

    @app.get("/admin/stats")
    def get_admin_stats(_: None = Depends(require_admin)):
        _evaluate_idle(idle_minutes=10)
        return store.admin_stats()

    @app.get("/admin/conversations/{conv_id}")
    def get_admin_conversation(conv_id: str, _: None = Depends(require_admin)):
        detail = store.admin_conversation_detail(conv_id)
        if not detail:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return detail

    @app.get("/admin/facts")
    def get_admin_facts(_: None = Depends(require_admin)):
        counts = store.told_counts()
        return {
            "facts": [
                {
                    "id": f.id,
                    "label": f.label,
                    "value": f.value,
                    "expires_at": f.expires_at.isoformat() if f.expires_at else None,
                    "told_users": counts.get(f.id, 0),
                }
                for f in fact_map.values()
            ]
        }

    @app.put("/admin/facts/{fact_id}")
    def update_admin_fact(fact_id: str, body: FactUpdateReq, _: None = Depends(require_admin)):
        nonlocal fact_map, index, kb_text
        if fact_id not in fact_map:
            raise HTTPException(status_code=404, detail="Fact not found")
        new_val = body.value.strip()
        old_val = fact_map[fact_id].value
        if not new_val:
            raise HTTPException(status_code=400, detail="Value cannot be empty")

        rows = yaml.safe_load(facts_path.read_text(encoding="utf-8"))
        for row in rows:
            if row["id"] == fact_id:
                row["value"] = new_val
                break
        new_yaml = yaml.safe_dump(rows, allow_unicode=True, sort_keys=False)
        new_kb = kb_text.replace(old_val, new_val) if old_val != new_val else kb_text

        facts_path.write_text(new_yaml, encoding="utf-8")
        kb_path.write_text(new_kb, encoding="utf-8")
        kb_text = new_kb
        fact_map = facts.load_facts(facts_path)
        new_chunks = retrieval.chunk(kb_text)
        index = retrieval.Index(new_chunks, index.vectors if len(new_chunks) == len(index.chunks) else None)

        now = datetime.now(timezone.utc).astimezone()
        drafted = led.scan(fact_map, now)
        return {"fact_id": fact_id, "old_value": old_val, "new_value": new_val, "drafted": len(drafted)}

    @app.get("/admin/notices")
    def get_admin_notices(_: None = Depends(require_admin)):
        return {"notices": store.list_admin_notices()}

    @app.post("/admin/notices/scan")
    def scan_admin_notices(_: None = Depends(require_admin)):
        now = datetime.now(timezone.utc).astimezone()
        drafted = led.scan(fact_map, now)
        return {"drafted": len(drafted)}

    @app.post("/admin/notices/{notice_id}/approve")
    def approve_admin_notice(notice_id: int, _: None = Depends(require_admin)):
        ok = led.approve(notice_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Draft notice not found")
        return {"ok": True}

    @app.post("/whatif")
    def whatif_skill(body: WhatIfReq, user: dict = Depends(current_user)):
        profile = store.get_profile(user["id"])
        if not profile:
            raise HTTPException(status_code=400, detail="Upload a resume first to run a what-if check.")
        skill = body.skill.strip()
        new_skills = list(dict.fromkeys([*profile["skills"], skill]))
        sim_profile = {**profile, "skills": new_skills}
        sim_text = f"{profile['redacted_text']}\n{skill}"

        cached = store.list_all_cached_jobs()
        job_vectors = {j["link"]: j["embedding"] for j in cached if j.get("embedding") is not None}
        ranked = jobs.rank_jobs(sim_profile, sim_text, cached, job_vectors=job_vectors)
        for j in ranked:
            j.pop("text", None)

        curriculum_text, rec = jobs.curriculum_week_for_skill(client, skill, index)
        receipt_dict = None
        if rec:
            receipt_dict = {
                "stage": rec.stage, "model": rec.model,
                "input_tokens": rec.input_tokens, "output_tokens": rec.output_tokens,
                "est_usd": round(rec.est_usd, 8),
            }
        return {"skill": skill, "curriculum": curriculum_text, "jobs": ranked, "receipt": receipt_dict}

    @app.get("/admin/demand")
    def get_admin_demand(_: None = Depends(require_admin)):
        return {
            "unanswered": store.list_unanswered(),
            "missing_skills": jobs.demand_mirror_gaps(store.list_all_cached_jobs(), kb_text),
        }

    dist = static_dir or (ROOT / "frontend" / "dist")
    if dist.exists():
        assets_dir = dist / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str):
            candidate = dist / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist / "index.html"))

    return app


app = create_app()
