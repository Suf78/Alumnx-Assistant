"""Run eval/questions.jsonl against the real Gemini agent and save results to eval/results.jsonl."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from google import genai
from google.genai import errors as genai_errors

from app import agent, cost, facts, retrieval
from app.db import Store


def load_env():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def main():
    load_env()
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_FDE_TALENT_HUNT_KEY")
    base_url = os.getenv("GEMINI_BASE_URL", "https://fde-talent-hunt-geminikeys.onrender.com")
    client = genai.Client(api_key=key, http_options={"base_url": base_url} if base_url else None)

    data_dir = ROOT / "backend" / "data"
    kb_text = (data_dir / "knowledge_base.md").read_text(encoding="utf-8")
    fact_map = facts.load_facts(data_dir / "facts.yaml")
    chunks = retrieval.chunk(kb_text)
    hashes = [hashlib.sha256(c.full.encode("utf-8")).hexdigest() for c in chunks]

    store = Store(f"sqlite:///{ROOT / 'backend' / 'local.db'}")
    vectors = store.load_kb_vectors(hashes)
    if vectors is None:
        vectors, _ = retrieval.embed_with_usage(client, [c.full for c in chunks], is_query=False)
        store.save_kb_vectors(hashes, vectors)
    index = retrieval.Index(chunks, vectors)

    questions = [
        json.loads(line)
        for line in (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    results = []
    all_receipts = []
    now = datetime.now(timezone.utc).astimezone()

    for idx_q, item in enumerate(questions, 1):
        q = item["question"]
        for attempt in range(3):
            try:
                tools = {
                    "search_knowledge_base": agent.knowledge_tool(
                        index, fact_map, lambda s: retrieval.embed(client, [s], is_query=True)[0]
                    ),
                    "record_unanswered": lambda question: {"ok": True},
                }
                reply, used_facts, called, recs = agent.run_agent(client, q, [], tools, fact_map, now)
                break
            except genai_errors.APIError as exc:
                if exc.code == 429 and attempt < 2:
                    print(f"[{idx_q}/30] 429 rate limit, sleeping 25s...")
                    time.sleep(25)
                    continue
                raise

        refused = reply == agent.UNKNOWN
        ok = refused if not item["answerable"] else (not refused)
        all_receipts.extend(recs)
        row = {
            "index": idx_q,
            "question": q,
            "expect": item["expect"],
            "answerable": item["answerable"],
            "reply": reply,
            "tools": called,
            "facts": sorted(used_facts),
            "ok": ok,
        }
        results.append(row)
        print(f"[{idx_q}/30] {'PASS' if ok else 'FAIL'} | {q[:45]} -> {reply[:70].replace(chr(10), ' ')}")
        time.sleep(4.5)

    (ROOT / "eval" / "results.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )
    ans_ok = sum(1 for r in results if r["answerable"] and r["ok"])
    ref_ok = sum(1 for r in results if not r["answerable"] and r["ok"])
    tot = cost.total(all_receipts)
    print(f"\nSUMMARY: answerable={ans_ok}/25, refused={ref_ok}/5, total={ans_ok + ref_ok}/30, cost=${tot['est_usd']}")


if __name__ == "__main__":
    main()
