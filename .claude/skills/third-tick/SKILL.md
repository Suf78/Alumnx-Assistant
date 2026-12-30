---
name: third-tick
description: Use when changing a date, fee or contact fact, or the correction flow.
---
1. Change the value in both data/facts.yaml and data/knowledge_base.md.
2. Set expires_at for time-bound facts.
3. Run pytest (it checks every value is in the knowledge base).
4. Run ledger.scan, review drafts, approve by hand. Never auto-approve.
