"""Layers 3 & 4: resume validation, local parsing, redaction, profile extraction, gates, and job ranking."""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from typing import Any

import docx
from google.genai import types
from pypdf import PdfReader

from . import cost
from .redact import redact
from .retrieval import _cosine

MAX_RESUME_BYTES = 2 * 1024 * 1024
MIN_MATCH_SCORE = 0.20
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")


class ResumeValidationError(ValueError):
    pass


def extract_resume_text(data: bytes) -> str:
    """Validate PDF/DOCX by content (not extension) and extract text in memory."""
    if not data:
        raise ResumeValidationError("Uploaded file is empty.")
    if len(data) > MAX_RESUME_BYTES:
        raise ResumeValidationError("File exceeds the 2 MB limit.")

    if data.startswith(b"%PDF-"):
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        except Exception as exc:
            raise ResumeValidationError("Could not read PDF file.") from exc
        if not text:
            raise ResumeValidationError("Could not extract text from PDF (scanned PDFs are not supported).")
        return text

    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ResumeValidationError("Only PDF and DOCX files are supported.")
            document = docx.Document(io.BytesIO(data))
            parts = [p.text for p in document.paragraphs if p.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells if c.text.strip()))
            text = "\n".join(parts).strip()
        except ResumeValidationError:
            raise
        except zipfile.BadZipFile as exc:
            raise ResumeValidationError("Only PDF and DOCX files are supported.") from exc
        except Exception as exc:
            raise ResumeValidationError("Could not read DOCX file.") from exc
        if not text:
            raise ResumeValidationError("Uploaded DOCX has no readable text.")
        return text

    raise ResumeValidationError("Only PDF and DOCX files are supported.")


def _parse_json(raw: str, default: Any):
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    try:
        return json.loads(text)
    except Exception:
        return default


