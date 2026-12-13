"""
Per-request stage timings (policy, retrieval, model generation, validation).

A ContextVar holds one dict per request, so concurrent requests never mix their numbers.
The values are measured wall-clock milliseconds; nothing is estimated.
"""
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Optional

_current: ContextVar[Optional[Dict[str, int]]] = ContextVar("stage_timings", default=None)


def start() -> Dict[str, int]:
    d: Dict[str, int] = {}
    _current.set(d)
    return d


def add(key: str, value: int) -> None:
    d = _current.get()
    if d is not None:
        d[key] = d.get(key, 0) + int(value)


@contextmanager
def stage(key: str):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        add(key, int((time.perf_counter() - t0) * 1000))


def get() -> Dict[str, int]:
    return dict(_current.get() or {})


_events: ContextVar[Optional[list]] = ContextVar("llm_events", default=None)


def start_events() -> None:
    _events.set([])


def record_llm(event: dict) -> None:
    """One actual Ollama call: the model name Ollama itself reported, token counts, the evidence
    tags present in the prompt, outcome and duration (proof of real inference, not configuration)."""
    ev = _events.get()
    if ev is not None:
        ev.append(event)


def llm_events() -> list:
    return list(_events.get() or [])
