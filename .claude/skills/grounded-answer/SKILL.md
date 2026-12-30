---
name: grounded-answer
description: Use when changing the answering prompt, knowledge base or refusal behaviour.
---
1. Edit backend/app/system_prompt.md, app/agent.py, app/retrieval.py or data/knowledge_base.md.
2. Keep the code guards and the fixed UNKNOWN reply.
3. Run pytest, then eval/questions.jsonl against the real model.
4. A change ships only if no refusal case started answering.