def extract_profile(client, clean_text: str) -> tuple[dict, cost.Receipt]:
    """Extract structured {skills, years, location, target_roles} from redacted resume text."""
    prompt = (
        "Extract a JSON object from this redacted resume text with keys: "
        '"skills" (list of strings), "years" (number or null for total years of experience), '
        '"location" (string or null), "target_roles" (list of up to 3 role strings).\n\n'
        f"Resume:\n{clean_text[:12000]}"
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
    rec = cost.receipt("profile", MODEL, res.usage_metadata)
    parsed = _parse_json(res.text, {})
    if not isinstance(parsed, dict):
        parsed = {}
    profile = {
        "skills": [str(s).strip() for s in (parsed.get("skills") or []) if str(s).strip()],
        "years": float(parsed["years"]) if isinstance(parsed.get("years"), (int, float)) else None,
        "location": str(parsed["location"]).strip() if parsed.get("location") else None,
        "target_roles": [str(r).strip() for r in (parsed.get("target_roles") or []) if str(r).strip()][:3],
    }
    return profile, rec


def _normalize_job(item: dict) -> dict | None:
    link = str(item.get("link") or item.get("url") or item.get("apply_url") or "").strip()
    title = str(item.get("title") or item.get("role") or item.get("name") or "").strip()
    if not link or not title:
        return None
    text = str(item.get("text") or item.get("description") or item.get("summary") or "").strip()
    if not text:
        text = " ".join(str(v) for v in item.values() if isinstance(v, (str, int, float)))
    skills = item.get("skills") or item.get("required_skills") or []
    if isinstance(skills, str):
        skills = [s.strip() for s in skills.split(",") if s.strip()]
    return {
        "link": link,
        "title": title,
        "text": text,
        "skills": [str(s).strip() for s in skills if str(s).strip()],
        "min_years": item["min_years"] if item.get("min_years") is not None else item.get("experience_years"),
        "location": str(item.get("location") or "").strip(),
    }


def parse_mcp_jobs(raw: dict) -> list[dict]:
    """Normalize structured or text MCP tool responses into deduplicated job dicts."""
    candidates: list[dict] = []
    structured = raw.get("structured")
    if isinstance(structured, dict):
        for key in ("jobs", "results", "items", "data"):
            if isinstance(structured.get(key), list):
                candidates.extend(x for x in structured[key] if isinstance(x, dict))
                break
        else:
            if "title" in structured or "link" in structured or "url" in structured:
                candidates.append(structured)
    elif isinstance(structured, list):
        candidates.extend(x for x in structured if isinstance(x, dict))

    for t in raw.get("text") or []:
        parsed = _parse_json(t, None)
        if isinstance(parsed, list):
            candidates.extend(x for x in parsed if isinstance(x, dict))
        elif isinstance(parsed, dict):
            for key in ("jobs", "results", "items", "data"):
                if isinstance(parsed.get(key), list):
                    candidates.extend(x for x in parsed[key] if isinstance(x, dict))
                    break
            else:
                candidates.append(parsed)
        elif isinstance(t, str) and "https://" in t:
            # Parse numbered markdown blocks from Alumnx MCP text responses
            blocks = re.split(r"\n(?=\d+\.\s+\*\*)", t.strip())
            for blk in blocks:
                tm = re.search(r"^\d+\.\s+\*\*(.+?)\*\*", blk)
                lm = re.search(r"Apply:\s*(https://\S+)", blk)
                if not (tm and lm):
                    continue
                loc_m = re.search(r"Location:\s*([^|\n]+)", blk)
                exp_m = re.search(r"Experience:\s*([^\n]+)", blk)
                min_yrs = None
                if exp_m:
                    exp_str = exp_m.group(1).strip().lower()
                    if "fresher" in exp_str:
                        min_yrs = 0
                    else:
                        ym = re.search(r"(\d+)", exp_str)
                        if ym:
                            min_yrs = int(ym.group(1))
                candidates.append({
                    "title": tm.group(1).strip(),
                    "link": lm.group(1).strip(),
                    "location": loc_m.group(1).strip() if loc_m else "",
                    "min_years": min_yrs,
                    "text": blk.strip(),
                })

    seen: set[str] = set()
    out: list[dict] = []
    for item in candidates:
        norm = _normalize_job(item)
        if norm and norm["link"] not in seen:
            seen.add(norm["link"])
            out.append(norm)
    return out


def check_gates(profile: dict, job: dict) -> dict[str, str]:
    """Evaluate experience and location gates: pass | fail | unknown."""
    # Experience gate
    min_yrs = job.get("min_years")
    if min_yrs is None:
        m = re.search(r"(\d+)\+?\s*(?:years?|yrs?)", job["text"], re.I)
        min_yrs = float(m.group(1)) if m else None
    else:
        try:
            min_yrs = float(min_yrs)
        except (TypeError, ValueError):
            min_yrs = None

    user_yrs = profile.get("years")
    if min_yrs is None or user_yrs is None:
        exp_gate = "unknown"
    elif user_yrs >= min_yrs:
        exp_gate = "pass"
    else:
        exp_gate = "fail"

    # Location gate
    job_loc = (job.get("location") or "").lower()
    user_loc = (profile.get("location") or "").lower()
    if "remote" in job_loc or "remote" in job["text"].lower():
        loc_gate = "pass"
    elif not job_loc or not user_loc:
        loc_gate = "unknown"
    elif user_loc in job_loc or job_loc in user_loc:
        loc_gate = "pass"
    else:
        loc_gate = "fail"

    return {"experience": exp_gate, "location": loc_gate}


def rank_jobs(
    profile: dict,
    clean_text: str,
    jobs: list[dict],
    *,
    job_vectors: dict[str, list[float]] | None = None,
    resume_vector: list[float] | None = None,
) -> list[dict]:
    """Score jobs using 0.45*skill + 0.35*embedding + 0.20*gates and return top 5 above threshold."""
    user_skills = {s.lower(): s for s in profile.get("skills", [])}
    clean_lower = clean_text.lower()
    ranked: list[dict] = []

    for job in jobs:
        job_lower = (job["title"] + " " + job["text"]).lower()
        req_skills = job.get("skills") or []
        if req_skills:
            matched = [s for s in req_skills if s.lower() in user_skills or s.lower() in clean_lower]
            missing = [s for s in req_skills if s not in matched]
            skill_score = len(matched) / len(req_skills)
        else:
            matched = [orig for low, orig in user_skills.items() if low in job_lower]
            missing = []
            skill_score = min(1.0, len(matched) / max(1, min(5, len(user_skills)))) if user_skills else 0.0

        if resume_vector is not None and job_vectors and job["link"] in job_vectors:
            emb_score = max(0.0, min(1.0, _cosine(resume_vector, job_vectors[job["link"]])))
        else:
            words_u = set(re.findall(r"[a-z0-9]+", clean_lower))
            words_j = set(re.findall(r"[a-z0-9]+", job_lower))
            emb_score = len(words_u & words_j) / max(1, len(words_j))

        gates = check_gates(profile, job)
        gate_vals = [1.0 if g == "pass" else (0.5 if g == "unknown" else 0.0) for g in gates.values()]
        gate_score = sum(gate_vals) / len(gate_vals)

        total_score = round(0.45 * skill_score + 0.35 * emb_score + 0.20 * gate_score, 4)
        if total_score < MIN_MATCH_SCORE:
            continue

        ranked.append({
            "link": job["link"],
            "title": job["title"],
            "text": job["text"],
            "score": total_score,
            "gates": gates,
            "matched_skills": matched,
            "missing_skills": missing,
            "reason": "",
            "resume_quote": "",
            "job_quote": "",
        })

    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked[:5]


def explain_matches(
    client, clean_text: str, profile: dict, top_jobs: list[dict]
) -> tuple[list[dict], cost.Receipt | None]:
    """Generate short match reasons and substring-verified quotes from resume and job text."""
    if not top_jobs:
        return [], None

    brief_jobs = [
        {"link": j["link"], "title": j["title"], "text": j["text"][:1500]}
        for j in top_jobs
    ]
    prompt = (
        "For each job below, return a JSON array of objects with keys: "
        '"link", "reason" (1 concise sentence), "resume_quote" (an exact verbatim substring from the resume), '
        '"job_quote" (an exact verbatim substring from that job text).\n\n'
        f"Profile skills: {profile.get('skills', [])}\n"
        f"Redacted resume:\n{clean_text[:6000]}\n\n"
        f"Jobs:\n{json.dumps(brief_jobs)}"
    )
    res = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            temperature=0.1,
        ),
    )
    rec = cost.receipt("explain", MODEL, res.usage_metadata)
    items = _parse_json(res.text, [])
    by_link = {x["link"]: x for x in items if isinstance(x, dict) and "link" in x}

    for j in top_jobs:
        info = by_link.get(j["link"], {})
        j["reason"] = str(info.get("reason") or "").strip()
        rq = str(info.get("resume_quote") or "").strip()
        jq = str(info.get("job_quote") or "").strip()
        j["resume_quote"] = rq if rq and rq in clean_text else ""
        j["job_quote"] = jq if jq and jq in j["text"] else ""
        j.pop("text", None)

    return top_jobs, rec


