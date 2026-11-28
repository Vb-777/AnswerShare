"""A held-out answer generator, written after the rule extractor was finished and never used to tune it.

It uses formats the main simulator does not: markdown tables, '###' headings, 'Founded: 2017' style
facts, 'I'd skip X' negatives, bare domains without https://, angle-bracket links, and brands named in
parentheses. Its job is to show how the extractor does on phrasing it was not built against, so the
README can report that number honestly instead of only the in-distribution score.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from answershare.world import BRANDS, BY_NAME, CITIES, SimAnswer, TruthClaim, TruthMention  # noqa: E402


def _fact(r, b, attr):
    tv = getattr(b.facts, attr)
    if tv is None:
        return r.choice(CITIES), None
    if r.random() < 0.75:
        return tv, True
    if attr == "founded":
        return tv + r.choice([-2, 1, 3]), False
    if attr == "starting_price_usd":
        return r.choice([p for p in (3, 5, 9, 11, 14) if p != tv]), False
    if attr == "hq":
        return r.choice([c for c in CITIES if c != tv]), False
    return (not tv), False


def heldout(seed: int) -> SimAnswer:
    r = random.Random(seed)
    names = r.sample([b.name for b in BRANDS], k=r.choice([3, 4]))
    ans = SimAnswer(text="")
    fmt = r.choice(["table", "headings", "inline"])
    parts = [r.choice(["Good question. My shortlist:", "Based on reviews and pricing pages, I'd look at these:"])]
    rank = 0
    table: list[str] = []
    after: list[str] = []
    if fmt == "table":
        table.append("| Tool | Price | Free plan |\n|---|---|---|")
    for i, n in enumerate(names):
        b = BY_NAME[n]
        rank += 1
        ans.mentions.append(TruthMention(n, rank))
        price, pt = _fact(r, b, "starting_price_usd")
        free, ft = _fact(r, b, "free_plan")
        ans.claims += [TruthClaim(n, "starting_price_usd", str(price), pt), TruthClaim(n, "free_plan", str(free), ft)]
        if fmt == "table":
            table.append(f"| {n} | ${price}/user/mo | {'Yes' if free else 'No'} |")
        elif fmt == "headings":
            yr, yt = _fact(r, b, "founded")
            ans.claims.append(TruthClaim(n, "founded", str(yr), yt))
            parts.append(f"### {i + 1}. {n}\n- Founded: {yr}\n- Pricing: from ${price} per seat monthly\n- Free plan: {'yes' if free else 'no'}")
        else:
            parts.append(f"For {r.choice(['agencies', 'remote teams'])}, {n} costs ${price} per seat each month"
                         f" and {'includes' if free else 'lacks'} a free plan.")
        if r.random() < 0.5:
            dom = b.domains[0]
            sink = after if fmt == "table" else parts
            if r.random() < 0.5:
                sink.append(f"More at {dom}/pricing")
                ans.citations.append((f"{dom}/pricing", n))
            else:
                u = f"https://{dom}/features"
                sink.append(f"<{u}>")
                ans.citations.append((u, n))
    if table:                     # a markdown table is one block: rows on consecutive lines
        parts.append("\n".join(table))
        parts += after
    rest = [b.name for b in BRANDS if b.name not in names]
    if rest and r.random() < 0.5:
        n = r.choice(rest)
        rank += 1
        ans.mentions.append(TruthMention(n, rank, negative=True))
        parts.append(f"I'd skip {n} for now; its mobile app is weak.")
    ans.text = "\n\n".join(parts)
    return ans
