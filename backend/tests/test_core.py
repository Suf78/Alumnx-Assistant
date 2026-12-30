import asyncio
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from google.genai import types

from app import agent
from app.retrieval import MAX_CHARS, Index, chunk
from app.cost import receipt, total
from app.facts import facts_in_text, load_facts
from app.jobs_mcp import ForbiddenTool, search_jobs, text_argument
from app.ledger import Ledger
from app.redact import redact

DATA = Path(__file__).parent.parent / "data"
FACTS = load_facts(DATA / "facts.yaml")
KB = (DATA / "knowledge_base.md").read_text(encoding="utf-8")
NOW = datetime.fromisoformat("2026-12-29T15:00:00+05:30")
LATER = datetime.fromisoformat("2027-01-04T00:00:00+05:30")


def told(ledger, user, msg, *ids, now=NOW):
    ledger.record(user_id=user, conversation_id="c-" + user, message_id=msg,
                  fact_ids=ids, facts=FACTS, now=now)


def test_every_fact_is_in_the_knowledge_base():
    assert [f.id for f in FACTS.values() if f.value not in KB] == []


def test_change_notifies_only_people_who_were_told():
    led = Ledger()
    told(led, "asha", "m1", "fee.accelerator.standard")
    told(led, "ravi", "m2", "contact.email")
    new = dict(FACTS)
    new["fee.accelerator.standard"] = replace(FACTS["fee.accelerator.standard"], value="₹21,000")
    made = led.scan(new, NOW)
    assert [n["user_id"] for n in made] == ["asha"] and made[0]["kind"] == "changed"
    assert led.scan(new, NOW) == []                      # no duplicates
    assert led.inbox("asha") == []                       # nothing before approval
    assert led.approve(made[0]["id"]) and not led.approve(made[0]["id"])
    assert "₹21,000" in led.inbox("asha")[0]["body"] and led.inbox("ravi") == []


def test_date_passing_triggers_without_any_edit():
    led = Ledger()
    told(led, "asha", "m1", "date.hunt.deadline")
    told(led, "ravi", "m2", "date.hunt.deadline", now=LATER)  # already told it had passed
    assert [(n["user_id"], n["kind"]) for n in led.scan(FACTS, LATER)] == [("asha", "expired")]


def test_quoted_value_is_caught_even_if_undeclared():
    assert "fee.accelerator.standard" in facts_in_text("It costs ₹20,060.", FACTS)


def test_redaction():
    out = redact("Mail a.b+x@mail.co.in or +91 99490 14298, github.com/abc. 2019-2023, 5 LPA")
    assert "@" not in out and "99490" not in out and "github.com" not in out
    assert "2019-2023" in out and "5 LPA" in out


def test_cost_counts_thinking_as_output():
    r = receipt("answer", "gemini-3.1-flash-lite",
                NS(prompt_token_count=1000, candidates_token_count=100, thoughts_token_count=50))
    assert r.output_tokens == 150 and total([r])["est_usd"] == pytest.approx(0.000475)


class FakeGemini:
    """Replays scripted model turns: a (tool, args) tuple or a final string."""

    def __init__(self, *turns):
        self.turns = list(turns)
        self.models = NS(generate_content=self.generate)

    def generate(self, **kw):
        turn = self.turns.pop(0)
        usage = NS(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=None)
        if isinstance(turn, str):
            return NS(function_calls=None, text=turn, usage_metadata=usage)
        call = NS(name=turn[0], args=turn[1])
        content = types.Content(role="model", parts=[types.Part.from_function_call(name=turn[0], args=turn[1])])
        return NS(function_calls=[call], candidates=[NS(content=content)], usage_metadata=usage)


def run(*turns):
    tools = {"search_knowledge_base": agent.knowledge_tool(Index(chunk(KB)), FACTS),
             "record_unanswered": lambda question: {"ok": True}}
    return agent.run_agent(FakeGemini(*turns), "q", [], tools, FACTS, NOW)


def test_agent_searches_then_answers_and_tags_facts():
    reply, used, called, receipts = run(
        ("search_knowledge_base", {"query": "accelerator fee"}),
        "It is ₹20,060.\nFACTS: fee.accelerator.standard,made.up")
    assert reply == "It is ₹20,060." and used == {"fee.accelerator.standard"}
    assert called == ["search_knowledge_base"] and len(receipts) == 2


def test_logged_gap_forces_the_fixed_refusal():
    reply, used, _, _ = run(("record_unanswered", {"question": "hostel?"}), "The hostel is Rs 5")
    assert reply == agent.UNKNOWN and used == set()


def test_numbers_without_a_tool_are_refused():
    assert run("The fee is 500 rupees")[0] == agent.UNKNOWN
    assert run("Hello! How can I help?")[0] == "Hello! How can I help?"


def test_unregistered_tool_is_not_run():
    assert run(("post_job", {}), "Done")[2] == ["post_job"]


def test_chunks_keep_their_heading_and_stay_small():
    chunks = chunk(KB)
    assert all(c.path for c in chunks) and max(len(c.text) for c in chunks) <= MAX_CHARS + 200


def test_post_job_is_blocked_before_any_network_call():
    with pytest.raises(ForbiddenTool):
        asyncio.run(search_jobs("post_job", "x", url="http://unused.invalid"))


def test_argument_name_comes_from_schema():
    assert text_argument({"properties": {"limit": {"type": "integer"}, "resume_text": {"type": "string"}},
                          "required": ["resume_text"]}) == "resume_text"
