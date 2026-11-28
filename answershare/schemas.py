"""Data contracts shared by the agents, the API and the evaluation."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Intent = Literal["best_of", "comparison", "use_case", "alternatives", "pricing"]
ClaimStatus = Literal["supported", "contradicted", "unverifiable"]


class FactSheet(BaseModel):
    founded: int | None = None
    hq: str | None = None
    starting_price_usd: float | None = Field(None, description="cheapest paid plan, per user per month")
    free_plan: bool | None = None
    key_feature: str | None = None


class BrandProfile(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, description="other names people use, e.g. 'HubSpot CRM'")
    domains: list[str] = Field(default_factory=list, description="domains the brand owns, e.g. hubspot.com")
    facts: FactSheet = Field(default_factory=FactSheet)
    ambiguous: bool = Field(False, description="name is also an ordinary word (e.g. 'Stride'): needs context to count")

    @field_validator("domains")
    @classmethod
    def _lower(cls, v):
        return [d.lower().removeprefix("www.") for d in v]


class AuditRequest(BaseModel):
    brand: BrandProfile
    competitors: list[BrandProfile] = Field(default_factory=list, max_length=12)
    category: str = Field(min_length=2, max_length=120)
    audience: str = Field("teams", max_length=120, description="who is buying, e.g. 'a 10-person design agency'")
    providers: list[Literal["gemini", "openai", "sim"]] = Field(default_factory=lambda: ["sim"], min_length=1)
    questions_per_intent: int = Field(2, ge=1, le=6)
    max_calls: int = Field(60, ge=1, le=500)
    max_cost_usd: float = Field(0.50, gt=0, le=20)
    deadline_s: float = Field(600, gt=0, le=3600)


class Question(BaseModel):
    id: str
    intent: Intent
    text: str


class Answer(BaseModel):
    question_id: str
    provider: str
    text: str = ""
    ok: bool = True
    error: str | None = None
    attempts: int = 1
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    grounding_urls: list[str] = Field(default_factory=list, description="URLs the provider says it used")


class Mention(BaseModel):
    brand: str
    rank: int = Field(ge=1, description="1 = first brand named in the answer")
    negative: bool = False
    confidence: float = Field(1.0, ge=0, le=1)


class Citation(BaseModel):
    url: str
    domain: str
    owner: str | None = Field(None, description="brand that owns the domain, None for third-party sites")


class Claim(BaseModel):
    brand: str
    attribute: Literal["founded", "hq", "starting_price_usd", "free_plan", "key_feature"]
    stated: str
    status: ClaimStatus
    expected: str | None = None
    sentence: str = ""


class Extraction(BaseModel):
    question_id: str
    provider: str
    mentions: list[Mention] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    low_confidence: bool = False


class BrandScore(BaseModel):
    brand: str
    answer_share: float
    mention_rate: float
    avg_rank: float | None
    citation_share: float


class AuditReport(BaseModel):
    brand: str
    status: Literal["complete", "partial", "needs_review", "failed"]
    stop_reason: str | None = None
    questions: int
    answers_ok: int
    answers_failed: int
    scores: list[BrandScore]
    flagged_claims: list[Claim]
    review_reasons: list[str] = Field(default_factory=list)
    cost_usd: float = 0.0
    latency_ms_p50: float = 0.0
    latency_ms_p95: float = 0.0
