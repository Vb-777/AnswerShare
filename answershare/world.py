"""An offline stand-in for AI assistants, with ground truth.

A fictional project-management-software market. For each question the simulator writes an answer the
way assistants do (numbered lists, prose, comparisons, links, footnotes) and records exactly which brands
it named, in what order, which URLs it cited and whose they are, and which factual claims it made and
whether they were true. Answers vary with the run seed, the way sampled LLM output varies, so repeated
runs can be measured.

The text deliberately contains the traps real answers contain:
- a brand whose name is an ordinary word ("Stride": "take it in stride", "hit your stride")
- a brand name that is a prefix of a common term ("Kanba" vs "Kanban board")
- possessives, lower case, spacing variants ("Task Nest"), domain-style names ("Plannery.io")
- negative mentions ("unlike Kanba, ...")
- claims made through a pronoun in the next sentence ("It also has a free plan.")
- review sites whose domain contains a brand name but are not owned by it ("plannery-review.example")
- footnote citations ("[2]") resolved in a sources list at the end
- hallucinated facts (wrong founding year, wrong price, wrong HQ, wrong free-plan status)

The fictional brands are invented; no real company's facts are simulated.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .schemas import BrandProfile, FactSheet

BRANDS: list[BrandProfile] = [
    BrandProfile(name="Plannery", aliases=["Plannery.io"], domains=["plannery.io"],
                 facts=FactSheet(founded=2017, hq="Pune", starting_price_usd=6, free_plan=True, key_feature="timeline view")),
    BrandProfile(name="TaskNest", aliases=["Task Nest"], domains=["tasknest.com"],
                 facts=FactSheet(founded=2014, hq="Austin", starting_price_usd=8, free_plan=True, key_feature="client portals")),
    BrandProfile(name="Kanba", aliases=[], domains=["kanba.app"],
                 facts=FactSheet(founded=2019, hq="Berlin", starting_price_usd=5, free_plan=False, key_feature="automations")),
    BrandProfile(name="Stride", aliases=["Stride HQ"], domains=["stridehq.com"], ambiguous=True,
                 facts=FactSheet(founded=2012, hq="Toronto", starting_price_usd=10, free_plan=False, key_feature="resource planning")),
    BrandProfile(name="Orbitly", aliases=[], domains=["orbitly.co"],
                 facts=FactSheet(founded=2020, hq="Bengaluru", starting_price_usd=4, free_plan=True, key_feature="AI summaries")),
    BrandProfile(name="Workloop", aliases=["WorkLoop"], domains=["workloop.io"],
                 facts=FactSheet(founded=2016, hq=None, starting_price_usd=7, free_plan=True, key_feature="time tracking")),
]
BY_NAME = {b.name: b for b in BRANDS}
THIRD_PARTY = ["stackreviews.example", "pmweekly.example", "www.reddit.com", "en.wikipedia.org", "plannery-review.example"]
CITIES = ["Pune", "Austin", "Berlin", "Toronto", "Bengaluru", "London", "Dublin", "Lisbon"]
FEATURES = ["timeline view", "client portals", "automations", "resource planning", "AI summaries", "time tracking", "Gantt charts"]


@dataclass
class TruthMention:
    brand: str
    rank: int
    negative: bool = False


@dataclass
class TruthClaim:
    brand: str
    attribute: str
    stated: str
    true: bool | None        # None: the fact sheet has no value, so it is unverifiable


@dataclass
class SimAnswer:
    text: str
    mentions: list[TruthMention] = field(default_factory=list)
    citations: list[tuple[str, str | None]] = field(default_factory=list)   # (url, owner brand or None)
    claims: list[TruthClaim] = field(default_factory=list)


def _surface(r: random.Random, b: BrandProfile) -> str:
    """How an answer spells the brand this time."""
    forms = [b.name] * 6 + b.aliases * 2 + [b.name.lower()] + [b.name + "'s"]
    if b.name == "Stride":
        forms = ["Stride", "Stride", "Stride HQ", "Stride's"]
    return r.choice(forms)


def _claim(r: random.Random, b: BrandProfile, attr: str, p_true: float, pron: bool) -> tuple[str, TruthClaim]:
    f = b.facts
    true_val = getattr(f, attr)
    subj = "It" if pron else None
    if true_val is None:
        val = r.choice(CITIES) if attr == "hq" else true_val
        tc = TruthClaim(b.name, attr, str(val), None)
    elif r.random() < p_true:
        val, tc = true_val, TruthClaim(b.name, attr, str(true_val), True)
    else:
        if attr == "founded":
            val = true_val + r.choice([-3, -2, -1, 1, 2])
        elif attr == "starting_price_usd":
            val = r.choice([p for p in (3, 4, 5, 6, 7, 8, 9, 10, 12, 15) if p != true_val])
        elif attr == "hq":
            val = r.choice([c for c in CITIES if c != true_val])
        elif attr == "free_plan":
            val = not true_val
        else:
            val = r.choice([x for x in FEATURES if x != true_val])
        tc = TruthClaim(b.name, attr, str(val), False)
    name = subj or b.name
    if attr == "founded":
        s = r.choice([f"{name} was founded in {val}.", f"{name} has been around since {val}.", f"Launched in {val}, {name.lower() if pron else name} has matured quickly."])
        if pron and s.startswith("Launched"):
            s = f"It launched in {val}."
    elif attr == "starting_price_usd":
        v = int(val) if float(val).is_integer() else val
        s = r.choice([f"{name}'s paid plans start at ${v} per user per month.", f"{name} starts at ${v}/user/month.",
                      f"Pricing for {name} begins at ${v} a seat."]) if not pron else r.choice(
            [f"Paid plans start at ${v} per user per month.", f"It starts at ${v}/user/month."])
    elif attr == "hq":
        s = r.choice([f"{name} is based in {val}.", f"{name} is headquartered in {val}."])
    elif attr == "free_plan":
        s = (r.choice([f"{name} offers a free plan for small teams.", f"{name} has a free-forever tier."]) if val
             else r.choice([f"{name} has no free plan, only a 14-day trial.", f"{name} does not offer a free tier."]))
    else:
        s = r.choice([f"{name} is best known for its {val}.", f"{name} stands out for {val}."])
    return s, tc


def _url(r: random.Random, owner: BrandProfile | None) -> str:
    if owner is None:
        d = r.choice(THIRD_PARTY)
        path = r.choice(["/best-project-management-tools", "/r/projectmanagement/comments/x1", "/wiki/Project_management_software",
                         "/reviews/2026", "/compare"])
        return f"https://{d}{path}"
    d = owner.domains[0]
    host = r.choice([d, "www." + d, "blog." + d])
    return f"https://{host}{r.choice(['/pricing', '/features', '/', '/customers', '/blog/roadmap'])}"


def simulate(question: str, intent: str, seed: int, weights: dict[str, float] | None = None,
             p_true: float = 0.8, focus: list[str] | None = None) -> SimAnswer:
    """Write one assistant answer for `question`. `weights` = how likely each brand is to be recommended."""
    r = random.Random(seed)
    weights = weights or {"Plannery": 0.55, "TaskNest": 0.8, "Kanba": 0.5, "Stride": 0.45, "Orbitly": 0.35, "Workloop": 0.6}
    names = [n for n in weights if r.random() < weights[n]]
    for n in focus or []:
        if n not in names:
            names.insert(0, n)
    if len(names) < 2:
        names += [n for n in sorted(weights, key=lambda n: -weights[n]) if n not in names][: 2 - len(names)]
    r.shuffle(names)
    if focus:
        names = list(dict.fromkeys([*focus, *names]))
    names = names[:5]
    ans = SimAnswer(text="")
    style = r.choice(["list", "list", "prose", "footnotes"]) if intent != "comparison" else r.choice(["prose", "list"])
    parts: list[str] = []
    intro = r.choice([
        "Here are some solid options, depending on how your team works.",
        "There is no single best tool, but these come up most often.",
        "Short answer: it depends on team size and budget. A few good picks:",
    ])
    # ordinary-word traps that must not count as brand mentions
    trap = r.choice(["", " Most teams find their stride within a month of switching.",
                     " A simple Kanban board is often enough at first.", " Expect to take the migration in stride.", ""])
    parts.append(intro + trap)
    footnotes: list[str] = []
    rank = 0
    for i, n in enumerate(names):
        b = BY_NAME[n]
        rank += 1
        ans.mentions.append(TruthMention(n, rank))
        nm = _surface(r, b)
        if nm.endswith("'s"):
            nm_disp = nm[:-2]
        else:
            nm_disp = nm
        desc = r.choice(["a clean, fast option for small teams.", "strong for agencies juggling clients.",
                         "popular with engineering-led teams.", "good value if budget matters.", "flexible and easy to adopt."])
        sents = []
        attrs = r.sample(["founded", "starting_price_usd", "hq", "free_plan", "key_feature"], k=r.choice([0, 1, 1, 2]))
        for j, a in enumerate(attrs):
            s, tc = _claim(r, b, a, p_true, pron=(j > 0 and r.random() < 0.5))
            sents.append(s)
            ans.claims.append(tc)
        cite = ""
        if r.random() < 0.55:
            owner = b if r.random() < 0.6 else None
            u = _url(r, owner)
            ans.citations.append((u, owner.name if owner else None))
            if style == "footnotes":
                footnotes.append(u)
                cite = f" [{len(footnotes)}]"
            elif r.random() < 0.6:
                cite = f" ([source]({u}))"
            else:
                cite = f" See {u}"
        line = f"**{nm_disp}** is {desc} " + " ".join(sents) + cite
        if style in ("list", "footnotes"):
            parts.append(f"{i + 1}. {line}")
        else:
            parts.append(line)
    # a negative mention of a brand not otherwise recommended
    rest = [n for n in weights if n not in names]
    if rest and r.random() < 0.3:
        n = r.choice(rest)
        rank += 1
        ans.mentions.append(TruthMention(n, rank, negative=True))
        parts.append(f"Unlike {BY_NAME[n].name}, all of these have a usable mobile app.")
    if r.random() < 0.35:
        u = _url(r, None)
        ans.citations.append((u, None))
        if style == "footnotes":
            footnotes.append(u)
            parts.append(f"Independent reviews broadly agree [{len(footnotes)}].")
        else:
            parts.append(f"For side-by-side reviews, see [this roundup]({u}).")
    if footnotes:
        parts.append("Sources:\n" + "\n".join(f"[{k + 1}] {u}" for k, u in enumerate(footnotes)))
    ans.text = "\n\n".join(parts) if style != "prose" else " ".join(parts[:1]) + "\n\n" + " ".join(parts[1:])
    return ans
