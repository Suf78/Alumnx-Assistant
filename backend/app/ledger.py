"""Layer 5: the Third Tick ledger. No LLM calls, so it costs zero tokens."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (Column, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, insert, select, update)

from .facts import Fact

meta = MetaData()
told = Table("told", meta,
             Column("id", Integer, primary_key=True),
             Column("user_id", String(64), nullable=False, index=True),
             Column("conversation_id", String(64), nullable=False),
             Column("message_id", String(64), nullable=False),
             Column("fact_id", String(80), nullable=False, index=True),
             Column("value_seen", Text, nullable=False),
             Column("expired_when_told", Integer, nullable=False),
             UniqueConstraint("message_id", "fact_id"))
notices = Table("notices", meta,
                Column("id", Integer, primary_key=True),
                Column("told_id", Integer, nullable=False),
                Column("kind", String(10), nullable=False),  # changed | expired | removed
                Column("new_value", Text, nullable=False),
                Column("body", Text, nullable=False),
                Column("status", String(10), nullable=False, default="draft"),
                UniqueConstraint("told_id", "kind", "new_value"))


class Ledger:
    def __init__(self, url: str = "sqlite://"):
        self.engine = create_engine(url)
        meta.create_all(self.engine)

    def record(self, *, user_id, conversation_id, message_id, fact_ids,
               facts: dict[str, Fact], now: datetime) -> None:
        with self.engine.begin() as db:
            for fid in sorted(set(fact_ids) & facts.keys()):
                f = facts[fid]
                db.execute(insert(told).values(
                    user_id=user_id, conversation_id=conversation_id,
                    message_id=message_id, fact_id=fid, value_seen=f.value,
                    expired_when_told=int(f.expired(now))))

    def scan(self, facts: dict[str, Fact], now: datetime) -> list[dict]:
        """Draft a notice for each told fact that is now wrong. Safe to run repeatedly."""
        created = []
        with self.engine.begin() as db:
            for row in db.execute(select(told)).mappings().all():
                f = facts.get(row["fact_id"])
                if f is None:
                    kind, new, body = "removed", "", "Something I told you earlier is no longer listed. Please check with support."
                elif f.value != row["value_seen"]:
                    kind, new = "changed", f.value
                    body = f"Update: {f.label} is now {f.value}. I told you {row['value_seen']} earlier."
                elif f.expired(now) and not row["expired_when_told"]:
                    kind, new = "expired", f.value
                    body = f"Heads-up: {f.label} ({f.value}) has now passed."
                else:
                    continue
                seen = db.execute(select(notices.c.id).where(
                    notices.c.told_id == row["id"], notices.c.kind == kind,
                    notices.c.new_value == new)).first()
                if seen:
                    continue
                nid = db.execute(insert(notices).values(
                    told_id=row["id"], kind=kind, new_value=new, body=body,
                    status="draft")).inserted_primary_key[0]
                created.append({"id": nid, "user_id": row["user_id"],
                                "conversation_id": row["conversation_id"],
                                "message_id": row["message_id"], "kind": kind, "body": body})
        return created

    def approve(self, notice_id: int) -> bool:
        """A human approves before anything reaches a user. True only the first time."""
        with self.engine.begin() as db:
            done = db.execute(update(notices).where(
                notices.c.id == notice_id, notices.c.status == "draft"
            ).values(status="sent"))
            return done.rowcount == 1

    def inbox(self, user_id: str) -> list[dict]:
        """Approved notices for one user only."""
        q = (select(notices.c.body, told.c.conversation_id, told.c.message_id)
             .join(told, told.c.id == notices.c.told_id)
             .where(told.c.user_id == user_id, notices.c.status == "sent"))
        with self.engine.connect() as db:
            return [dict(r) for r in db.execute(q).mappings()]
