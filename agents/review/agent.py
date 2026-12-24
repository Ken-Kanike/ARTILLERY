"""
Artilery Review Agent — LangGraph state machine.

Consumes pr.opened, pr.reviewed, pr.approved events and orchestrates
reviewer assignment, status tracking, and Jira/Notion synchronization.

Entrypoint: python -m agents.review.agent
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional, TypedDict

from langgraph.graph import END, StateGraph

from agents.review import tools
from shared.backends import get_state
from shared.kafka_utils import KaosProducer
from shared.trace import traced

logger = logging.getLogger("artilery.review.agent")
LOG_FORMAT = "%(asctime)s | %(name)s | %(levelname)s | %(message)s"
logging.basicConfig(format=LOG_FORMAT, level=logging.INFO)


class ReviewState(TypedDict):
    pr_number: int
    pr_title: str
    pr_url: str
    pr_author_login: str
    pr_author_slack_id: str
    repo_full_name: str
    commit_id: str
    head_sha: str
    service_name: str
    jira_ticket_key: Optional[str]
    notion_page_id: Optional[str]
    files_changed: list[str]
    reviewer: Optional[dict]
    event_type: str
    changes_requested: bool
    review_comment: str
    retry_count: int
    error: Optional[str]


# ── Nodes ────────────────────────────────────────────────────────────────────

async def route_event_node(state: ReviewState) -> ReviewState:
    """Restore what pr.opened saved, since each event starts from a fresh state."""
    logger.info("REVIEW | Routing event | type=%s | pr=#%d", state["event_type"], state["pr_number"])
    if state["event_type"] not in ("pr.approved", "pr.reviewed"):
        return {**state, "error": None}

    saved: dict[str, Any] = {}
    try:
        saved = get_state().get_pr_state(state["pr_number"], state["service_name"]) or {}
    except Exception as exc:
        logger.warning("REVIEW | Could not load PR state | pr=#%d | error=%s", state["pr_number"], exc)

    reviewer = state.get("reviewer")
    if not reviewer and saved.get("reviewer_name"):
        reviewer = {
            "reviewer_name": saved["reviewer_name"],
            "reviewer_slack_id": saved.get("reviewer_slack_id", ""),
        }
    return {
        **state,
        "reviewer": reviewer,
        "jira_ticket_key": saved.get("jira_ticket_key") or state.get("jira_ticket_key"),
        "notion_page_id": state.get("notion_page_id") or saved.get("notion_page_id"),
        "error": None,
    }


async def assign_reviewer_node(state: ReviewState) -> ReviewState:
    logger.info("REVIEW | Entering node: assign_reviewer | pr=#%d", state["pr_number"])
    try:
        reviewer = await tools.assign_reviewer(
            service_name=state["service_name"],
            pr_author_slack_id=state.get("pr_author_slack_id", ""),
            files_changed=state.get("files_changed", []),
        )
        return {**state, "reviewer": reviewer, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def notify_reviewer_node(state: ReviewState) -> ReviewState:
    logger.info("REVIEW | Entering node: notify_reviewer | pr=#%d", state["pr_number"])
    try:
        reviewer = state.get("reviewer") or {}
        if reviewer:
            await tools.notify_reviewer_slack(
                reviewer_slack_id=reviewer.get("reviewer_slack_id", ""),
                pr_title=state["pr_title"],
                pr_url=state["pr_url"],
                pr_author=state.get("pr_author_login", ""),
                service_name=state["service_name"],
                files_changed=state.get("files_changed", []),
                jira_ticket_key=state.get("jira_ticket_key"),
            )
        return {**state, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def sync_integrations_node(state: ReviewState) -> ReviewState:
    """Auto-create Jira ticket (if missing), add PR comment, create Notion tracking page."""
    logger.info("REVIEW | Entering node: sync_integrations | pr=#%d", state["pr_number"])
    try:
        reviewer = state.get("reviewer") or {}
        reviewer_name = reviewer.get("reviewer_name", "") if reviewer else ""

        # Ensure Jira ticket exists and add PR comment
        jira_key = await tools.ensure_jira_ticket(
            jira_ticket_key=state.get("jira_ticket_key"),
            pr_title=state["pr_title"],
            pr_url=state["pr_url"],
            service_name=state["service_name"],
            pr_author=state.get("pr_author_login", ""),
            reviewer_name=reviewer_name,
        )

        # Create Notion tracking page
        notion_page_id = await tools.create_notion_tracking_page(
            pr_title=state["pr_title"],
            pr_url=state["pr_url"],
            pr_author=state.get("pr_author_login", ""),
            service_name=state["service_name"],
            jira_ticket_key=jira_key,
            reviewer_name=reviewer_name,
        )

        return {**state, "jira_ticket_key": jira_key, "notion_page_id": notion_page_id, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def save_state_node(state: ReviewState) -> ReviewState:
    logger.info("REVIEW | Entering node: save_state | pr=#%d", state["pr_number"])
    try:
        dynamo = get_state()
        reviewer = state.get("reviewer") or {}
        dynamo.save_pr_state(state["pr_number"], state["service_name"], {
            "pr_title": state["pr_title"],
            "pr_url": state["pr_url"],
            "pr_author": state.get("pr_author_login", ""),
            "service_name": state["service_name"],
            "jira_ticket_key": state.get("jira_ticket_key"),
            "reviewer_slack_id": reviewer.get("reviewer_slack_id", ""),
            "reviewer_name": reviewer.get("reviewer_name", ""),
            "notion_page_id": state.get("notion_page_id"),
            "repo_full_name": state.get("repo_full_name", ""),
            "status": "in_review",
        })
        return {**state, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def handle_approval_node(state: ReviewState) -> ReviewState:
    logger.info("REVIEW | Entering node: handle_approval | pr=#%d", state["pr_number"])
    try:
        reviewer = state.get("reviewer") or {}
        reviewer_name = reviewer.get("reviewer_name", "Reviewer")

        if state.get("jira_ticket_key"):
            await tools.update_jira_pr_status(state["jira_ticket_key"], "Approved", state["pr_url"], reviewer_name)
        await tools.update_notion_pr_status(state.get("notion_page_id"), "Approved", state["pr_url"])

        # GitHub reports both the approval and the merge of one PR, and both
        # arrive here as pr.approved. Deploy each head commit only once.
        dynamo = get_state()
        deploy_key = (
            f"deploy#{state['repo_full_name'] or state['service_name']}"
            f"#{state['pr_number']}#{state['head_sha'] or state['commit_id']}"
        )
        if not dynamo.save_idempotency_key(deploy_key):
            logger.info("REVIEW | Deploy already triggered | pr=#%d", state["pr_number"])
            return {**state, "error": None}

        try:
            with KaosProducer() as producer:
                producer.publish("deploy.triggered", key=str(state["pr_number"]), value={
                    "pr_number": state["pr_number"],
                    "service_name": state["service_name"],
                    "application_name": state["service_name"],
                    "deployment_group": f"{state['service_name']}-group",
                    "github_repo": state["repo_full_name"],
                    "commit_id": state["commit_id"],
                    "jira_ticket_key": state.get("jira_ticket_key"),
                    "notion_page_id": state.get("notion_page_id"),
                })
        except Exception:
            dynamo.release_idempotency_key(deploy_key)  # let a retry deploy
            raise

        dynamo.update_pr_state(state["pr_number"], state["service_name"], {"status": "approved"})

        return {**state, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def handle_changes_node(state: ReviewState) -> ReviewState:
    logger.info("REVIEW | Entering node: handle_changes | pr=#%d", state["pr_number"])
    try:
        reviewer = state.get("reviewer") or {}
        await tools.notify_developer_changes_requested(
            author_slack_id=state.get("pr_author_slack_id", ""),
            reviewer_name=reviewer.get("reviewer_name", "Reviewer"),
            pr_url=state["pr_url"],
            jira_ticket_key=state.get("jira_ticket_key"),
            review_comment=state.get("review_comment", ""),
        )
        if state.get("jira_ticket_key"):
            await tools.update_jira_pr_status(state["jira_ticket_key"], "Changes Requested", state["pr_url"], reviewer.get("reviewer_name", ""))
        get_state().update_pr_state(state["pr_number"], state["service_name"], {"status": "changes requested"})
        return {**state, "error": None}
    except Exception as exc:
        return {**state, "error": str(exc)}


async def error_handler_node(state: ReviewState) -> ReviewState:
    new_retry = state["retry_count"] + 1
    logger.error("REVIEW | Error handler | pr=#%d | error=%s | retry=%d", state["pr_number"], state["error"], new_retry)
    return {**state, "retry_count": new_retry}  # keep the error so the event is retried


# ── Routing ──────────────────────────────────────────────────────────────────

def route_by_event(state: ReviewState) -> str:
    et = state.get("event_type", "")
    if et == "pr.opened":
        return "assign"
    elif et == "pr.approved":
        return "approve"
    elif et == "pr.reviewed" and state.get("changes_requested"):
        return "changes"
    return "assign"  # default


def should_continue(state: ReviewState) -> str:
    return "error_handler" if state.get("error") else "continue"


# ── Graph ────────────────────────────────────────────────────────────────────

def compile() -> Any:
    graph = StateGraph(ReviewState)

    def add(name: str, node: Any, describe: Any) -> None:
        graph.add_node(name, traced("review", name, node, describe))

    def reviewer(state: ReviewState) -> str:
        return (state.get("reviewer") or {}).get("reviewer_name") or "nobody"

    add("route_event", route_event_node, lambda s: f"Picked up PR #{s['pr_number']}, {s['pr_title']}.")
    add("assign_reviewer", assign_reviewer_node, lambda s: (
        f"Assigned {reviewer(s)} to PR #{s['pr_number']}, matched on skills and free time."))
    add("notify_reviewer", notify_reviewer_node, lambda s: f"Messaged {reviewer(s)} on Slack.")
    add("sync_integrations", sync_integrations_node, lambda s: (
        f"Linked PR #{s['pr_number']} to ticket {s.get('jira_ticket_key') or 'none'}."))
    add("save_state", save_state_node, lambda s: f"PR #{s['pr_number']} is waiting for review by {reviewer(s)}.")
    add("handle_approval", handle_approval_node, lambda s: (
        f"PR #{s['pr_number']} was approved. Deployment of {s['service_name']} requested."))
    add("handle_changes", handle_changes_node, lambda s: (
        f"{reviewer(s)} asked for changes on PR #{s['pr_number']}. Told the author."))
    add("error_handler", error_handler_node, lambda s: "Review stopped because of an error.")

    graph.set_entry_point("route_event")
    graph.add_conditional_edges("route_event", route_by_event, {"assign": "assign_reviewer", "approve": "handle_approval", "changes": "handle_changes"})
    graph.add_conditional_edges("assign_reviewer", should_continue, {"continue": "notify_reviewer", "error_handler": "error_handler"})
    graph.add_conditional_edges("notify_reviewer", should_continue, {"continue": "sync_integrations", "error_handler": "error_handler"})
    graph.add_conditional_edges("sync_integrations", should_continue, {"continue": "save_state", "error_handler": "error_handler"})
    graph.add_edge("save_state", END)
    graph.add_edge("handle_approval", END)
    graph.add_edge("handle_changes", END)
    graph.add_edge("error_handler", END)

    return graph.compile()


async def run_review(event: dict[str, Any]) -> ReviewState:
    payload = event.get("payload", event)
    pr_author = payload.get("pr_author", {})

    initial: ReviewState = {
        "pr_number": payload.get("pr_number", 0),
        "pr_title": payload.get("pr_title", ""),
        "pr_url": payload.get("pr_url", ""),
        "pr_author_login": pr_author.get("login", "") if isinstance(pr_author, dict) else str(pr_author),
        "pr_author_slack_id": pr_author.get("slack_id", "") if isinstance(pr_author, dict) else "",
        "repo_full_name": payload.get("repo_full_name", ""),
        "commit_id": payload.get("commit_id", ""),
        "head_sha": payload.get("head_sha", ""),
        "service_name": payload.get("service_name", ""),
        "jira_ticket_key": payload.get("jira_ticket_key"),
        "notion_page_id": None,
        "files_changed": payload.get("files_changed", []),
        "reviewer": None,
        "event_type": event.get("event_type", "pr.opened"),
        "changes_requested": payload.get("changes_requested", False),
        "review_comment": payload.get("review_comment", ""),
        "retry_count": 0,
        "error": None,
    }

    app = compile()
    return await app.ainvoke(initial)


def handle_event(event: dict[str, Any]) -> None:
    """Run the review agent for one event."""
    result = asyncio.run(run_review(event))
    if result.get("error"):
        # Raising hands the event to the consumer's retry and dead letter queue.
        raise RuntimeError(result["error"])


if __name__ == "__main__":
    from shared.kafka_utils import KaosConsumer

    logger.info("Starting Review Agent consumer...")

    REVIEW_TOPICS = ["pr.opened", "pr.reviewed", "pr.approved"]

    KaosConsumer(topic=REVIEW_TOPICS, group_id="artilery-review-agent").consume(handle_event)
