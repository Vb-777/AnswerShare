"""Buyer questions for an audit: five intents, filled from the request, deduplicated.

Templates (not an LLM) on purpose: the question set must be identical across repeated runs and across
assistants, or run-to-run differences would mix question changes with answer changes."""
from __future__ import annotations

import hashlib

from .schemas import AuditRequest, Question

TEMPLATES = {
    "best_of": ["What is the best {category} for {audience}?", "Which {category} would you recommend for {audience} in 2026?",
                "Top {category} options for {audience}?", "What {category} do most {audience} use?"],
    "comparison": ["{brand} vs {comp}: which is better for {audience}?", "Should {audience} pick {brand} or {comp}?",
                   "How does {brand} compare with {comp}?"],
    "use_case": ["Which {category} is best for managing client projects?", "Which {category} works best for remote teams?",
                 "What {category} has the best timeline or Gantt view?", "Which {category} is easiest to set up for a small team?"],
    "alternatives": ["What are good alternatives to {comp}?", "What should I use instead of {comp} for {audience}?",
                     "Alternatives to {brand}?"],
    "pricing": ["What is the cheapest good {category} for {audience}?", "Which {category} has a good free plan?",
                "Is {brand} worth paying for?"],
}


def plan(req: AuditRequest) -> list[Question]:
    comps = [c.name for c in req.competitors] or ["the market leader"]
    out, seen = [], set()
    for intent, temps in TEMPLATES.items():
        k = 0
        for i, t in enumerate(temps):
            if k >= req.questions_per_intent:
                break
            text = t.format(category=req.category, audience=req.audience, brand=req.brand.name, comp=comps[i % len(comps)])
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            qid = f"{intent}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"
            out.append(Question(id=qid, intent=intent, text=text))
            k += 1
    return out
