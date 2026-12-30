import json
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient
from google.genai import types

from app.main import create_app


def test_feedback_sentiment_and_admin_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSCODE", "admin-secret")
    turns = [
        ("search_knowledge_base", {"query": "accelerator fee"}),
        "It costs ₹20,060.\nFACTS: fee.accelerator.standard",
        ("search_knowledge_base", {"query": "mentorship"}),
        "Mentorship is ₹1,25,000.\nFACTS: fee.mentorship",
    ]

    def generate(**kw):
        if turns:
            t = turns.pop(0)
            usage = NS(prompt_token_count=40, candidates_token_count=15, thoughts_token_count=0)
            if isinstance(t, str):
                return NS(function_calls=None, text=t, usage_metadata=usage)
            call = NS(name=t[0], args=t[1])
            content = types.Content(role="model", parts=[types.Part.from_function_call(name=t[0], args=t[1])])
            return NS(function_calls=[call], candidates=[NS(content=content)], usage_metadata=usage)
        # Sentiment call
        return NS(
            text=json.dumps({"sentiment": "happy", "reason": "User got a clear answer."}),
            usage_metadata=NS(prompt_token_count=60, candidates_token_count=12, thoughts_token_count=0),
        )

    app = create_app(
        db_url=f"sqlite:///{tmp_path / 'fb.db'}",
        gemini_client=NS(models=NS(generate_content=generate)),
    )
    c1 = TestClient(app)
    c2 = TestClient(app)

    c1.post("/auth/login", json={"name": "Asha", "passcode": "p1"})
    conv1 = c1.post("/conversations", json={}).json()["conversation"]
    m1 = c1.post(f"/conversations/{conv1['id']}/messages", json={"text": "What is the fee?"}).json()["model_message"]

    # Rate and change rating
    assert c1.post(f"/messages/{m1['id']}/feedback", json={"value": "happy"}).status_code == 200
    assert c1.post(f"/messages/{m1['id']}/feedback", json={"value": "not_happy"}).status_code == 200

    # User 2 cannot rate User 1's message
    c2.post("/auth/login", json={"name": "Ravi", "passcode": "p2"})
    assert c2.post(f"/messages/{m1['id']}/feedback", json={"value": "happy"}).status_code == 404

    # User 2 has an unrated conversation
    conv2 = c2.post("/conversations", json={}).json()["conversation"]
    c2.post(f"/conversations/{conv2['id']}/messages", json={"text": "Tell me about mentorship"})

    # Admin auth required
    admin = TestClient(app)
    assert admin.get("/admin/stats").status_code == 401
    assert admin.post("/admin/login", json={"passcode": "wrong"}).status_code == 401
    assert admin.post("/admin/login", json={"passcode": "admin-secret"}).status_code == 200

    # Trigger AI sentiment on unrated conversation
    run = admin.post("/admin/sentiment/run?idle_minutes=0").json()
    assert run["evaluated"] == 1

    stats = admin.get("/admin/stats").json()
    assert stats["human_sentiment"] == {"happy": 0, "neutral": 0, "not_happy": 1}
    assert stats["ai_sentiment"] == {"happy": 1, "neutral": 0, "not_happy": 0}
    assert stats["counts"]["conversations"] == 2
    assert any(cat["category"] == "fees" for cat in stats["categories"])
    assert any(s["stage"] == "sentiment" for s in stats["by_stage"])

    detail = admin.get(f"/admin/conversations/{conv2['id']}").json()
    assert detail["user"]["name"] == "Ravi"
    assert detail["messages"][-1]["feedback"]["ai"]["value"] == "happy"
