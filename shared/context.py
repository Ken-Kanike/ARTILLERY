"""Who and what the current event belongs to, carried through agents and tools."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

session_id: ContextVar[Optional[str]] = ContextVar("session_id", default=None)
correlation_id: ContextVar[Optional[str]] = ContextVar("correlation_id", default=None)
event_id: ContextVar[Optional[str]] = ContextVar("event_id", default=None)
fault: ContextVar[Optional[str]] = ContextVar("fault", default=None)


@contextmanager
def event_context(event: dict[str, Any]) -> Iterator[None]:
    """Run a block on behalf of one event envelope."""
    payload = event.get("payload")
    values = {
        session_id: event.get("session_id"),
        correlation_id: event.get("correlation_id"),
        event_id: event.get("event_id"),
        fault: payload.get("fault") if isinstance(payload, dict) else None,
    }
    tokens = [(var, var.set(value)) for var, value in values.items()]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)
