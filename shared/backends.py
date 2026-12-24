"""Picks the storage and graph the agents use, based on configuration."""

from __future__ import annotations

from typing import Any

from shared import pg
from shared.config import get_settings


def get_state() -> Any:
    """Agent state: Postgres when DATABASE_URL is set, otherwise DynamoDB."""
    if pg.enabled():
        return pg.PgState()
    from shared.dynamo_utils import DynamoClient
    return DynamoClient()


def get_graph() -> Any:
    """Organization graph: Neo4j, or an in-memory copy of the demo organization."""
    if get_settings().GRAPH_BACKEND == "memory":
        from shared.memory_graph import MemoryGraph
        return MemoryGraph()
    from shared.neo4j_utils import Neo4jClient
    return Neo4jClient()
