"""
Artilery API — Public sandbox.

Every visitor gets a private session holding their own bugs, pull requests and
deployments. The agents handle them exactly as they handle real events.
"""

from __future__ import annotations

import re
import secrets
from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr

from api.deps import limit, require_session
from shared import context, org, pg, visitor_keys
from shared.config import get_settings
from shared.kafka_utils import KaosProducer
from shared.llm import explain_gemini_error
from shared.sandbox import plan_deploy, redact

router = APIRouter(prefix="/sandbox", tags=["Sandbox"])

ServiceName = Literal["PaymentService", "AuthService", "NotificationService", "APIGateway", "UserService"]
Outcome = Literal["healthy", "port_conflict", "missing_config", "out_of_memory", "bad_migration", "custom"]

FILES = {
    "Backend": ["src/handlers.py", "src/models.py", "tests/test_handlers.py"],
    "Platform": ["deploy/values.yaml", "infra/main.tf", "cmd/server.go"],
    "Frontend": ["src/profile/view.tsx", "src/profile/view.css"],
}


class BugIn(BaseModel):
    service: ServiceName
    severity: Literal["Critical", "High", "Medium", "Low"] = "High"
    description: str = Field(min_length=5, max_length=500)
    fault: Optional[Literal["notion_once", "jira_down"]] = None


class PullRequestIn(BaseModel):
    service: ServiceName
    title: str = Field(min_length=3, max_length=120)
    outcome: Outcome = "healthy"
    log: str = Field(default="", max_length=8000)


class ReviewIn(BaseModel):
    decision: Literal["approve", "request_changes"]
    comment: str = Field(default="", max_length=300)


class AiKeyIn(BaseModel):
    key: SecretStr


class RedeployIn(BaseModel):
    fixed: bool


def action(request: Request, session: str = Depends(require_session)) -> str:
    """A session that is about to publish an event."""
    limit(request, "action", get_settings().ACTIONS_PER_HOUR)
    return session


def publish(session: str, topic: str, key: str, payload: dict[str, Any]) -> None:
    with context.event_context({"session_id": session, "payload": {}}):
        with KaosProducer() as producer:
            producer.publish(topic, key=key, value=payload)


@router.post("/session")
def start_session(request: Request) -> dict[str, str]:
    if not get_settings().SANDBOX:
        raise HTTPException(404, "The sandbox is switched off on this server.")
    limit(request, "session", 30)
    session = secrets.token_urlsafe(24)
    pg.create_session(session)
    return {"session_id": session}


@router.get("/state")
def get_state(revision: int = -1, session: str = Depends(require_session)) -> dict[str, Any]:
    """Everything in this session, or just the revision if nothing changed."""
    current = pg.one("SELECT revision FROM sessions WHERE id = %s", (session,))["revision"]
    ai = ai_status(session)
    if current == revision:
        return {"revision": current, "changed": False, "ai": ai}

    artifacts: dict[str, list[dict[str, Any]]] = {}
    for row in pg.query(
        "SELECT kind, key, data, created_at FROM artifacts WHERE session_id = %s ORDER BY id DESC LIMIT 400", (session,)
    ):
        artifacts.setdefault(row["kind"], []).append({**row["data"], "key": row["key"], "created_at": row["created_at"]})
    return {
        "revision": current,
        "changed": True,
        "ai": ai,
        "events": pg.query(
            "SELECT event_id, correlation_id, topic, key, payload, status, attempts, error, duration_ms, created_at "
            "FROM events WHERE session_id = %s ORDER BY id DESC LIMIT 200", (session,)),
        "steps": pg.query(
            "SELECT id, event_id, correlation_id, agent, name, status, detail, duration_ms, created_at "
            "FROM steps WHERE session_id = %s ORDER BY id DESC LIMIT 400", (session,)),
        "artifacts": artifacts,
    }


def ai_status(session: str) -> dict[str, Any]:
    """Who pays for this visitor's AI answers: they do, the site does, or nobody."""
    settings = get_settings()
    own, problem = visitor_keys.status(session)
    source = "visitor" if own else "site" if settings.GEMINI_API_KEY else "rules"
    return {"source": source, "problem": problem, "can_add_key": settings.RUN_WORKERS}


