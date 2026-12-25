"""
Artilery — Postgres storage.

One database holds everything the hosted app needs: visitor sessions, the event
log, agent steps, simulated tickets and messages, agent state, rate limits and
(when EVENT_BUS=postgres) the event queue itself.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Optional

from shared import context
from shared.config import get_settings

SESSION_HOURS = 24

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS sessions (
    id text PRIMARY KEY,
    revision bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '{SESSION_HOURS} hours'
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions (expires_at);
CREATE TABLE IF NOT EXISTS events (
    id bigserial PRIMARY KEY,
    event_id text UNIQUE NOT NULL,
    session_id text REFERENCES sessions ON DELETE CASCADE,
    correlation_id text,
    topic text NOT NULL,
    key text NOT NULL,
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    agent text,
    attempts int NOT NULL DEFAULT 0,
    error text,
    duration_ms int,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_session ON events (session_id, id);
CREATE TABLE IF NOT EXISTS steps (
    id bigserial PRIMARY KEY,
    session_id text REFERENCES sessions ON DELETE CASCADE,
    correlation_id text,
    event_id text,
    agent text NOT NULL,
    name text NOT NULL,
    status text NOT NULL,
    detail text NOT NULL,
    duration_ms int NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS steps_session ON steps (session_id, id);
CREATE TABLE IF NOT EXISTS artifacts (
    id bigserial PRIMARY KEY,
    session_id text NOT NULL REFERENCES sessions ON DELETE CASCADE,
    kind text NOT NULL,
    key text NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, kind, key)
);
CREATE TABLE IF NOT EXISTS state (
    session_id text NOT NULL DEFAULT '',
    pk text NOT NULL,
    data jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    PRIMARY KEY (session_id, pk)
);
CREATE TABLE IF NOT EXISTS jobs (
    id bigserial PRIMARY KEY,
    topic text NOT NULL,
    order_key text NOT NULL,
    envelope jsonb NOT NULL,
    locked_until timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS jobs_order ON jobs (order_key, id);
CREATE TABLE IF NOT EXISTS usage (
    key text NOT NULL,
    bucket bigint NOT NULL,
    count int NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (key, bucket)
);
CREATE TABLE IF NOT EXISTS agent_stats (
    agent text PRIMARY KEY,
    processed bigint NOT NULL DEFAULT 0,
    failed bigint NOT NULL DEFAULT 0,
    total_ms bigint NOT NULL DEFAULT 0
);
"""

_pool: Any = None
_lock = threading.Lock()


def enabled() -> bool:
    return bool(get_settings().DATABASE_URL)


def pool() -> Any:
    """Return the shared connection pool, creating the schema on first use."""
    global _pool
    with _lock:
        if _pool is None:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool

            new = ConnectionPool(
                get_settings().DATABASE_URL,
                min_size=0,  # lets a serverless database go to sleep when idle
                max_size=8,
                max_idle=60,
                timeout=20,
                # Prepared statements break behind transaction-mode poolers.
                kwargs={"row_factory": dict_row, "prepare_threshold": None},
                check=ConnectionPool.check_connection,
                open=True,
            )
            with new.connection() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(727274)")
                conn.execute(SCHEMA)
            _pool = new
    return _pool


def close() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def query(sql: str, params: Any = None) -> list[dict[str, Any]]:
    with pool().connection() as conn:
        cursor = conn.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


def one(sql: str, params: Any = None) -> Optional[dict[str, Any]]:
    rows = query(sql, params)
    return rows[0] if rows else None


def to_json(value: Any) -> str:
    # Postgres jsonb cannot store NUL characters.
    return json.dumps(value, default=str).replace("\\u0000", "")


def touch(session: Optional[str]) -> None:
    """Bump the session revision, which tells the browser there is something new."""
    if session:
        query("UPDATE sessions SET revision = revision + 1 WHERE id = %s", (session,))


# ── Event log ────────────────────────────────────────────────────────────────

def record_event(envelope: dict[str, Any], topic: str, key: str, status: str) -> None:
    query(
        "INSERT INTO events (event_id, session_id, correlation_id, topic, key, payload, status) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
        (envelope["event_id"], envelope.get("session_id"), envelope.get("correlation_id"),
         topic, key, to_json(envelope["payload"]), status),
    )
    touch(envelope.get("session_id"))


def event_status(event_id: str) -> Optional[str]:
    row = one("SELECT status FROM events WHERE event_id = %s", (event_id,))
    return row["status"] if row else None


