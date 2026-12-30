import shutil
from pathlib import Path
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient
from google.genai import types

from app.main import create_app

SRC_DATA = Path(__file__).parent.parent / "data"


def test_third_tick_fact_edit_approval_and_kb_sync(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSCODE", "admin-secret")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    shutil.copy(SRC_DATA / "facts.yaml", data_dir / "facts.yaml")
    shutil.copy(SRC_DATA / "knowledge_base.md", data_dir / "knowledge_base.md")

    turns = [
        ("search_knowledge_base", {"query": "accelerator fee"}),
        "Standard fee is ₹20,060.\nFACTS: fee.accelerator.standard",
        ("search_knowledge_base", {"query": "support email"}),
        "Email support@alumnx.com.\nFACTS: contact.email",
    ]

    def generate(**kw):
        t = turns.pop(0)
        usage = NS(prompt_token_count=30, candidates_token_count=10, thoughts_token_count=0)
        if isinstance(t, str):
            return NS(function_calls=None, text=t, usage_metadata=usage)
        call = NS(name=t[0], args=t[1])
        content = types.Content(role="model", parts=[types.Part.from_function_call(name=t[0], args=t[1])])
        return NS(function_calls=[call], candidates=[NS(content=content)], usage_metadata=usage)

    app = create_app(
        db_url=f"sqlite:///{tmp_path / 'tt.db'}",
        gemini_client=NS(models=NS(generate_content=generate)),
        data_dir=data_dir,
    )
    asha = TestClient(app)
    ravi = TestClient(app)
    admin = TestClient(app)

    asha.post("/auth/login", json={"name": "Asha", "passcode": "p1"})
    c_asha = asha.post("/conversations", json={}).json()["conversation"]["id"]
    m_asha = asha.post(f"/conversations/{c_asha}/messages", json={"text": "Fee?"}).json()["model_message"]

    ravi.post("/auth/login", json={"name": "Ravi", "passcode": "p2"})
    c_ravi = ravi.post("/conversations", json={}).json()["conversation"]["id"]
    ravi.post(f"/conversations/{c_ravi}/messages", json={"text": "Email?"})

    admin.post("/admin/login", json={"passcode": "admin-secret"})
    facts_list = admin.get("/admin/facts").json()["facts"]
    std = next(f for f in facts_list if f["id"] == "fee.accelerator.standard")
    assert std["told_users"] == 1

    # Edit fact -> drafts only for Asha, updates KB too
    upd = admin.put("/admin/facts/fee.accelerator.standard", json={"value": "₹21,000"}).json()
    assert upd["drafted"] == 1
    assert "₹21,000" in (data_dir / "knowledge_base.md").read_text(encoding="utf-8")
    assert "₹20,060" not in (data_dir / "knowledge_base.md").read_text(encoding="utf-8")

    # Not delivered before approval
    assert asha.get(f"/conversations/{c_asha}/messages").json()["notices"] == []

    # Approve notice
    notices = admin.get("/admin/notices").json()["notices"]
    assert len(notices) == 1 and notices[0]["status"] == "draft"
    assert admin.post(f"/admin/notices/{notices[0]['id']}/approve").status_code == 200

    # Asha gets notice + amber tick target; Ravi gets nothing
    asha_msgs = asha.get(f"/conversations/{c_asha}/messages").json()
    assert len(asha_msgs["notices"]) == 1
    assert "₹21,000" in asha_msgs["notices"][0]["body"]
    assert asha_msgs["notices"][0]["message_id"] == m_asha["id"]
    assert ravi.get(f"/conversations/{c_ravi}/messages").json()["notices"] == []
