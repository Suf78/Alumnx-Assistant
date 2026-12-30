"""Layer 8: SQLAlchemy Core storage for Step 1 (users, conversations, messages, receipts, KB cache)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import (Column, Float, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, delete, inspect, insert, select, text, update)

from .cost import Receipt
from .ledger import meta as ledger_meta

meta = MetaData()

users = Table(
    "users", meta,
    Column("id", String(64), primary_key=True),
    Column("name", String(120), unique=True, nullable=False),
    Column("passcode_hash", String(256), nullable=False),
    Column("created_at", String(64), nullable=False),
)

conversations = Table(
    "conversations", meta,
    Column("id", String(64), primary_key=True),
    Column("user_id", String(64), nullable=False, index=True),
    Column("title", String(200), nullable=False),
    Column("updated_at", String(64), nullable=False),
)

messages = Table(
    "messages", meta,
    Column("id", String(64), primary_key=True),
    Column("conversation_id", String(64), nullable=False, index=True),
    Column("role", String(16), nullable=False),  # user | model | notice
    Column("text", Text, nullable=False),
    Column("category", String(64), nullable=True),
    Column("answerable", Integer, nullable=True),
    Column("meta_json", Text, nullable=True),
    Column("created_at", String(64), nullable=False),
)

profiles = Table(
    "profiles", meta,
    Column("user_id", String(64), primary_key=True),
    Column("skills_json", Text, nullable=False),
    Column("years", Float, nullable=True),
    Column("location", String(120), nullable=True),
    Column("target_roles_json", Text, nullable=False),
    Column("redacted_text", Text, nullable=False),
    Column("updated_at", String(64), nullable=False),
)

job_cache = Table(
    "job_cache", meta,
    Column("link", String(512), primary_key=True),
    Column("title", String(256), nullable=False),
    Column("text", Text, nullable=False),
    Column("embedding_json", Text, nullable=True),
    Column("updated_at", String(64), nullable=False),
)

feedback = Table(
    "feedback", meta,
    Column("id", Integer, primary_key=True),
    Column("message_id", String(64), nullable=False, index=True),
    Column("conversation_id", String(64), nullable=False, index=True),
    Column("value", String(16), nullable=False),  # happy | neutral | not_happy
    Column("source", String(16), nullable=False),  # human | ai
    Column("reason", Text, nullable=True),
    Column("created_at", String(64), nullable=False),
    UniqueConstraint("message_id", "source"),
)

receipts = Table(
    "receipts", meta,
    Column("id", Integer, primary_key=True),
    Column("message_id", String(64), nullable=False, index=True),
    Column("conversation_id", String(64), nullable=False, index=True),
    Column("stage", String(32), nullable=False),
    Column("model", String(64), nullable=False),
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("est_usd", Float, nullable=False),
)

kb_vectors = Table(
    "kb_vectors", meta,
    Column("chunk_id", Integer, primary_key=True),
    Column("text_hash", String(64), nullable=False),
    Column("embedding_json", Text, nullable=False),
)

unanswered = Table(
    "unanswered", meta,
    Column("id", Integer, primary_key=True),
    Column("conversation_id", String(64), nullable=False, index=True),
    Column("question", Text, nullable=False),
    Column("created_at", String(64), nullable=False),
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Store:
    def __init__(self, url: str = "sqlite:///local.db"):
        kwargs = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
        self.engine = create_engine(url, pool_pre_ping=True, **kwargs)
        meta.create_all(self.engine)
        ledger_meta.create_all(self.engine)
        cols = {c["name"] for c in inspect(self.engine).get_columns("messages")}
        if "meta_json" not in cols:
            with self.engine.begin() as db:
                db.execute(text("ALTER TABLE messages ADD COLUMN meta_json TEXT"))

    def get_user_by_name(self, name: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(select(users).where(users.c.name == name)).mappings().first()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(select(users).where(users.c.id == user_id)).mappings().first()
            return dict(row) if row else None

    def create_user(self, name: str, passcode_hash: str) -> dict:
        uid = new_id("usr")
        ts = now_iso()
        with self.engine.begin() as db:
            db.execute(insert(users).values(id=uid, name=name, passcode_hash=passcode_hash, created_at=ts))
        return {"id": uid, "name": name, "created_at": ts}

    def list_conversations(self, user_id: str) -> list[dict]:
        with self.engine.connect() as db:
            convs = [dict(r) for r in db.execute(
                select(conversations)
                .where(conversations.c.user_id == user_id)
                .order_by(conversations.c.updated_at.desc())
            ).mappings()]
            for c in convs:
                recs = db.execute(
                    select(receipts).where(receipts.c.conversation_id == c["id"])
                ).mappings().all()
                c["totals"] = {
                    "input_tokens": sum(r["input_tokens"] for r in recs),
                    "output_tokens": sum(r["output_tokens"] for r in recs),
                    "est_usd": round(sum(r["est_usd"] for r in recs), 8),
                }
            return convs

    def create_conversation(self, user_id: str, title: str = "New chat") -> dict:
        cid = new_id("conv")
        ts = now_iso()
        with self.engine.begin() as db:
            db.execute(insert(conversations).values(id=cid, user_id=user_id, title=title, updated_at=ts))
        return {"id": cid, "user_id": user_id, "title": title, "updated_at": ts,
                "totals": {"input_tokens": 0, "output_tokens": 0, "est_usd": 0.0}}

    def get_conversation(self, conv_id: str, user_id: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(
                select(conversations).where(conversations.c.id == conv_id, conversations.c.user_id == user_id)
            ).mappings().first()
            return dict(row) if row else None

    def update_conversation(self, conv_id: str, *, title: str | None = None) -> None:
        vals = {"updated_at": now_iso()}
        if title is not None:
            vals["title"] = title
        with self.engine.begin() as db:
            db.execute(update(conversations).where(conversations.c.id == conv_id).values(**vals))

    def add_message(self, conv_id: str, role: str, text: str, *,
                    category: str | None = None, answerable: int | None = None,
                    meta_data: dict | None = None) -> dict:
        mid = new_id("msg")
        ts = now_iso()
        meta_str = json.dumps(meta_data) if meta_data is not None else None
        with self.engine.begin() as db:
            db.execute(insert(messages).values(
                id=mid, conversation_id=conv_id, role=role, text=text,
                category=category, answerable=answerable, meta_json=meta_str, created_at=ts))
        return {"id": mid, "conversation_id": conv_id, "role": role, "text": text,
                "category": category, "answerable": answerable, "meta": meta_data, "created_at": ts}

    def add_receipts(self, conv_id: str, msg_id: str, items: list[Receipt]) -> list[dict]:
        rows = []
        with self.engine.begin() as db:
            for r in items:
                db.execute(insert(receipts).values(
                    message_id=msg_id, conversation_id=conv_id, stage=r.stage,
                    model=r.model, input_tokens=r.input_tokens,
                    output_tokens=r.output_tokens, est_usd=r.est_usd))
                rows.append({"stage": r.stage, "model": r.model, "input_tokens": r.input_tokens,
                             "output_tokens": r.output_tokens, "est_usd": round(r.est_usd, 8)})
        return rows

    def get_messages(self, conv_id: str) -> tuple[list[dict], dict]:
        with self.engine.connect() as db:
            msgs = [dict(r) for r in db.execute(
                select(messages).where(messages.c.conversation_id == conv_id).order_by(messages.c.created_at.asc())
            ).mappings()]
            recs = [dict(r) for r in db.execute(
                select(receipts).where(receipts.c.conversation_id == conv_id)
            ).mappings()]
            fbs = [dict(r) for r in db.execute(
                select(feedback).where(feedback.c.conversation_id == conv_id)
            ).mappings()]
        by_msg: dict[str, list[dict]] = {}
        for r in recs:
            by_msg.setdefault(r["message_id"], []).append({
                "stage": r["stage"], "model": r["model"],
                "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"],
                "est_usd": round(r["est_usd"], 8),
            })
        fb_by_msg: dict[str, dict[str, dict]] = {}
        for f in fbs:
            fb_by_msg.setdefault(f["message_id"], {})[f["source"]] = {
                "value": f["value"], "reason": f["reason"], "created_at": f["created_at"],
            }
        for m in msgs:
            m["receipts"] = by_msg.get(m["id"], [])
            m["feedback"] = fb_by_msg.get(m["id"], {})
            raw_meta = m.pop("meta_json", None)
            m["meta"] = json.loads(raw_meta) if raw_meta else None
        totals = {
            "input_tokens": sum(r["input_tokens"] for r in recs),
            "output_tokens": sum(r["output_tokens"] for r in recs),
            "est_usd": round(sum(r["est_usd"] for r in recs), 8),
        }
        return msgs, totals

    def add_unanswered(self, conv_id: str, question: str) -> None:
        with self.engine.begin() as db:
            db.execute(insert(unanswered).values(
                conversation_id=conv_id, question=question, created_at=now_iso()))

    def load_kb_vectors(self, hashes: list[str]) -> list[list[float]] | None:
        with self.engine.connect() as db:
            rows = db.execute(select(kb_vectors).order_by(kb_vectors.c.chunk_id.asc())).mappings().all()
        if len(rows) != len(hashes):
            return None
        if any(r["text_hash"] != hashes[i] for i, r in enumerate(rows)):
            return None
        return [json.loads(r["embedding_json"]) for r in rows]

    def save_kb_vectors(self, hashes: list[str], vectors: list[list[float]]) -> None:
        with self.engine.begin() as db:
            db.execute(delete(kb_vectors))
            for i, (h, v) in enumerate(zip(hashes, vectors)):
                db.execute(insert(kb_vectors).values(
                    chunk_id=i, text_hash=h, embedding_json=json.dumps(v)))

    def delete_user_data(self, user_id: str) -> None:
        from .ledger import notices, told
        with self.engine.begin() as db:
            conv_ids = [r[0] for r in db.execute(
                select(conversations.c.id).where(conversations.c.user_id == user_id)).all()]
            if conv_ids:
                db.execute(delete(feedback).where(feedback.c.conversation_id.in_(conv_ids)))
                db.execute(delete(receipts).where(receipts.c.conversation_id.in_(conv_ids)))
                db.execute(delete(messages).where(messages.c.conversation_id.in_(conv_ids)))
                db.execute(delete(unanswered).where(unanswered.c.conversation_id.in_(conv_ids)))
                db.execute(delete(conversations).where(conversations.c.user_id == user_id))
            told_ids = [r[0] for r in db.execute(select(told.c.id).where(told.c.user_id == user_id)).all()]
            if told_ids:
                db.execute(delete(notices).where(notices.c.told_id.in_(told_ids)))
                db.execute(delete(told).where(told.c.user_id == user_id))
            db.execute(delete(profiles).where(profiles.c.user_id == user_id))
            db.execute(delete(users).where(users.c.id == user_id))

    def save_profile(self, user_id: str, *, skills: list[str], years: float | None,
                     location: str | None, target_roles: list[str], redacted_text: str) -> dict:
        ts = now_iso()
        vals = {
            "skills_json": json.dumps(skills),
            "years": years,
            "location": location,
            "target_roles_json": json.dumps(target_roles),
            "redacted_text": redacted_text,
            "updated_at": ts,
        }
        with self.engine.begin() as db:
            exists = db.execute(select(profiles.c.user_id).where(profiles.c.user_id == user_id)).first()
            if exists:
                db.execute(update(profiles).where(profiles.c.user_id == user_id).values(**vals))
            else:
                db.execute(insert(profiles).values(user_id=user_id, **vals))
        return {"user_id": user_id, "skills": skills, "years": years, "location": location,
                "target_roles": target_roles, "redacted_text": redacted_text, "updated_at": ts}

    def get_profile(self, user_id: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(select(profiles).where(profiles.c.user_id == user_id)).mappings().first()
        if not row:
            return None
        return {
            "user_id": row["user_id"],
            "skills": json.loads(row["skills_json"]),
            "years": row["years"],
            "location": row["location"],
            "target_roles": json.loads(row["target_roles_json"]),
            "redacted_text": row["redacted_text"],
            "updated_at": row["updated_at"],
        }

    def get_cached_jobs(self, links: list[str]) -> dict[str, dict]:
        if not links:
            return {}
        with self.engine.connect() as db:
            rows = db.execute(select(job_cache).where(job_cache.c.link.in_(links))).mappings().all()
        return {
            r["link"]: {
                "link": r["link"],
                "title": r["title"],
                "text": r["text"],
                "embedding": json.loads(r["embedding_json"]) if r["embedding_json"] else None,
            }
            for r in rows
        }

    def list_all_cached_jobs(self) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(select(job_cache)).mappings().all()
        return [
            {
                "link": r["link"],
                "title": r["title"],
                "text": r["text"],
                "embedding": json.loads(r["embedding_json"]) if r["embedding_json"] else None,
            }
            for r in rows
        ]

    def list_unanswered(self) -> list[dict]:
        with self.engine.connect() as db:
            rows = db.execute(select(unanswered).order_by(unanswered.c.id.desc())).mappings().all()
        return [dict(r) for r in rows]

    def upsert_job_cache(self, items: list[dict]) -> None:
        ts = now_iso()
        with self.engine.begin() as db:
            for item in items:
                emb = json.dumps(item["embedding"]) if item.get("embedding") is not None else None
                exists = db.execute(select(job_cache.c.link).where(job_cache.c.link == item["link"])).first()
                if exists:
                    db.execute(update(job_cache).where(job_cache.c.link == item["link"]).values(
                        title=item["title"], text=item["text"], embedding_json=emb, updated_at=ts))
                else:
                    db.execute(insert(job_cache).values(
                        link=item["link"], title=item["title"], text=item["text"],
                        embedding_json=emb, updated_at=ts))

    def get_message_for_user(self, msg_id: str, user_id: str) -> dict | None:
        with self.engine.connect() as db:
            row = db.execute(
                select(messages.c.id, messages.c.conversation_id, messages.c.role)
                .join(conversations, conversations.c.id == messages.c.conversation_id)
                .where(messages.c.id == msg_id, conversations.c.user_id == user_id)
            ).mappings().first()
            return dict(row) if row else None

    def upsert_feedback(self, message_id: str, conversation_id: str, value: str,
                        source: str, reason: str | None = None) -> dict:
        ts = now_iso()
        with self.engine.begin() as db:
            existing = db.execute(
                select(feedback.c.id).where(feedback.c.message_id == message_id, feedback.c.source == source)
            ).first()
            if existing:
                db.execute(
                    update(feedback)
                    .where(feedback.c.id == existing[0])
                    .values(value=value, reason=reason, created_at=ts)
                )
            else:
                db.execute(insert(feedback).values(
                    message_id=message_id, conversation_id=conversation_id,
                    value=value, source=source, reason=reason, created_at=ts,
                ))
        return {"message_id": message_id, "value": value, "source": source, "reason": reason, "created_at": ts}

    def list_idle_unrated_conversations(self, idle_minutes: int = 10) -> list[dict]:
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=idle_minutes)).isoformat()
        out = []
        with self.engine.connect() as db:
            convs = db.execute(select(conversations).where(conversations.c.updated_at <= cutoff)).mappings().all()
            for c in convs:
                msgs = [dict(r) for r in db.execute(
                    select(messages).where(messages.c.conversation_id == c["id"]).order_by(messages.c.created_at.asc())
                ).mappings()]
                model_msgs = [m for m in msgs if m["role"] == "model"]
                if not model_msgs:
                    continue
                last_model = model_msgs[-1]
                has_any_fb = db.execute(
                    select(feedback.c.id).where(feedback.c.message_id == last_model["id"])
                ).first()
                if not has_any_fb:
                    out.append({"conversation_id": c["id"], "last_model_message_id": last_model["id"], "messages": msgs})
        return out

    def admin_stats(self) -> dict:
        with self.engine.connect() as db:
            all_users = {r["id"]: r["name"] for r in db.execute(select(users.c.id, users.c.name)).mappings()}
            all_convs = [dict(r) for r in db.execute(
                select(conversations).order_by(conversations.c.updated_at.desc())
            ).mappings()]
            all_msgs = [dict(r) for r in db.execute(select(messages)).mappings()]
            all_recs = [dict(r) for r in db.execute(select(receipts)).mappings()]
            all_fb = [dict(r) for r in db.execute(select(feedback)).mappings()]

        human_counts = {"happy": 0, "neutral": 0, "not_happy": 0}
        ai_counts = {"happy": 0, "neutral": 0, "not_happy": 0}
        fb_by_conv: dict[str, dict[str, set[str]]] = {}
        for f in all_fb:
            bucket = human_counts if f["source"] == "human" else ai_counts
            if f["value"] in bucket:
                bucket[f["value"]] += 1
            fb_by_conv.setdefault(f["conversation_id"], {"human": set(), "ai": set()})[f["source"]].add(f["value"])

        cat_counts: dict[str, int] = {}
        msg_count_by_conv: dict[str, int] = {}
        for m in all_msgs:
            msg_count_by_conv[m["conversation_id"]] = msg_count_by_conv.get(m["conversation_id"], 0) + 1
            if m["role"] == "user" and m.get("category"):
                cat_counts[m["category"]] = cat_counts.get(m["category"], 0) + 1

        stage_map: dict[str, dict] = {}
        cost_by_conv: dict[str, float] = {}
        for r in all_recs:
            cost_by_conv[r["conversation_id"]] = cost_by_conv.get(r["conversation_id"], 0.0) + r["est_usd"]
            s = stage_map.setdefault(r["stage"], {"stage": r["stage"], "input_tokens": 0, "output_tokens": 0, "est_usd": 0.0})
            s["input_tokens"] += r["input_tokens"]
            s["output_tokens"] += r["output_tokens"]
            s["est_usd"] += r["est_usd"]

        by_stage = [
            {**v, "est_usd": round(v["est_usd"], 8)}
            for v in sorted(stage_map.values(), key=lambda x: x["est_usd"], reverse=True)
        ]
        totals = {
            "input_tokens": sum(r["input_tokens"] for r in all_recs),
            "output_tokens": sum(r["output_tokens"] for r in all_recs),
            "est_usd": round(sum(r["est_usd"] for r in all_recs), 8),
        }
        conv_rows = [
            {
                "id": c["id"],
                "user_name": all_users.get(c["user_id"], "Unknown"),
                "title": c["title"],
                "updated_at": c["updated_at"],
                "message_count": msg_count_by_conv.get(c["id"], 0),
                "human_sentiments": sorted(fb_by_conv.get(c["id"], {}).get("human", set())),
                "ai_sentiments": sorted(fb_by_conv.get(c["id"], {}).get("ai", set())),
                "est_usd": round(cost_by_conv.get(c["id"], 0.0), 8),
            }
            for c in all_convs
        ]
        return {
            "counts": {
                "users": len(all_users),
                "conversations": len(all_convs),
                "messages": len(all_msgs),
            },
            "tokens": totals,
            "by_stage": by_stage,
            "human_sentiment": human_counts,
            "ai_sentiment": ai_counts,
            "categories": [
                {"category": k, "count": v}
                for k, v in sorted(cat_counts.items(), key=lambda x: x[1], reverse=True)
            ],
            "conversations": conv_rows,
        }

    def admin_conversation_detail(self, conv_id: str) -> dict | None:
        with self.engine.connect() as db:
            conv = db.execute(select(conversations).where(conversations.c.id == conv_id)).mappings().first()
            if not conv:
                return None
            user = db.execute(select(users.c.id, users.c.name).where(users.c.id == conv["user_id"])).mappings().first()
        msgs, totals = self.get_messages(conv_id)
        return {
            "conversation": dict(conv),
            "user": dict(user) if user else {"id": conv["user_id"], "name": "Unknown"},
            "messages": msgs,
            "totals": totals,
        }

    def told_counts(self) -> dict[str, int]:
        from .ledger import told
        counts: dict[str, set[str]] = {}
        with self.engine.connect() as db:
            for r in db.execute(select(told.c.fact_id, told.c.user_id)).mappings():
                counts.setdefault(r["fact_id"], set()).add(r["user_id"])
        return {fid: len(uids) for fid, uids in counts.items()}

    def list_admin_notices(self) -> list[dict]:
        from .ledger import notices, told
        q = (
            select(
                notices.c.id, notices.c.kind, notices.c.new_value,
                notices.c.body, notices.c.status,
                told.c.user_id, told.c.conversation_id, told.c.message_id,
                told.c.fact_id, told.c.value_seen,
            )
            .join(told, told.c.id == notices.c.told_id)
            .order_by(notices.c.id.desc())
        )
        with self.engine.connect() as db:
            user_names = {r["id"]: r["name"] for r in db.execute(select(users.c.id, users.c.name)).mappings()}
            rows = []
            for r in db.execute(q).mappings():
                d = dict(r)
                d["user_name"] = user_names.get(d["user_id"], "Unknown")
                rows.append(d)
            return rows
