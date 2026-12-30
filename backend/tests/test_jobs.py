import io
import json
from types import SimpleNamespace as NS

import docx
import pytest
from fastapi.testclient import TestClient

from app import jobs
from app.main import create_app


def _make_docx(text: str) -> bytes:
    d = docx.Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_rejects_oversized_and_invalid_files():
    with pytest.raises(jobs.ResumeValidationError, match="2 MB"):
        jobs.extract_resume_text(b"%PDF-" + b"x" * (jobs.MAX_RESUME_BYTES + 1))

    with pytest.raises(jobs.ResumeValidationError, match="PDF and DOCX"):
        jobs.extract_resume_text(b"not a pdf or docx")

    with pytest.raises(jobs.ResumeValidationError, match="PDF and DOCX"):
        jobs.extract_resume_text(b"PK\x03\x04not_a_real_docx")


def test_gates_and_substring_quote_guard():
    profile = {"skills": ["Python", "FastAPI"], "years": 3.0, "location": "Bengaluru", "target_roles": ["Backend Engineer"]}
    job_list = [
        {
            "link": "https://jobs.alumnx.com/1",
            "title": "Python Backend Engineer",
            "text": "Need Python, FastAPI, Docker. 2+ years experience. Bengaluru.",
            "skills": ["Python", "FastAPI", "Docker"],
            "min_years": 2,
            "location": "Bengaluru",
        },
        {
            "link": "https://jobs.alumnx.com/2",
            "title": "Unrelated Chef Role",
            "text": "Cooking and kitchen management. 10+ years. Mumbai.",
            "skills": ["Cooking", "Inventory"],
            "min_years": 10,
            "location": "Mumbai",
        },
    ]
    clean = "Backend developer with 3 years experience in Python and FastAPI in Bengaluru."
    ranked = jobs.rank_jobs(profile, clean, job_list)
    assert len(ranked) == 1
    assert ranked[0]["link"] == "https://jobs.alumnx.com/1"
    assert ranked[0]["gates"] == {"experience": "pass", "location": "pass"}
    assert ranked[0]["matched_skills"] == ["Python", "FastAPI"]
    assert ranked[0]["missing_skills"] == ["Docker"]

    # Fake client returns one valid quote and one hallucinated quote
    fake_client = NS(models=NS(generate_content=lambda **kw: NS(
        text=json.dumps([{
            "link": "https://jobs.alumnx.com/1",
            "reason": "Strong Python and FastAPI match.",
            "resume_quote": "Python and FastAPI",
            "job_quote": "FAKE QUOTE NOT IN JOB",
        }]),
        usage_metadata=NS(prompt_token_count=50, candidates_token_count=20, thoughts_token_count=0),
    )))
    explained, rec = jobs.explain_matches(fake_client, clean, profile, ranked)
    assert explained[0]["resume_quote"] == "Python and FastAPI"
    assert explained[0]["job_quote"] == ""
    assert rec.stage == "explain"


def test_resume_upload_api_redacts_and_matches(tmp_path):
    seen_prompts = []

    def generate(**kw):
        seen_prompts.append(str(kw.get("contents", "")))
        if len(seen_prompts) == 1:
            payload = {"skills": ["Python", "FastAPI"], "years": 3, "location": "Remote", "target_roles": ["AI Engineer"]}
        else:
            payload = [{
                "link": "https://jobs.alumnx.com/ai-1",
                "reason": "Matches Python and FastAPI.",
                "resume_quote": "Python and FastAPI",
                "job_quote": "Python, FastAPI",
            }]
        return NS(
            text=json.dumps(payload),
            usage_metadata=NS(prompt_token_count=80, candidates_token_count=25, thoughts_token_count=0),
        )

    async def fake_mcp(tool: str, text: str):
        seen_prompts.append(text)
        return {
            "structured": {
                "jobs": [{
                    "link": "https://jobs.alumnx.com/ai-1",
                    "title": "AI Engineer",
                    "text": "Looking for Python, FastAPI, LangGraph. Remote.",
                    "skills": ["Python", "FastAPI", "LangGraph"],
                    "location": "Remote",
                }]
            },
            "text": [],
        }

    app = create_app(
        db_url=f"sqlite:///{tmp_path / 'jobs.db'}",
        gemini_client=NS(models=NS(generate_content=generate)),
        mcp_search_fn=fake_mcp,
    )
    c = TestClient(app)
    c.post("/auth/login", json={"name": "Ravi", "passcode": "pass123"})
    conv = c.post("/conversations", json={}).json()["conversation"]

    # Spoofed extension rejected
    bad = c.post(
        f"/conversations/{conv['id']}/resume",
        files={"file": ("fake.pdf", b"not-a-pdf", "application/pdf")},
    )
    assert bad.status_code == 400

    # Valid DOCX with PII
    resume_bytes = _make_docx(
        "Ravi Kumar | ravi.kumar@example.com | +91 98765 43210 | github.com/ravik\n"
        "3 years building APIs with Python and FastAPI."
    )
    res = c.post(
        f"/conversations/{conv['id']}/resume",
        files={"file": ("ravi_resume.docx", resume_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data["jobs"]) == 1
    assert data["jobs"][0]["title"] == "AI Engineer"
    assert data["jobs"][0]["link"] == "https://jobs.alumnx.com/ai-1"
    assert data["conversation_totals"]["input_tokens"] > 0

    # Verify raw PII never reached Gemini or MCP
    joined = "\n".join(seen_prompts)
    assert "ravi.kumar@example.com" not in joined
    assert "98765" not in joined
    assert "github.com/ravik" not in joined
