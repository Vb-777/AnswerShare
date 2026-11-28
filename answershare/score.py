"""Answer share, mention rate, average rank and citation share per brand."""
from __future__ import annotations

from .schemas import BrandProfile, BrandScore, Extraction


def score(extractions: list[Extraction], brands: list[BrandProfile]) -> list[BrandScore]:
    n = len(extractions)
    weight = {b.name: 0.0 for b in brands}
    count = {b.name: 0 for b in brands}
    ranks: dict[str, list[int]] = {b.name: [] for b in brands}
    cites = {b.name: 0 for b in brands}
    total_cites = 0
    for e in extractions:
        pos = [m for m in e.mentions if not m.negative]
        for k, m in enumerate(pos, start=1):        # rank among recommended brands only
            weight[m.brand] += 1.0 / k
            count[m.brand] += 1
            ranks[m.brand].append(k)
        for c in e.citations:
            total_cites += 1
            if c.owner in cites:
                cites[c.owner] += 1
    tw = sum(weight.values()) or 1.0
    return [BrandScore(brand=b.name, answer_share=round(weight[b.name] / tw, 4),
                       mention_rate=round(count[b.name] / n, 4) if n else 0.0,
                       avg_rank=round(sum(ranks[b.name]) / len(ranks[b.name]), 3) if ranks[b.name] else None,
                       citation_share=round(cites[b.name] / total_cites, 4) if total_cites else 0.0)
            for b in brands]
