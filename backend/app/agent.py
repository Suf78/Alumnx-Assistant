"""Layer 4: the agent. The model picks tools; code runs them and enforces the rules."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from google.genai import types

from .cost import receipt
from .facts import Fact, facts_in_text

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
UNKNOWN = "I don't have that in my knowledge base. You can reach the team at support@alumnx.com."
SYSTEM = (Path(__file__).parent / "system_prompt.md").read_text(encoding="utf-8")
MAX_ROUNDS = 3


def _decl(name, description, **params):
    schema = {"type": "OBJECT", "properties": {k: {"type": "STRING", "description": v}
                                               for k, v in params.items()},
              "required": list(params)}
    return types.FunctionDeclaration(name=name, description=description,
                                     parameters=schema if params else None)


TOOLS = types.Tool(function_declarations=[
    _decl("search_knowledge_base", "Get the most relevant Alumnx knowledge base sections.",
          query="Standalone search query"),
    _decl("match_jobs_to_resume", "Rank Alumnx jobs against the user's uploaded resume."),
    _decl("search_jobs", "Search Alumnx jobs by role, skill or location.", keyword="Search words"),
    _decl("record_unanswered", "Log a question the knowledge base cannot answer.",
          question="The question"),
])


def knowledge_tool(index, facts: dict[str, Fact], embed_query=None):
    def run(query: str) -> dict:
        hits = index.search(query, embed_query(query) if embed_query else None)
        text = "\n\n".join(c.full for c in hits)
        found = facts_in_text(text, facts)
        return {"sections": text,
                "facts": [f"{i}: {facts[i].label} = {facts[i].value}" for i in sorted(found)]}
    return run


def _split_tags(text: str) -> tuple[str, set[str]]:
    body, _, tail = text.rpartition("\nFACTS:")
    if not body:
        return text.strip(), set()
    return body.strip(), {t.strip() for t in tail.split(",") if t.strip()}


def run_agent(client, question: str, history: list, tools: dict, facts: dict[str, Fact],
              now: datetime):
    """Returns (reply, fact_ids_used, tools_called, receipts). `tools` maps name -> function."""
    contents = [types.Content(role=m["role"], parts=[types.Part(text=m["text"])])
                for m in history[-6:]]
    contents.append(types.Content(role="user", parts=[types.Part(text=question)]))
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM.replace("{now}", now.isoformat()), tools=[TOOLS],
        thinking_config=types.ThinkingConfig(thinking_level="minimal"),
        temperature=0.2)
    called, receipts = [], []

    for _ in range(MAX_ROUNDS):
        res = client.models.generate_content(model=MODEL, contents=contents, config=config)
        receipts.append(receipt("agent", MODEL, res.usage_metadata))
        calls = res.function_calls
        if not calls:
            break
        contents.append(res.candidates[0].content)  # keeps the model's thought signature
        parts = []
        for call in calls:
            called.append(call.name)
            fn = tools.get(call.name)  # anything not registered is refused
            result = fn(**(call.args or {})) if fn else {"error": "tool not available"}
            parts.append(types.Part.from_function_response(name=call.name, response=result))
        contents.append(types.Content(role="user", parts=parts))
    else:
        return UNKNOWN, set(), called, receipts

    reply, tagged = _split_tags(res.text or "")
    # Code-level guards: a logged gap means refuse; numbers need a tool behind them.
    if not reply or "record_unanswered" in called or (not called and any(c.isdigit() for c in reply)):
        return UNKNOWN, set(), called, receipts
    return reply, (tagged & facts.keys()) | facts_in_text(reply, facts), called, receipts
