"""Layer 6: question categorization and AI sentiment evaluation for unrated idle chats."""
from __future__ import annotations

import json
import os
import re

from google.genai import types

from . import cost

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
VALID_SENTIMENTS = ("happy", "neutral", "not_happy")


def categorize_question(text: str) -> str:
    """Fast deterministic category tag for dashboard analytics (zero tokens)."""
    t = text.lower()
    if any(w in t for w in ("fee", "cost", "price", "gst", "₹", "rupee", "discount", "pay")):
        return "fees"
    if any(w in t for w in ("date", "when", "start", "deadline", "cohort", "schedule", "demo")):
        return "dates"
    if any(w in t for w in ("mentor", "leader", "executive", "1:1")):
        return "mentorship"
    if any(w in t for w in ("job", "resume", "placement", "hire", "intern", "role", "skill")):
        return "jobs"
    if any(w in t for w in ("accelerator", "program", "curriculum", "week", "project")):
        return "programs"
    if any(w in t for w in ("contact", "email", "phone", "whatsapp", "support", "founder")):
        return "support"
    return "other"


def evaluate_sentiment(client, msgs: list[dict]) -> tuple[str, str, cost.Receipt]:
    """Evaluate user sentiment for an idle unrated conversation."""
    transcript = "\n".join(
        f"{m['role']}: {m['text'][:500]}" for m in msgs[-8:] if m["role"] in ("user", "model")
    )
    prompt = (
        "Classify the user's overall satisfaction in this conversation as JSON with keys "
        '"sentiment" (one of "happy", "neutral", "not_happy") and "reason" (one short sentence).\n\n'
        f"{transcript}"
    )
    res = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            temperature=0.0,
        ),
    )
    rec = cost.receipt("sentiment", MODEL, res.usage_metadata)
    raw = (res.text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = {}
    val = str(parsed.get("sentiment") or "neutral").strip().lower()
    if val not in VALID_SENTIMENTS:
        val = "neutral"
    reason = str(parsed.get("reason") or "Evaluated from conversation tone.").strip()[:240]
    return val, reason, rec