def update_event(event: dict[str, Any], **fields: Any) -> None:
    columns = ", ".join(f"{name} = %s" for name in fields)  # names come from code, not input
    query(f"UPDATE events SET {columns} WHERE event_id = %s", (*fields.values(), event["event_id"]))
    touch(event.get("session_id"))


def count_result(agent: str, failed: bool, duration_ms: int) -> None:
    query(
        "INSERT INTO agent_stats VALUES (%s, 1, %s, %s) ON CONFLICT (agent) DO UPDATE SET "
        "processed = agent_stats.processed + 1, failed = agent_stats.failed + EXCLUDED.failed, "
        "total_ms = agent_stats.total_ms + EXCLUDED.total_ms",
        (agent, int(failed), duration_ms),
    )


# ── Artifacts (simulated tickets, pages, messages, deployments, PRs) ─────────

def save_artifact(kind: str, key: str, data: dict[str, Any], session: Optional[str] = None) -> None:
    """Create an artifact, or merge new fields into the existing one."""
    session = session or context.session_id.get()
    if not session:
        return
    query(
        "INSERT INTO artifacts (session_id, kind, key, data) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (session_id, kind, key) DO UPDATE SET data = artifacts.data || EXCLUDED.data, updated_at = now()",
        (session, kind, key, to_json(data)),
    )
    touch(session)


def get_artifact(kind: str, key: str) -> Optional[dict[str, Any]]:
    row = one(
        "SELECT data FROM artifacts WHERE session_id = %s AND kind = %s AND key = %s",
        (context.session_id.get(), kind, key),
    )
    return row["data"] if row else None


def next_number(kind: str, start: int) -> int:
    """Hand out the next number for a kind of artifact. Safe when called concurrently."""
    row = one(
        "INSERT INTO state (session_id, pk, data) VALUES (%s, %s, to_jsonb(%s::int)) "
        "ON CONFLICT (session_id, pk) DO UPDATE SET data = to_jsonb((state.data)::int + 1) "
        "RETURNING (data)::int AS n",
        (context.session_id.get() or "", f"counter#{kind}", start),
    )
    return row["n"]


# ── Agent state ──────────────────────────────────────────────────────────────

