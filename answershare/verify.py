"""Factual claims about brands: find them in an answer, attach them to the right brand, and check each
against the brand's fact sheet (supported, contradicted, or unverifiable when the sheet has no value)."""
from __future__ import annotations

import re

from .schemas import BrandProfile, Claim

URL_RE = re.compile(r"https?://[^\s\)\]>\"']+")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z*\[(\d])")
PRONOUN_START = re.compile(r"^(It|Its|It's|Paid plans|Pricing|Plans)\b")

PATTERNS = {
    "founded": [r"[Ff]ounded(?: in|:)?\s*(\d{4})", r"around since (\d{4})", r"[Ll]aunched(?: in|:)?\s*(\d{4})", r"since (\d{4})"],
    "starting_price_usd": [r"(?:start|starts|begin|begins)\s+at\s+\$(\d+(?:\.\d+)?)", r"from \$(\d+(?:\.\d+)?)",
                           r"\$(\d+(?:\.\d+)?)\s*(?:/|per|a|each)\s*(?:user|seat|member)"],
    "hq": [r"(?:based|headquartered) in ([A-Z][a-zA-Z]+)", r"\bHQ\b\s*[:\-\u2014]\s*([A-Z][a-zA-Z]+)"],
    "free_plan": [r"(no free plan|does not offer a free|doesn't offer a free|no free tier|lacks a free|without a free|"
                  r"[Ff]ree (?:plan|tier)\s*:\s*no\b)",
                  r"(free plan|free-forever|free tier|free forever|[Ff]ree (?:plan|tier)\s*:\s*yes\b)"],
    "key_feature": [r"known for (?:its )?([a-zA-Z ]+?)[.,]", r"stands out for (?:its )?([a-zA-Z ]+?)[.,]"],
}


def _brand_patterns(brands: list[BrandProfile]):
    out = []
    for b in brands:
        forms = sorted({b.name, *b.aliases}, key=len, reverse=True)
        alt = "|".join(re.escape(f) for f in forms)
        out.append((b, re.compile(rf"(?<![\w.-])(?:{alt})(?:'s)?(?![\w-])", 0 if b.ambiguous else re.IGNORECASE)))
    return out


def _parse(attr: str, sent: str):
    for i, p in enumerate(PATTERNS[attr]):
        m = re.search(p, sent)
        if m:
            if attr == "free_plan":
                return "False" if i == 0 else "True"
            return m.group(1).strip()
    return None


def check(b: BrandProfile, attr: str, stated: str) -> tuple[str, str | None]:
    exp = getattr(b.facts, attr)
    if exp is None:
        return "unverifiable", None
    if attr == "founded":
        ok = int(stated) == int(exp)
    elif attr == "starting_price_usd":
        ok = abs(float(stated) - float(exp)) < 1e-6
    elif attr == "free_plan":
        ok = (stated == "True") == bool(exp)
    elif attr == "hq":
        ok = stated.lower() == str(exp).lower()
    else:
        ok = str(exp).lower() in stated.lower() or stated.lower() in str(exp).lower()
    return ("supported" if ok else "contradicted"), str(exp)


TABLE_COLS = {"starting_price_usd": ("price", "cost", "pricing"), "free_plan": ("free",), "founded": ("founded", "launched"),
              "hq": ("hq", "headquarters", "based")}


def _table_claims(para: str, pats) -> list[tuple[BrandProfile, str, str]]:
    """Markdown tables: map header cells to attributes, the first cell of each row to a brand."""
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in para.splitlines() if ln.strip().startswith("|")]
    if len(rows) < 3:
        return []
    head = [h.lower() for h in rows[0]]
    cols = {i: a for i, h in enumerate(head) for a, kws in TABLE_COLS.items() if any(k in h for k in kws)}
    out = []
    for row in rows[2:]:
        b = next((b for b, p in pats if row and p.search(row[0])), None)
        if b is None:
            continue
        for i, attr in cols.items():
            if i >= len(row):
                continue
            cell = row[i]
            if attr == "free_plan":
                v = {"yes": "True", "no": "False"}.get(cell.lower().strip(" ✓✗"))
            elif attr == "starting_price_usd":
                m = re.search(r"\$(\d+(?:\.\d+)?)", cell)
                v = m.group(1) if m else None
            elif attr == "founded":
                m = re.search(r"\d{4}", cell)
                v = m.group(0) if m else None
            else:
                v = cell or None
            if v is not None:
                out.append((b, attr, v))
    return out


def extract_claims(text: str, brands: list[BrandProfile], resolve_pronouns: bool = True) -> list[Claim]:
    pats = _brand_patterns(brands)
    claims: list[Claim] = []
    clean = URL_RE.sub("", text)
    for para in re.split(r"\n\s*\n|\n(?=\d+\.\s)", clean):
        if resolve_pronouns:
            for b, attr, v in _table_claims(para, pats):
                status, exp = check(b, attr, v)
                claims.append(Claim(brand=b.name, attribute=attr, stated=v, status=status, expected=exp, sentence="(table row)"))
            if para.lstrip().startswith("|"):
                continue
        current: BrandProfile | None = None
        units = [u for ln in para.strip().splitlines() for u in SENT_SPLIT.split(ln.strip())] if resolve_pronouns \
            else SENT_SPLIT.split(para.strip())
        for sent in units:
            named = None
            for b, p in pats:
                m = p.search(sent)
                if m and not re.search(r"\b[Uu]nlike\s*$", sent[:m.start()]):
                    if named is None or m.start() < named[1]:
                        named = (b, m.start())
            if named:
                target = current = named[0]
            elif resolve_pronouns and current is not None:
                target = current       # same paragraph or list item, no other brand named: it is about `current`
            else:
                continue
            for attr in PATTERNS:
                v = _parse(attr, sent)
                if v is None:
                    continue
                status, exp = check(target, attr, v)
                claims.append(Claim(brand=target.name, attribute=attr, stated=v, status=status, expected=exp, sentence=sent[:200]))
    return claims
