"""AI assistants as providers: Gemini and OpenAI for live runs, the simulator for offline runs.

Every provider returns text plus token usage; cost is computed from a price table so the audit can
enforce its budget. Live answers are cached on disk by (provider, model, question, run) so a live audit
can be replayed exactly for evaluation and debugging.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import time
from pathlib import Path

from .reliability import ProviderError
from .world import simulate

# USD per 1M tokens (input, output). Check current pricing before relying on these.
PRICES = {"gemini-2.5-flash": (0.30, 2.50), "gpt-4o-mini": (0.15, 0.60), "sim": (0.30, 2.50)}

SYSTEM = ("You are a helpful assistant. Answer the user's question the way you normally would for a buyer: "
          "recommend specific products, and cite sources with links where you can.")


def _tokens(s: str) -> int:
    return max(1, len(s) // 4)


class Provider:
    name = "base"
    model = "base"

    async def ask(self, question: str, run: int) -> dict:
        raise NotImplementedError

    def cost(self, tin: int, tout: int) -> float:
        pin, pout = PRICES.get(self.model, (0.0, 0.0))
        return (tin * pin + tout * pout) / 1e6


class SimProvider(Provider):
    """Offline assistant. `faults` injects failures for reliability tests:
    {"timeout": p, "5xx": p, "429": p, "400": p} applied per attempt."""

    def __init__(self, name: str = "sim", seed: int = 0, faults: dict | None = None, weights: dict | None = None,
                 latency_ms: tuple[float, float] = (600, 2400), hang_s: float = 60.0):
        self.name, self.model, self.seed = name, "sim", seed
        self.faults, self.weights, self.latency_ms, self.hang_s = faults or {}, weights, latency_ms, hang_s
        self._rng = random.Random(seed * 7919 + 1)
        self.truth: dict[tuple[str, int], object] = {}

    async def ask(self, question: str, run: int, intent: str = "best_of", focus: list[str] | None = None) -> dict:
        f = self.faults
        x = self._rng.random()
        if x < f.get("timeout", 0):
            await asyncio.sleep(self.hang_s)          # caller's timeout fires first
        x -= f.get("timeout", 0)
        if 0 <= x < f.get("5xx", 0):
            raise ProviderError("503 overloaded", 503)
        x -= f.get("5xx", 0)
        if 0 <= x < f.get("429", 0):
            raise ProviderError("429 rate limited", 429)
        x -= f.get("429", 0)
        if 0 <= x < f.get("400", 0):
            raise ProviderError("400 bad request", 400, retryable=False)
        h = int(hashlib.sha256(f"{self.name}|{question}|{run}|{self.seed}".encode()).hexdigest()[:12], 16)
        sim = simulate(question, intent, h, self.weights, focus=focus)
        self.truth[(question, run)] = sim
        tin, tout = _tokens(SYSTEM + question), _tokens(sim.text)
        lat = random.Random(h).uniform(*self.latency_ms)
        return {"text": sim.text, "input_tokens": tin, "output_tokens": tout, "latency_ms": lat, "grounding_urls": []}


class GeminiProvider(Provider):
    """Google Gemini with Google Search grounding, so answers carry the sources the model used."""

    def __init__(self, model: str = "gemini-2.5-flash", grounding: bool = True, cache_dir: str = "cache"):
        from google import genai  # imported lazily so offline runs do not need the SDK configured
        self.name, self.model, self.grounding = "gemini", model, grounding
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.cache = Path(cache_dir)

    async def ask(self, question: str, run: int, **_) -> dict:
        key = self.cache / f"{self.name}-{hashlib.sha256(f'{self.model}|{question}|{run}|{self.grounding}'.encode()).hexdigest()[:20]}.json"
        if key.exists():
            return json.loads(key.read_text())
        from google.genai import errors, types
        cfg = types.GenerateContentConfig(system_instruction=SYSTEM, temperature=1.0,
                                          tools=[types.Tool(google_search=types.GoogleSearch())] if self.grounding else None)
        t0 = time.perf_counter()
        try:
            resp = await self.client.aio.models.generate_content(model=self.model, contents=question, config=cfg)
        except errors.APIError as e:
            raise ProviderError(str(e), getattr(e, "code", None), retryable=getattr(e, "code", 500) in (429, 500, 502, 503, 504)) from e
        urls = []
        try:
            for ch in resp.candidates[0].grounding_metadata.grounding_chunks or []:
                if ch.web and ch.web.uri:
                    urls.append(ch.web.uri)
        except (AttributeError, IndexError, TypeError):
            pass
        um = resp.usage_metadata
        out = {"text": resp.text or "", "input_tokens": um.prompt_token_count or 0,
               "output_tokens": (um.candidates_token_count or 0) + (getattr(um, "thoughts_token_count", 0) or 0),
               "latency_ms": (time.perf_counter() - t0) * 1e3, "grounding_urls": urls}
        self.cache.mkdir(parents=True, exist_ok=True)
        key.write_text(json.dumps(out))
        return out


class OpenAIProvider(Provider):
    def __init__(self, model: str = "gpt-4o-mini", cache_dir: str = "cache"):
        from openai import AsyncOpenAI
        self.name, self.model = "openai", model
        self.client = AsyncOpenAI()
        self.cache = Path(cache_dir)

    async def ask(self, question: str, run: int, **_) -> dict:
        key = self.cache / f"{self.name}-{hashlib.sha256(f'{self.model}|{question}|{run}'.encode()).hexdigest()[:20]}.json"
        if key.exists():
            return json.loads(key.read_text())
        import openai
        t0 = time.perf_counter()
        try:
            r = await self.client.chat.completions.create(model=self.model, temperature=1.0, messages=[
                {"role": "system", "content": SYSTEM}, {"role": "user", "content": question}])
        except openai.APIStatusError as e:
            raise ProviderError(str(e), e.status_code, retryable=e.status_code in (429, 500, 502, 503, 504)) from e
        except openai.APIConnectionError as e:
            raise ProviderError(str(e), None) from e
        out = {"text": r.choices[0].message.content or "", "input_tokens": r.usage.prompt_tokens,
               "output_tokens": r.usage.completion_tokens, "latency_ms": (time.perf_counter() - t0) * 1e3,
               "grounding_urls": []}
        self.cache.mkdir(parents=True, exist_ok=True)
        key.write_text(json.dumps(out))
        return out


def make_provider(name: str, **kw) -> Provider:
    if name == "gemini":
        return GeminiProvider(**{k: v for k, v in kw.items() if k in ("model", "grounding", "cache_dir")})
    if name == "openai":
        return OpenAIProvider(**{k: v for k, v in kw.items() if k in ("model", "cache_dir")})
    return SimProvider(**{k: v for k, v in kw.items() if k in ("seed", "faults", "weights", "latency_ms", "hang_s")})