def curriculum_week_for_skill(client, skill: str, index) -> tuple[str, cost.Receipt | None]:
    """Identify which Accelerator week covers `skill`, or state that none does."""
    hits = index.search(f"AI FDE Accelerator curriculum week {skill}")
    context = "\n\n".join(c.full for c in hits)
    if client is None:
        return f"Could not check curriculum for {skill}.", None
    prompt = (
        f"Based ONLY on these Alumnx knowledge base sections, state in one brief sentence "
        f"which AI FDE Accelerator week covers '{skill}'. If none of the sections mention it, "
        f"reply exactly: 'No Accelerator week covers {skill}.'\n\n{context}"
    )
    res = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            temperature=0.0,
        ),
    )
    rec = cost.receipt("whatif", MODEL, res.usage_metadata)
    return (res.text or f"No Accelerator week covers {skill}.").strip(), rec


_TRACKED_SKILLS = [
    "Python", "FastAPI", "React", "TypeScript", "SQL", "Postgres", "Docker",
    "Kubernetes", "LangGraph", "RAG", "MCP", "PyTorch", "TensorFlow", "AWS",
    "GCP", "Azure", "Next.js", "GraphQL", "Redis", "Kafka", "Terraform", "Rust", "Go",
]


def demand_mirror_gaps(cached_jobs: list[dict], kb_text: str) -> list[dict]:
    """Find skills requested by cached jobs that are absent from the knowledge base."""
    kb_low = kb_text.lower()
    counts: dict[str, int] = {}
    for job in cached_jobs:
        j_low = (job.get("title", "") + " " + job.get("text", "")).lower()
        for skill in _TRACKED_SKILLS:
            if re.search(rf"\b{re.escape(skill.lower())}\b", j_low) and skill.lower() not in kb_low:
                counts[skill] = counts.get(skill, 0) + 1
    return [
        {"skill": k, "job_count": v}
        for k, v in sorted(counts.items(), key=lambda x: x[1], reverse=True)
    ]
