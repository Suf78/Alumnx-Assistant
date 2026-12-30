from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from app.main import create_app


def test_gatecheck_whatif_and_demand_mirror(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSCODE", "admin-secret")

    def generate(**kw):
        return NS(
            text="Week 3 covers Docker and containerization.",
            usage_metadata=NS(prompt_token_count=40, candidates_token_count=10, thoughts_token_count=0),
        )

    app = create_app(
        db_url=f"sqlite:///{tmp_path / 'extras.db'}",
        gemini_client=NS(models=NS(generate_content=generate)),
    )
    user = TestClient(app)
    admin = TestClient(app)

    user.post("/auth/login", json={"name": "Ravi", "passcode": "p1"})
    # Without resume -> 400
    assert user.post("/whatif", json={"skill": "Docker"}).status_code == 400

    # Seed profile, cached job with missing curriculum skill (Terraform), and unanswered question
    # Use Store directly on the same DB URL
    from app.db import Store
    store = Store(f"sqlite:///{tmp_path / 'extras.db'}")
    u = store.get_user_by_name("Ravi")
    store.save_profile(u["id"], skills=["Python"], years=3.0, location="Remote", target_roles=["FDE"], redacted_text="Python developer")
    store.upsert_job_cache([{
        "link": "https://jobs.alumnx.com/fde-1",
        "title": "FDE Infra Engineer",
        "text": "Need Python, Docker, and Terraform. Remote.",
        "embedding": None,
    }])
    store.add_unanswered("conv_test", "Do you offer weekend classes?")

    # Gatecheck /whatif
    w = user.post("/whatif", json={"skill": "Docker"})
    assert w.status_code == 200
    data = w.json()
    assert "Week 3" in data["curriculum"]
    assert len(data["jobs"]) == 1
    assert data["receipt"]["stage"] == "whatif"

    # Demand Mirror
    admin.post("/admin/login", json={"passcode": "admin-secret"})
    d = admin.get("/admin/demand").json()
    assert len(d["unanswered"]) == 1
    assert d["unanswered"][0]["question"] == "Do you offer weekend classes?"
    assert any(s["skill"] == "Terraform" and s["job_count"] == 1 for s in d["missing_skills"])
