"""Second held-out set, written after the fixes prompted by heldout.py. Run once and reported as-is;
the extractor was not changed in response to it (see docs/NOTES.md)."""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from answershare.world import BRANDS, BY_NAME, SimAnswer, TruthClaim, TruthMention  # noqa: E402


def heldout2(seed: int) -> SimAnswer:
    r = random.Random(seed)
    names = r.sample([b.name for b in BRANDS], k=3)
    ans = SimAnswer(text="")
    parts = [r.choice(["Quick take:", "Here's how I'd think about it."])]
    for i, n in enumerate(names):
        b = BY_NAME[n]
        ans.mentions.append(TruthMention(n, i + 1))
        sents = []
        style = r.choice(["link", "plain", "domain"])
        if style == "link":
            u = f"https://{b.domains[0]}"
            head = f"[{n}]({u}) works well here."
            ans.citations.append((u, n))
        elif style == "domain":
            head = f"{b.domains[0]} is worth a look."
        else:
            head = f"{n} is a reasonable pick."
        f = b.facts
        k = r.choice(["price", "free", "since", "hq", "none"])
        if k == "price":
            p = f.starting_price_usd if r.random() < 0.75 else f.starting_price_usd + 3
            sents.append(f"Pricing starts around ${p:g} per user.")
            ans.claims.append(TruthClaim(n, "starting_price_usd", str(p), p == f.starting_price_usd))
        elif k == "free":
            v = f.free_plan if r.random() < 0.75 else (not f.free_plan)
            sents.append("It's free for up to 5 users." if v else "No free option, though.")
            ans.claims.append(TruthClaim(n, "free_plan", str(v), v == f.free_plan))
        elif k == "since":
            y = f.founded if r.random() < 0.75 else f.founded - 2
            sents.append(f"It has been on the market since {y}.")
            ans.claims.append(TruthClaim(n, "founded", str(y), y == f.founded))
        elif k == "hq" and f.hq:
            c = f.hq if r.random() < 0.75 else "Dublin"
            sents.append(f"It's a {c}-based company.")
            ans.claims.append(TruthClaim(n, "hq", c, c == f.hq))
        parts.append(" ".join([head, *sents]))
    others = [b.name for b in BRANDS if b.name not in names]
    if r.random() < 0.5:
        o = r.choice(others)
        ans.mentions.append(TruthMention(o, len(names) + 1, negative=True))
        parts.append(r.choice([f"{o} is not a great fit here.", f"Avoid {o} if you need Gantt charts."]))
    elif r.random() < 0.5:
        o = r.choice(others)
        ans.mentions.append(TruthMention(o, len(names) + 1))
        parts.append(f"Compared with {o}, all three are cheaper.")
    ans.text = "\n\n".join(parts)
    return ans
