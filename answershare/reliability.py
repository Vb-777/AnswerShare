"""Timeouts, retries and stopping rules for provider calls."""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field


class ProviderError(Exception):
    def __init__(self, msg: str, status: int | None = None, retryable: bool = True):
        super().__init__(msg)
        self.status = status
        self.retryable = retryable


class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    """Stopping rules for one audit run. Checked before every provider call."""
    max_calls: int
    max_cost_usd: float
    deadline_s: float
    started: float = field(default_factory=time.monotonic)
    calls: int = 0
    cost_usd: float = 0.0

    def check(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded("max_calls")
        if self.cost_usd >= self.max_cost_usd:
            raise BudgetExceeded("max_cost_usd")
        if time.monotonic() - self.started >= self.deadline_s:
            raise BudgetExceeded("deadline")

    def charge(self, cost: float) -> None:
        self.calls += 1
        self.cost_usd += cost


def retryable(e: Exception) -> bool:
    if isinstance(e, asyncio.TimeoutError):
        return True
    if isinstance(e, ProviderError):
        return e.retryable and (e.status is None or e.status == 429 or e.status >= 500)
    return False


async def call_with_retry(fn, *, timeout_s: float = 30.0, attempts: int = 3, base_delay: float = 0.5,
                          rng: random.Random | None = None, sleep=asyncio.sleep):
    """Run `fn()` (an async callable) with a timeout, retrying timeouts, 429 and 5xx with exponential
    backoff and full jitter. Returns (result, attempts_used). Re-raises the last error."""
    rng = rng or random.Random()
    last: Exception | None = None
    for k in range(1, attempts + 1):
        try:
            return await asyncio.wait_for(fn(), timeout_s), k
        except Exception as e:  # noqa: BLE001 - classified below
            last = e
            if not retryable(e) or k == attempts:
                break
            await sleep(rng.uniform(0, base_delay * 2 ** (k - 1)))
    assert last is not None
    last.attempts = k  # type: ignore[attr-defined]
    raise last
