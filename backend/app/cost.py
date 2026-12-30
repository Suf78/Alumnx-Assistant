"""Layer 7: per-stage token and cost receipts."""
from __future__ import annotations

from dataclasses import dataclass

# USD per 1M tokens (input, output). Verify at https://ai.google.dev/gemini-api/docs/pricing
# before submitting. Free-tier calls cost nothing; we show the paid-equivalent estimate.
PRICES = {"gemini-3.1-flash-lite": (0.25, 1.50), "gemini-3.5-flash-lite": (0.30, 2.50),
          "gemini-embedding-001": (0.15, 0.0)}


@dataclass
class Receipt:
    stage: str
    model: str
    input_tokens: int
    output_tokens: int
    est_usd: float


def receipt(stage: str, model: str, usage) -> Receipt:
    """`usage` is response.usage_metadata. Thinking tokens are billed as output."""
    inp = getattr(usage, "prompt_token_count", 0) or 0
    out = ((getattr(usage, "candidates_token_count", 0) or 0)
           + (getattr(usage, "thoughts_token_count", 0) or 0))
    in_price, out_price = PRICES[model]
    return Receipt(stage, model, inp, out, (inp * in_price + out * out_price) / 1_000_000)


def total(receipts: list[Receipt]) -> dict:
    return {"input_tokens": sum(r.input_tokens for r in receipts),
            "output_tokens": sum(r.output_tokens for r in receipts),
            "est_usd": round(sum(r.est_usd for r in receipts), 8)}
