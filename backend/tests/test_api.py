from types import SimpleNamespace as NS

from fastapi.testclient import TestClient
from google.genai import types

from app.main import create_app


class ScriptedGemini:
    def __init__(self, turns):
        self.turns = list(turns)
        self.models = NS(generate_content=self.generate)

    def generate(self, **kw):
        turn = self.turns.pop(0)
        usage = NS(prompt_token_count=100, candidates_token_count=20, thoughts_token_count=10)
        if isinstance(turn, str):
            return NS(function_calls=None, text=turn, usage_metadata=usage)
        call = NS(name=turn[0], args=turn[1])
        content = types.Content(
            role="model",
            parts=[types.Part.from_function_call(name=turn[0], args=turn[1])],
        )
        return NS(function_calls=[call], candidates=[NS(content=content)], usage_metadata=usage)


def _client(tmp_path, turns=()):
    db = f"sqlite:///{tmp_path / 'test.db'}"
    app = create_app(db_url=db, gemini_client=ScriptedGemini(turns))
    return TestClient(app)


def test_health(tmp_path):
    c = _client(tmp_path)
    res = c.get("/health")
    assert res.status_code == 200 and res.json() == {"status": "ok"}


def test_auth_chat_receipts_and_isolation(tmp_path):
    c = _client(tmp_path, [
        ("search_knowledge_base", {"query": "accelerator fee"}),
        "The Standard plan is ₹20,060.\nFACTS: fee.accelerator.standard",
    ])
    assert c.get("/conversations").status_code == 401

    # Login creates user
    r = c.post("/auth/login", json={"name": "Asha", "passcode": "secret1"})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Asha"

    # Wrong passcode rejected
    c2 = TestClient(c.app)
    assert c2.post("/auth/login", json={"name": "Asha", "passcode": "wrong"}).status_code == 401

    # Create conversation and ask a question
    conv = c.post("/conversations", json={}).json()["conversation"]
    msg_res = c.post(f"/conversations/{conv['id']}/messages", json={"text": "What is the fee?"})
    assert msg_res.status_code == 200
    data = msg_res.json()
    assert "₹20,060" in data["model_message"]["text"]
    assert len(data["receipts"]) == 2
    assert data["conversation_totals"]["input_tokens"] == 200
    assert data["conversation_totals"]["output_tokens"] == 60
    assert data["conversation_totals"]["est_usd"] > 0

    # History lists the conversation with updated title and totals
    convs = c.get("/conversations").json()["conversations"]
    assert len(convs) == 1
    assert convs[0]["title"] == "What is the fee?"
    assert convs[0]["totals"]["input_tokens"] == 200

    # Second user cannot access Asha's conversation
    assert c2.post("/auth/login", json={"name": "Ravi", "passcode": "secret2"}).status_code == 200
    assert c2.get(f"/conversations/{conv['id']}/messages").status_code == 404
    assert c2.post(f"/conversations/{conv['id']}/messages", json={"text": "hi"}).status_code == 404

    # Delete Asha's data
    assert c.delete("/me").status_code == 200
    assert c.get("/auth/me").status_code == 401
