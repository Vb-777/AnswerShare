"""Turning an answer into mentions, citations and claims.

NaiveExtractor  - the baseline: substring search for each brand name, URLs by regex, and a citation
                  belongs to a brand if its domain contains the brand's name.
RuleExtractor   - the candidate: URLs removed before looking for brands, word boundaries, aliases and
                  possessives, context rules for brands whose name is an ordinary word, negative-mention
                  cues, footnote sources, domain ownership by suffix match, and pronoun claims attached
                  to the brand the list item is about.
LLMExtractor    - Gemini structured output for live runs, validated by pydantic, with one repair try
                  and a fall back to RuleExtractor (marked low-confidence). Needs GEMINI_API_KEY.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

from .schemas import BrandProfile, Citation, Extraction, Mention
from .verify import extract_claims

URL_RE = re.compile(r"https?://[^\s\)\]>\"']+")
NEG_RE = re.compile(r"(?:\bunlike|\binstead of|\bavoid|\brather than|\bexcept|\bskip|\bsteer clear of|"
                    r"\bwouldn't recommend|\bwould not recommend|\bnot recommended:?)\s*$", re.IGNORECASE)
BARE_RE = re.compile(r"(?<![@\w./-])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|io|app|co|org|net|ai|in|example))"
                     r"(/[^\s)>\]]*)?", re.IGNORECASE)
CITE_CUE = re.compile(r"(?:\bat|\bsee|\bvisit|\bsource:?|\bsources:?|\bfrom|\bvia)\s*$", re.IGNORECASE)
DETERMINERS = {"their", "your", "our", "in", "a", "the", "its", "his", "her", "my", "full", "long", "new"}


def domain_of(url: str) -> str:
    if "://" not in url:
        url = "https://" + url
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def owner_of(domain: str, brands: list[BrandProfile]) -> str | None:
    for b in brands:
        for d in b.domains:
            if domain == d or domain.endswith("." + d):
                return b.name
    return None


def urls_in(text: str, bare: bool = False) -> list[str]:
    """Links with a scheme; with bare=True also scheme-less domains that are clearly cited
    ('more at kanba.app/pricing'), but not a brand written as its domain ('Plannery.io is fast')."""
    found = []
    for m in URL_RE.finditer(text):
        found.append((m.start(), m.group(0).rstrip(".,;:!?")))
    if bare:
        masked = URL_RE.sub(lambda m: " " * len(m.group(0)), text)
        for m in BARE_RE.finditer(masked):
            if m.group(2) or CITE_CUE.search(masked[max(0, m.start() - 12):m.start()]):
                found.append((m.start(), m.group(0).rstrip(".,;:!?")))
    out = []
    for _, u in sorted(found):
        if u not in out:
            out.append(u)
    return out


class NaiveExtractor:
    name = "naive"

    def __init__(self, brands: list[BrandProfile]):
        self.brands = brands

    def __call__(self, text: str, question_id: str = "", provider: str = "") -> Extraction:
        low = text.lower()
        found = []
        for b in self.brands:
            i = low.find(b.name.lower())
            if i >= 0:
                found.append((i, b.name))
        mentions = [Mention(brand=n, rank=k + 1) for k, (_, n) in enumerate(sorted(found))]
        cits = []
        for u in urls_in(text):
            d = domain_of(u)
            own = next((b.name for b in self.brands if b.name.lower() in d), None)
            cits.append(Citation(url=u, domain=d, owner=own))
        claims = extract_claims(text, self.brands, resolve_pronouns=False)
        return Extraction(question_id=question_id, provider=provider, mentions=mentions, citations=cits, claims=claims)


class RuleExtractor:
    name = "rules"

    def __init__(self, brands: list[BrandProfile]):
        self.brands = brands
        self.pats: list[tuple[BrandProfile, re.Pattern]] = []
        for b in brands:
            forms = sorted({b.name, *b.aliases}, key=len, reverse=True)
            alt = "|".join(re.escape(f) for f in forms)
            flags = 0 if b.ambiguous else re.IGNORECASE
            self.pats.append((b, re.compile(rf"(?<![\w.-])(?:{alt})(?:'s)?(?![\w-])", flags)))

    def _is_brand_use(self, b: BrandProfile, text: str, m: re.Match) -> bool:
        if not b.ambiguous:
            return True
        prev = re.search(r"([A-Za-z]+)\s+$", text[max(0, m.start() - 20):m.start()])   # the word right before it
        return not (prev and prev.group(1).lower() in DETERMINERS)

    def __call__(self, text: str, question_id: str = "", provider: str = "") -> Extraction:
        clean = URL_RE.sub(lambda m: " " * len(m.group(0)), text)        # keep offsets, drop URL text
        first: dict[str, tuple[int, bool]] = {}
        for b, pat in self.pats:
            for m in pat.finditer(clean):
                if not self._is_brand_use(b, clean, m):
                    continue
                neg = bool(NEG_RE.search(clean[max(0, m.start() - 30):m.start()]))
                if b.name not in first:
                    first[b.name] = (m.start(), neg)
                elif not neg and first[b.name][1]:
                    first[b.name] = (first[b.name][0], False)   # recommended elsewhere: not a negative mention
        order = sorted(first.items(), key=lambda kv: kv[1][0])
        mentions = [Mention(brand=n, rank=k + 1, negative=neg) for k, (n, (_, neg)) in enumerate(order)]
        cits = [Citation(url=u, domain=domain_of(u), owner=owner_of(domain_of(u), self.brands)) for u in urls_in(text, bare=True)]
        claims = extract_claims(text, self.brands, resolve_pronouns=True)
        return Extraction(question_id=question_id, provider=provider, mentions=mentions, citations=cits, claims=claims)


LLM_PROMPT = """Read the assistant answer below and list every product brand from this list that it mentions:
{brands}
Return JSON only: {{"mentions": [{{"brand": "<exact name from the list>", "rank": <1 = first named>, "negative": <true if the
answer advises against it or contrasts it unfavourably>}}]}}. Ignore ordinary words that happen to match a brand name.

ANSWER:
{text}"""


class LLMExtractor:
    """Mentions from Gemini; citations and claims stay rule-based (they are exact-match problems)."""
    name = "llm"

    def __init__(self, brands: list[BrandProfile], model: str = "gemini-2.5-flash"):
        import os

        from google import genai
        self.brands, self.model = brands, model
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.fallback = RuleExtractor(brands)

    def __call__(self, text: str, question_id: str = "", provider: str = "") -> Extraction:
        from google.genai import types
        base = self.fallback(text, question_id, provider)
        names = {b.name for b in self.brands}
        prompt = LLM_PROMPT.format(brands=", ".join(sorted(names)), text=text)
        for _attempt in range(2):
            try:
                r = self.client.models.generate_content(model=self.model, contents=prompt, config=types.GenerateContentConfig(
                    temperature=0, response_mime_type="application/json"))
                data = json.loads(r.text)
                ms = [Mention(**m) for m in data["mentions"] if m.get("brand") in names]
                base.mentions = sorted(ms, key=lambda m: m.rank)
                return base
            except Exception:  # noqa: BLE001 - invalid JSON or schema: one repair try, then fall back
                prompt += "\n\nYour previous reply was not valid JSON for that schema. Reply with the JSON object only."
        base.low_confidence = True
        return base
