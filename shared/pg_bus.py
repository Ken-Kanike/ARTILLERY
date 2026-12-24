"""
Artilery — Event queue on Postgres.

A small stand-in for Kafka on hosts too small to run it. It keeps the parts the
agents rely on: durable messages, at-least-once delivery, and ordering per key.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Optional

from shared import pg
from shared.kafka_utils import run_handler

logger = logging.getLogger("artilery.pg_bus")

LOCK_SECONDS = 180  # longer than the slowest handler, including retries
_wake = threading.Event()


def enqueue(topic: str, key: str, envelope: dict[str, Any]) -> None:
    pg.query(
        "INSERT INTO jobs (topic, order_key, envelope) VALUES (%s, %s, %s)",
        (topic, f"{envelope.get('session_id')}/{key}", pg.to_json(envelope)),
    )
    _wake.set()


def claim() -> Optional[dict[str, Any]]:
    """Lock the oldest job whose key has no earlier job still waiting."""
    return pg.one(
        """
        UPDATE jobs SET locked_until = now() + make_interval(secs => %s)
        WHERE id = (
            SELECT id FROM jobs AS j
            WHERE locked_until <= now()
              AND NOT EXISTS (SELECT 1 FROM jobs e WHERE e.order_key = j.order_key AND e.id < j.id)
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        RETURNING id, topic, envelope
        """,
        (LOCK_SECONDS,),
    )


def run_one(handlers: dict[str, Callable[[dict[str, Any]], None]]) -> bool:
    """Handle one job. Returns False when there is nothing to do."""
    job = claim()
    if job is None:
        return False
    run_handler(job["topic"], job["envelope"], handlers[job["topic"]])
    pg.query("DELETE FROM jobs WHERE id = %s", (job["id"],))
    _wake.set()  # a later job with the same key may be free now
    return True


def work(
    handlers: dict[str, Callable[[dict[str, Any]], None]],
    stop: threading.Event,
    poll_seconds: Optional[float],
) -> None:
    """Process jobs until `stop` is set.

    With poll_seconds=None the loop sleeps until this process publishes
    something, which lets a serverless database suspend while nobody visits.
    """
    while not stop.is_set():
        try:
            _wake.clear()
            if run_one(handlers):
                continue
            waiting = pg.one(
                "SELECT extract(epoch FROM min(locked_until) - now())::float AS seconds FROM jobs"
            )["seconds"]
            timeout = poll_seconds if waiting is None else max(0.2, min(waiting, poll_seconds or waiting))
            _wake.wait(timeout)
        except Exception as exc:
            logger.error("PG_BUS | Worker error, retrying in 3s | error=%s", exc)
            stop.wait(3)


def wake() -> None:
    _wake.set()