class PgState:
    """Postgres version of DynamoClient. Everything is scoped to one session."""

    @property
    def _session(self) -> str:
        return context.session_id.get() or ""

    def _get(self, pk: str) -> Optional[dict[str, Any]]:
        row = one(
            "SELECT data FROM state WHERE session_id = %s AND pk = %s AND (expires_at IS NULL OR expires_at > now())",
            (self._session, pk),
        )
        return row["data"] if row else None

    def _merge(self, pk: str, data: dict[str, Any]) -> None:
        query(
            "INSERT INTO state (session_id, pk, data) VALUES (%s, %s, %s) "
            "ON CONFLICT (session_id, pk) DO UPDATE SET data = state.data || EXCLUDED.data, updated_at = now()",
            (self._session, pk, to_json({k: v for k, v in data.items() if v is not None})),
        )

    def get_pr_state(self, pr_number: int, repo: str) -> Optional[dict[str, Any]]:
        return self._get(f"pr#{repo}#{pr_number}")

    def save_pr_state(self, pr_number: int, repo: str, state: dict[str, Any]) -> None:
        self._merge(f"pr#{repo}#{pr_number}", {"pr_number": pr_number, "repo": repo, **state})
        save_artifact("pr", str(pr_number), {
            k: state[k] for k in ("reviewer_name", "jira_ticket_key", "status") if state.get(k)
        })

    update_pr_state = save_pr_state

    def find_pr_state(self, pr_number: int) -> Optional[dict[str, Any]]:
        row = one(
            "SELECT data FROM state WHERE session_id = %s AND pk LIKE 'pr#%%' AND data->>'pr_number' = %s "
            "ORDER BY updated_at DESC LIMIT 1",
            (self._session, str(pr_number)),
        )
        return row["data"] if row else None

    def get_agent_checkpoint(self, checkpoint_id: str) -> Optional[dict[str, Any]]:
        data = self._get(f"checkpoint#{checkpoint_id}")
        return {"data": data} if data else None

    def save_agent_checkpoint(self, checkpoint_id: str, data: dict[str, Any]) -> None:
        self._merge(f"checkpoint#{checkpoint_id}", data)

    def save_idempotency_key(self, key: str, ttl_seconds: int = 86400) -> bool:
        """Claim a key. Returns False if somebody already holds it."""
        row = one(
            "INSERT INTO state (session_id, pk, data, expires_at) "
            "VALUES (%s, %s, '{}', now() + make_interval(secs => %s)) "
            "ON CONFLICT (session_id, pk) DO UPDATE SET expires_at = EXCLUDED.expires_at "
            "WHERE state.expires_at < now() RETURNING pk",
            (self._session, f"lock#{key}", ttl_seconds),
        )
        return row is not None

    def release_idempotency_key(self, key: str) -> None:
        query("DELETE FROM state WHERE session_id = %s AND pk = %s", (self._session, f"lock#{key}"))

    def save_deployment(self, deployment_id: str, data: dict[str, Any]) -> None:
        self._merge(f"deployment#{deployment_id}", data)

    def get_deployment(self, deployment_id: str) -> Optional[dict[str, Any]]:
        return self._get(f"deployment#{deployment_id}")

    def save_chat_turn(self, session_id: str, role: str, content: str) -> None:
        save_artifact("chat", f"{next_number('chat', 1):06d}", {"role": role, "content": content})

    def get_chat_history(self, session_id: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = query(
            "SELECT data FROM artifacts WHERE session_id = %s AND kind = 'chat' ORDER BY key DESC LIMIT %s",
            (self._session, limit),
        )
        return [row["data"] for row in reversed(rows)]

    def delete_chat_history(self, session_id: str) -> None:
        query("DELETE FROM artifacts WHERE session_id = %s AND kind = 'chat'", (self._session,))


def recent_deployments(only_failures: bool, limit: int = 6) -> list[str]:
    """What the ops agent reported lately, newest first."""
    names = ["diagnose", "notify_failure", "escalate"]
    if not only_failures:
        names += ["trigger_deploy", "resolve"]
    rows = query(
        "SELECT detail FROM steps WHERE session_id = %s AND agent = 'ops' AND name = ANY(%s) ORDER BY id DESC LIMIT %s",
        (context.session_id.get(), names, limit),
    )
    return [row["detail"] for row in rows]


def recent_problems(limit: int = 10) -> list[str]:
    """Everything that failed in this session and how it ended, newest first. Empty if nothing failed."""
    endings = ["resolve", "create_jira"]  # a deploy that went live, and a bug that got its ticket after all
    rows = query(
        "SELECT agent, name, detail, status FROM steps WHERE session_id = %s AND "
        "(status = 'error' OR detail LIKE 'Gave up%%' OR name = ANY(%s)) ORDER BY id DESC LIMIT %s",
        (context.session_id.get(), ["diagnose", "notify_failure", "escalate", *endings], limit),
    )
    if all(row["name"] in endings and row["status"] != "error" for row in rows):
        return []
    return [f"{row['agent'].capitalize()}: {row['detail']}" for row in rows]


def search_activity(text: str, service: Optional[str] = None, limit: int = 6) -> list[str]:
    """Find what the agents did in this session, best word match first, then newest."""
    import re

    words = " | ".join(sorted(set(re.findall(r"[a-z0-9]+", f"{text} {service or ''}".lower())))) or "none"
    rows = query(
        "SELECT agent, detail, ts_rank(to_tsvector('english', detail), to_tsquery('english', %s)) AS rank "
        "FROM steps WHERE session_id = %s ORDER BY rank DESC, id DESC LIMIT %s",
        (words, context.session_id.get(), limit),
    )
    return [f"{row['agent'].capitalize()}: {row['detail']}" for row in rows]


# ── Sessions and limits ──────────────────────────────────────────────────────

def create_session(session: str) -> None:
    query("INSERT INTO sessions (id) VALUES (%s)", (session,))
    # Visitors arriving is a convenient moment to clear out expired data.
    query("DELETE FROM state WHERE session_id IN (SELECT id FROM sessions WHERE expires_at < now())")
    query("DELETE FROM sessions WHERE expires_at < now()")
    query("DELETE FROM usage WHERE expires_at < now()")


def session_exists(session: str) -> bool:
    return one("SELECT 1 AS ok FROM sessions WHERE id = %s AND expires_at > now()", (session,)) is not None


def allow(key: str, limit: int, window_seconds: int) -> bool:
    """Count one use of `key` and say whether it is still within the limit."""
    row = one(
        "INSERT INTO usage (key, bucket, count, expires_at) VALUES "
        "(%s, floor(extract(epoch FROM now()) / %s)::bigint, 1, now() + make_interval(secs => %s)) "
        "ON CONFLICT (key, bucket) DO UPDATE SET count = usage.count + 1 RETURNING count",
        (key, window_seconds, window_seconds * 2),
    )
    return row["count"] <= limit
