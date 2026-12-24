"""
Artilery API — Organization graph.

GET /graph — teams, services and on-call assignments
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from shared.backends import get_graph

logger = logging.getLogger("artilery.api.graph")

router = APIRouter(prefix="/graph")


@router.get("")
def read_graph() -> dict[str, Any]:
    graph = get_graph()
    try:
        return {
            "services": graph.list_services(),
            "teams": graph.list_teams(),
            "oncall": graph.list_on_call(),
        }
    except Exception as exc:
        logger.error("Graph query failed: %s", exc)
        raise HTTPException(503, "The organization graph is not available right now.") from exc
    finally:
        graph.close()