@router.post("/ai-key")
def add_ai_key(body: AiKeyIn, request: Request, session: str = Depends(require_session)) -> dict[str, Any]:
    """Check a visitor's Gemini key with Google, then keep it in memory for this session."""
    settings = get_settings()
    if not settings.RUN_WORKERS:
        raise HTTPException(404, "This server cannot use visitors' own keys.")
    limit(request, "key", 10)
    key = body.key.get_secret_value().strip()
    if not re.fullmatch(r"[\w.-]{20,200}", key, re.ASCII):
        raise HTTPException(422, "That does not look like a Gemini key. Copy the whole key and nothing else.")
    try:
        # Looking up the model proves the key works without using any quota.
        response = httpx.get(
            f"{settings.GEMINI_BASE_URL}/v1beta/models/{settings.GEMINI_MODEL}",
            headers={"x-goog-api-key": key}, timeout=15,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Google could not be reached to check the key. Try again.") from exc
    if response.status_code != 200:
        raise HTTPException(422, explain_gemini_error(response.status_code))
    visitor_keys.save(session, key)
    return ai_status(session)


@router.post("/ai-key/remove")
def remove_ai_key(session: str = Depends(require_session)) -> dict[str, Any]:
    visitor_keys.remove(session)
    return ai_status(session)


@router.post("/bugs", status_code=202)
def report_bug(bug: BugIn, session: str = Depends(action)) -> dict[str, str]:
    with context.event_context({"session_id": session, "payload": {}}):
        bug_id = f"BUG-{pg.next_number('bug', 1)}"
    publish(session, "bug.ingested", bug_id, {
        "bug_id": bug_id, "service": bug.service, "severity": bug.severity,
        "description": redact(bug.description), "fault": bug.fault,
    })
    return {"bug_id": bug_id}


@router.post("/prs", status_code=202)
def open_pull_request(pr: PullRequestIn, session: str = Depends(action)) -> dict[str, int]:
    if pr.outcome == "custom" and not pr.log.strip():
        raise HTTPException(422, "Paste a deploy log to diagnose.")
    team = next(s["owner_team"] for s in org.SERVICES if s["name"] == pr.service)
    author = next(d for d in org.DEVELOPERS if d["team"] == team)
    commit = secrets.token_hex(20)
    title = redact(pr.title)
    with context.event_context({"session_id": session, "payload": {}}):
        number = pg.next_number("pr", 101)
        plan_deploy(commit, pr.outcome, redact(pr.log))
        pg.save_artifact("pr", str(number), {
            "number": number, "title": title, "service": pr.service, "author": author["name"],
            "files": FILES[team], "commit": commit, "status": "opened",
        })
    publish(session, "pr.opened", str(number), pr_payload(number, title, pr.service, commit))
    return {"number": number}


def pr_payload(number: int, title: str, service: str, commit: str) -> dict[str, Any]:
    owner = next(s for s in org.SERVICES if s["name"] == service)
    author = next(d for d in org.DEVELOPERS if d["team"] == owner["owner_team"])
    return {
        "pr_number": number, "pr_title": title, "pr_url": f"{owner['repo_url']}/pull/{number}",
        "pr_author": {"login": author["name"], "slack_id": author["slack_user_id"]},
        "repo_name": owner["id"], "repo_full_name": f"acme/{owner['id'].removeprefix('svc-')}-service",
        "files_changed": FILES[owner["owner_team"]], "service_name": service,
        "commit_id": commit, "head_sha": commit,
    }


def find_pr(session: str, number: int, *statuses: str) -> dict[str, Any]:
    """Load a PR that is in one of the given states, or explain why not."""
    with context.event_context({"session_id": session, "payload": {}}):
        pr = pg.get_artifact("pr", str(number))
    if pr is None:
        raise HTTPException(404, f"There is no pull request #{number} in this session.")
    if pr["status"] not in statuses:
        raise HTTPException(409, f"Pull request #{number} is {pr['status']}, so that is not possible now.")
    return pr


@router.post("/prs/{number}/review", status_code=202)
def review_pull_request(number: int, review: ReviewIn, session: str = Depends(action)) -> dict[str, str]:
    pr = find_pr(session, number, "in_review", "changes requested")
    payload = pr_payload(number, pr["title"], pr["service"], pr["commit"])
    if review.decision == "approve":
        publish(session, "pr.approved", str(number), payload)
    else:
        publish(session, "pr.reviewed", str(number), {
            **payload, "changes_requested": True, "review_state": "changes_requested",
            "review_comment": redact(review.comment) or "Please add a test for this change.",
        })
    return {"status": "accepted"}


@router.post("/prs/{number}/redeploy", status_code=202)
def redeploy(number: int, body: RedeployIn, session: str = Depends(action)) -> dict[str, str]:
    """Push a new commit after a failed deploy. It carries the fix, or the same fault."""
    pr = find_pr(session, number, "deploy failed")
    commit = secrets.token_hex(20)
    with context.event_context({"session_id": session, "payload": {}}):
        plan = pg.PgState().get_agent_checkpoint(f"scenario#{pr['commit']}")["data"]
        plan_deploy(commit, "healthy" if body.fixed else plan["scenario"], plan.get("log", ""))
        pg.save_artifact("pr", str(number), {"commit": commit, "status": "approved"})
    publish(session, "pr.approved", str(number), pr_payload(number, pr["title"], pr["service"], commit))
    return {"commit": commit}


@router.post("/events/{event_id}/replay", status_code=202)
def replay_event(event_id: str, session: str = Depends(action)) -> dict[str, str]:
    """Send a dead-lettered event through again, with the simulated outage over."""
    event = pg.one(
        "UPDATE events SET status = 'replayed' WHERE event_id = %s AND session_id = %s AND status = 'dead' "
        "RETURNING topic, key, payload", (event_id, session))
    if event is None:
        raise HTTPException(409, "Only an event in the dead letter queue can be replayed.")
    publish(session, event["topic"], event["key"], {**event["payload"], "fault": None})
    return {"status": "accepted"}
