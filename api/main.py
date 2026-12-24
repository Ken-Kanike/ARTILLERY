"""
Artilery API — FastAPI application entry point.

Includes:
- GitHub webhook router (PR events)
- Chatbot API router
- Public sandbox router
- Health check endpoint
- Request logging middleware
- CORS middleware
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from api.routers.chat import router as chat_router
from api.routers.github import router as github_router
from api.routers.graph import router as graph_router
from api.routers.sandbox import router as sandbox_router
from shared import pg
from shared.config import get_settings

logger = logging.getLogger("artilery.api")
LOG_FORMAT = "%(asctime)s | %(name)s | %(levelname)s | %(message)s"
logging.basicConfig(format=LOG_FORMAT, level=logging.INFO)


settings = get_settings()


KEEP_AWAKE_SECONDS = 600


async def keep_awake(url: str) -> None:
    """Visit our own public address, because Render stops free services after 15 quiet minutes."""
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            await asyncio.sleep(KEEP_AWAKE_SECONDS)
            try:
                await client.get(f"{url.rstrip('/')}/health")
            except httpx.HTTPError as exc:
                logger.warning("API | Keep-awake visit failed | error=%s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Prepare storage, and run the agents here when configured to."""
    if pg.enabled():
        await asyncio.to_thread(pg.pool)
    workers = None
    if settings.RUN_WORKERS:
        from shared.worker import Workers
        workers = Workers(in_api_process=settings.EVENT_BUS == "postgres")
    app.state.workers = workers
    visits = None
    if settings.KEEP_AWAKE and settings.RENDER_EXTERNAL_URL:
        visits = asyncio.create_task(keep_awake(settings.RENDER_EXTERNAL_URL))
    logger.info("Artilery API started | bus=%s | sandbox=%s", settings.EVENT_BUS, settings.SANDBOX)
    yield
    if visits:
        visits.cancel()
    if workers:
        await asyncio.to_thread(workers.stop)
    pg.close()


app = FastAPI(
    title="Artilery API",
    description="Event-driven agents for bug triage, code review and deployments",
    version="2.0.0",
    lifespan=lifespan,
)

# ── CORS ─────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip().rstrip("/") for o in settings.ALLOWED_ORIGINS.split(",")],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Session-Id"],
    max_age=86400,
)


# ── Request Logging Middleware ───────────────────────────────────────────────
@app.middleware("http")
async def log_requests(request: Request, call_next: Any) -> Response:
    """Log every request with method, path, status, and duration."""
    start = time.perf_counter()
    response: Response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "API | %s %s | status=%d | duration=%.1fms",
        request.method, request.url.path, response.status_code, duration_ms,
    )
    return response


# ── Health Check ─────────────────────────────────────────────────────────────
@app.get("/health")
def health_check() -> dict[str, str]:
    """Healthy means the agents are running.

    This leaves the database out on purpose. Render asks every few seconds, and
    each query would keep a serverless database from going to sleep.
    """
    workers = getattr(app.state, "workers", None)
    if workers and not workers.alive():
        raise HTTPException(503, "The agents are not running.")
    return {"status": "ok", "version": app.version, "service": "artilery-api"}


@app.get("/health/database")
def database_check() -> dict[str, str]:
    """Whether the database answers. For people to open, not for regular checks."""
    try:
        if pg.enabled():
            pg.query("SELECT 1")
    except Exception as exc:
        raise HTTPException(503, "The database is not reachable.") from exc
    return {"status": "ok"}


@app.get("/stats")
def stats() -> dict[str, Any]:
    """Totals since launch, plus how this server is set up."""
    agents = pg.query("SELECT agent, processed, failed, total_ms FROM agent_stats") if pg.enabled() else []
    return {
        "event_bus": settings.EVENT_BUS,
        "graph": settings.GRAPH_BACKEND,
        "ai_model": settings.GEMINI_MODEL if settings.GEMINI_API_KEY else None,
        "own_keys": settings.SANDBOX and settings.RUN_WORKERS,
        "agents": {
            a["agent"]: {
                "processed": a["processed"], "failed": a["failed"],
                "average_ms": round(a["total_ms"] / a["processed"]),
            } for a in agents
        },
    }


# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(github_router, tags=["GitHub Webhooks"])
app.include_router(chat_router, tags=["Chatbot"])
app.include_router(graph_router, tags=["Knowledge Graph"])
app.include_router(sandbox_router)
