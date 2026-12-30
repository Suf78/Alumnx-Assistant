---
name: job-match
description: Use when changing resume parsing, job search or ranking.
---
1. Redact before any model call.
2. Search only via jobs_mcp.search_jobs; log the tool input schema once, never the URL.
3. Gates first (experience, location: pass/fail/unknown), then score.
4. Every quoted piece of evidence must be a substring of its source.
5. Compare top 3 on five made-up resumes before and after; note the result.
