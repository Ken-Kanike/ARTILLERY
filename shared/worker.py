"""
Artilery — Runs all event-driven agents.

    python -m shared.worker

Set RUN_WORKERS=true to run the same thing inside the API process instead.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import date
from typing import Any, Callable

from confluent_kafka import KafkaException

from agents.ops.agent import handle_event as handle_ops
from agents.review.agent import handle_event as handle_review
from agents.triage.agent import handle_event as handle_triage
from shared import pg_bus
from shared.config import get_settings
from shared.kafka_utils import TOPIC_AGENT, KaosConsumer, create_topics, get_admin_client

logger = logging.getLogger("artilery.worker")

AGENTS: dict[str, Callable[[dict[str, Any]], None]] = {
    "triage": handle_triage, "review": handle_review, "ops": handle_ops,
}
RECORD_TOPICS = ["ticket.created", "ticket.resolved", "pr.review.requested"]
POSTGRES_THREADS = 3


class Workers:
    """The agents' consumers, running on background threads."""

    def __init__(self, in_api_process: bool) -> None:
        self._stop = threading.Event()
        self._consumers: list[KaosConsumer] = []
        self._threads: list[threading.Thread] = []
        if get_settings().EVENT_BUS == "postgres":
            handlers = {topic: AGENTS[agent] for topic, agent in TOPIC_AGENT.items()}
            poll = None if in_api_process else 1.0
            for _ in range(POSTGRES_THREADS):
                self._spawn(pg_bus.work, handlers, self._stop, poll)
        else:
            self._create_topics()
            for agent, handler in AGENTS.items():
                topics = [t for t, a in TOPIC_AGENT.items() if a == agent]
                self._spawn(self._consume_kafka, topics, agent, handler)

    @staticmethod
    def _create_topics() -> None:
        """Create topics before subscribing. A consumer can take minutes to notice new ones."""
        topics = [*TOPIC_AGENT, *RECORD_TOPICS]
        topics += [f"{topic}.dlq" for topic in topics]
        for attempt in range(30):
            try:
                existing = get_admin_client().list_topics(timeout=10).topics
                missing = [topic for topic in topics if topic not in existing]
                if not missing or all(
                    r in ("created", "already_exists") for r in create_topics(missing).values()
                ):
                    return
            except KafkaException:
                pass
            logger.warning("WORKER | Kafka is not ready yet | attempt=%d", attempt + 1)
            time.sleep(2)
        raise RuntimeError("Could not create the Kafka topics")

    def _spawn(self, target: Callable[..., None], *args: Any) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        self._threads.append(thread)

    def _consume_kafka(self, topics: list[str], agent: str, handler: Callable[[dict[str, Any]], None]) -> None:
        while not self._stop.is_set():
            try:
                consumer = KaosConsumer(topics, group_id=f"artilery-{agent}-agent")
                self._consumers.append(consumer)
                consumer.consume(handler)
            except Exception as exc:
                logger.error("WORKER | %s consumer stopped, restarting | error=%s", agent, exc)
                self._stop.wait(3)

    def alive(self) -> bool:
        return all(thread.is_alive() for thread in self._threads)

    def stop(self) -> None:
        self._stop.set()
        for consumer in self._consumers:
            consumer.stop()
        pg_bus.wake()
        for thread in self._threads:
            thread.join(timeout=10)


def refresh_demo_graph() -> bool:
    """Keep the demo organization in Neo4j, with this week's on-call dates."""
    settings = get_settings()
    if not settings.SANDBOX or settings.GRAPH_BACKEND != "neo4j":
        return True
    try:
        from scripts.seed_neo4j import seed
        seed(settings.NEO4J_URI, settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD)
        return True
    except Exception as exc:
        logger.warning("WORKER | Could not refresh the demo graph | error=%s", exc)
        return False


def main() -> None:
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    workers = Workers(in_api_process=False)
    logger.info("Agents running | bus=%s", get_settings().EVENT_BUS)
    seeded_on = None
    while not done.wait(5):
        if not workers.alive():
            raise SystemExit("An agent thread died")
        if seeded_on != date.today() and refresh_demo_graph():
            seeded_on = date.today()
    workers.stop()


if __name__ == "__main__":
    main()
