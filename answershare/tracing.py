"""Tracing for every step and provider call. Always writes a local JSONL trace; also sends to Langfuse
when LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST are set."""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import time
import uuid
from pathlib import Path

_current: contextvars.ContextVar[str | None] = contextvars.ContextVar("span", default=None)


class Tracer:
    def __init__(self, path: str | Path | None, trace_id: str | None = None):
        self.path = Path(path) if path else None
        self.trace_id = trace_id or uuid.uuid4().hex
        self.spans: list[dict] = []
        self._lf = None
        if os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
            try:
                from langfuse import get_client
                self._lf = get_client()
            except Exception:  # noqa: BLE001 - tracing must never break a run
                self._lf = None

    @contextlib.contextmanager
    def span(self, name: str, **attrs):
        sid = uuid.uuid4().hex[:16]
        rec = {"trace_id": self.trace_id, "span_id": sid, "parent_id": _current.get(),
               "name": name, "start": time.time(), "attrs": dict(attrs), "status": "ok"}
        token = _current.set(sid)      # per asyncio task, so concurrent calls get the right parent
        lf_cm = None
        if self._lf is not None:
            try:
                lf_cm = self._lf.start_as_current_observation(name=name, as_type="span", input=attrs)
                lf_cm.__enter__()
            except Exception:  # noqa: BLE001
                lf_cm = None
        t0 = time.perf_counter()
        try:
            yield rec["attrs"]
        except Exception as e:
            rec["status"] = "error"
            rec["attrs"]["error"] = f"{type(e).__name__}: {e}"[:300]
            raise
        finally:
            rec["duration_ms"] = (time.perf_counter() - t0) * 1e3
            _current.reset(token)
            self.spans.append(rec)
            if lf_cm is not None:
                with contextlib.suppress(Exception):
                    lf_cm.__exit__(None, None, None)
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a") as f:
                    f.write(json.dumps(rec, default=str) + "\n")
