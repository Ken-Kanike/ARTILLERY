"""Records what each agent step did, so a run can be watched and searched."""

from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

from shared import context, pg

logger = logging.getLogger("artilery.trace")


def traced(
    agent: str,
    name: str,
    node: Callable[[Any], Awaitable[Any]],
    describe: Callable[[dict[str, Any]], str],
) -> Callable[[Any], Awaitable[Any]]:
    """Wrap a LangGraph node so its outcome is saved as one readable line."""

    async def run(state: Any) -> Any:
        started = time.perf_counter()
        result = await node(state)
        if pg.enabled() and context.session_id.get():
            error = result.get("error")
            try:
                pg.query(
                    "INSERT INTO steps (session_id, correlation_id, event_id, agent, name, status, detail, duration_ms) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (context.session_id.get(), context.correlation_id.get(), context.event_id.get(), agent, name,
                     "error" if error else "ok", (str(error) if error else describe(result))[:600],
                     int((time.perf_counter() - started) * 1000)),
                )
                pg.touch(context.session_id.get())
            except Exception as exc:  # losing a log line must not fail the work
                logger.warning("TRACE | Could not save step %s/%s | error=%s", agent, name, exc)
        return result

    return run
