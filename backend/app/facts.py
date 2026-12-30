"""Layer 4: typed facts, the source of truth for anything that can change or expire."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Fact:
    id: str
    label: str
    value: str
    expires_at: datetime | None = None

    def expired(self, now: datetime) -> bool:
        return self.expires_at is not None and now > self.expires_at


def load_facts(path: str | Path) -> dict[str, Fact]:
    rows = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    facts = {}
    for row in rows:
        exp = row.get("expires_at")
        facts[row["id"]] = Fact(row["id"], row["label"], row["value"],
                                datetime.fromisoformat(exp) if exp else None)
    return facts


def facts_in_text(text: str, facts: dict[str, Fact]) -> set[str]:
    """Deterministic backstop: catch fact values the model quoted but did not declare."""
    return {f.id for f in facts.values() if f.value in text}
