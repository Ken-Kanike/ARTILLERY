"""
Artilery Ops Agent — Deployment Monitor & AI Diagnostics.

LangGraph state machine that:
1. Listens for deploy.triggered → triggers CodeDeploy
2. Listens for deploy.failed → fetches logs → AI diagnosis → notify → rollback/escalate
3. Listens for deploy.succeeded → resolves Jira/Notion → success DM

Uses AWS Bedrock (Claude 3 Sonnet) for failure diagnosis.
Escalates to team lead after 3 consecutive failures.

Entrypoint: python -m agents.ops.agent
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional, TypedDict

from langgraph.graph import END, StateGraph

from agents.ops import tools as ops_tools
from shared.backends import get_graph, get_state
from shared.config import get_settings
from shared.trace import traced

logger = logging.getLogger("artilery.ops.agent")
LOG_FORMAT = "%(asctime)s | %(name)s | %(levelname)s | %(message)s"
logging.basicConfig(format=LOG_FORMAT, level=logging.INFO)


class OpsState(TypedDict):
    event_type: str
    deployment_id: str
    application_name: str
    deployment_group: str
    github_repo: str
    commit_id: str
    pr_number: int
    service_name: str
    developer_slack_id: str
    team_lead_slack_id: str
    jira_ticket_key: str
    notion_page_id: Optional[str]
    error_logs: Optional[str]
    diagnosis: Optional[dict[str, Any]]
    failure_count: int
    deploy_start_time: str
    slack_notified: bool
    rolled_back: bool
    error: Optional[str]


# ── Nodes ────────────────────────────────────────────────────────────────────

async def route_event_node(state: OpsState) -> OpsState:
    """Route based on event_type."""
    logger.info("OPS | Routing event | type=%s | deployment=%s", state["event_type"], state.get("deployment_id", ""))
    return state


async def trigger_deploy_node(state: OpsState) -> OpsState:
    """Trigger a CodeDeploy deployment."""
    logger.info("OPS | Entering trigger_deploy_node | service=%s", state["service_name"])
    if not state.get("github_repo") or not state.get("commit_id"):
        error = "deploy.triggered event has no github_repo or commit_id"
        logger.error("OPS | %s | service=%s", error, state["service_name"])
        return {**state, "error": error}
    try:
        result = await ops_tools.trigger_codedeploy(
            application_name=state.get("application_name") or state["service_name"],
            deployment_group=state.get("deployment_group") or f"{state['service_name']}-group",
            github_repo=state.get("github_repo", ""),
            commit_id=state.get("commit_id", ""),
            pr_number=state.get("pr_number", 0),
        )
        return {**state, "deployment_id": result["deployment_id"], "error": None}
    except Exception as exc:
        logger.error("OPS | CodeDeploy trigger failed | error=%s", exc)
        return {**state, "error": str(exc)}


async def fetch_logs_node(state: OpsState) -> OpsState:
    """Fetch deployment failure logs from CloudWatch."""
    logger.info("OPS | Entering fetch_logs_node | deployment=%s", state["deployment_id"])
    try:
        if state.get("error_logs"):  # the event already carried them
            return {**state, "error": None}
        logs = await ops_tools.fetch_cloudwatch_logs(state["deployment_id"], state["service_name"])
        return {**state, "error_logs": logs, "error": None}
    except Exception as exc:
        logger.error("OPS | Log fetch failed | error=%s", exc)
        return {**state, "error_logs": f"Log fetch failed: {exc}", "error": str(exc)}


async def diagnose_node(state: OpsState) -> OpsState:
    """AI-diagnose the failure using Bedrock."""
    logger.info("OPS | Entering diagnose_node | deployment=%s", state["deployment_id"])
    try:
        diagnosis = await ops_tools.diagnose_with_bedrock(
            deployment_id=state["deployment_id"],
            error_logs=state.get("error_logs", ""),
            service_name=state["service_name"],
        )

        # Store deployment log in S3
        if not get_settings().SANDBOX:
            try:
                from shared.s3_utils import S3Client
                s3 = S3Client()
                s3.store_deployment_log(state["deployment_id"], state.get("error_logs", ""))
            except Exception:
                pass

        return {**state, "diagnosis": diagnosis, "error": None}
    except Exception as exc:
        logger.error("OPS | Diagnosis failed | error=%s", exc)
        return {**state, "diagnosis": {"root_cause": str(exc), "confidence": 0.0}, "error": str(exc)}


async def notify_failure_node(state: OpsState) -> OpsState:
    """Notify the developer and ops channel about the failure."""
    logger.info("OPS | Entering notify_failure_node | deployment=%s", state["deployment_id"])
    diagnosis = state.get("diagnosis", {})

    # Notify ops channel
    await ops_tools.notify_ops_channel(
        service_name=state["service_name"],
        deployment_id=state["deployment_id"],
        root_cause=diagnosis.get("root_cause", "Unknown"),
        remediation=diagnosis.get("remediation", ""),
        jira_ticket_key=state.get("jira_ticket_key"),
    )

    # Notify developer
    if state.get("developer_slack_id"):
        await ops_tools.notify_developer_failure(
            developer_slack_id=state["developer_slack_id"],
            deployment_id=state["deployment_id"],
            service_name=state["service_name"],
            root_cause=diagnosis.get("root_cause", "Unknown"),
            suggested_fix=diagnosis.get("remediation", ""),
            action_items=diagnosis.get("action_items", []),
            jira_ticket_key=state.get("jira_ticket_key"),
        )

    # Auto-rollback if confidence is high enough
    rolled_back = False
    if diagnosis.get("auto_fixable") and diagnosis.get("confidence", 0) >= 0.8:
        logger.info("OPS | Auto-rollback triggered | confidence=%.2f", diagnosis["confidence"])
        rollback = await ops_tools.trigger_rollback(state["deployment_id"], state["service_name"])
        rolled_back = rollback["status"] == "rollback_triggered"

    return {**state, "slack_notified": True, "rolled_back": rolled_back, "failure_count": state.get("failure_count", 0) + 1}


async def escalate_node(state: OpsState) -> OpsState:
    """Escalate to team lead after 3+ failures."""
    logger.info("OPS | Entering escalate_node | failures=%d", state["failure_count"])

    if state.get("team_lead_slack_id"):
        await ops_tools.escalate_to_lead(
            team_lead_slack_id=state["team_lead_slack_id"],
            developer_name=state.get("developer_slack_id", "unknown"),
            service_name=state["service_name"],
            deployment_id=state["deployment_id"],
            failure_count=state["failure_count"],
            jira_ticket_key=state.get("jira_ticket_key"),
        )

    return state


async def resolve_node(state: OpsState) -> OpsState:
    """Resolve Jira, Notion, and send success notification."""
    logger.info("OPS | Entering resolve_node | deployment=%s", state["deployment_id"])

    # Calculate deployment duration
    duration = 0
    if state.get("deploy_start_time"):
        try:
            from datetime import datetime, timezone
            start = datetime.fromisoformat(state["deploy_start_time"])
            duration = int((datetime.now(timezone.utc) - start).total_seconds())
        except Exception:
            pass

    # Resolve Jira
    if state.get("jira_ticket_key"):
        await ops_tools.resolve_jira_ticket(
            jira_ticket_key=state["jira_ticket_key"],
            deployment_id=state["deployment_id"],
            duration_seconds=duration,
        )

    # Resolve Notion
    if state.get("notion_page_id"):
        await ops_tools.resolve_notion_page(state["notion_page_id"])

    # Send success notification
    if state.get("developer_slack_id"):
        await ops_tools.notify_success(
            developer_slack_id=state["developer_slack_id"],
            service_name=state["service_name"],
            deployment_id=state["deployment_id"],
            jira_ticket_key=state.get("jira_ticket_key"),
            duration_seconds=duration,
        )

    # Publish ticket.resolved event
    await ops_tools.publish_deploy_event(
        topic="ticket.resolved",
        deployment_id=state["deployment_id"],
        payload={
            "deployment_id": state["deployment_id"],
            "service_name": state["service_name"],
            "jira_ticket_key": state.get("jira_ticket_key", ""),
            "duration_seconds": duration,
        },
    )

    return {**state, "error": None}


async def error_handler_node(state: OpsState) -> OpsState:
    """Handle errors with logging and alerting."""
    logger.error("OPS | Error handler | deployment=%s | error=%s", state.get("deployment_id"), state.get("error"))
    return state


# ── Routing Logic ────────────────────────────────────────────────────────────

def route_by_event_type(state: OpsState) -> str:
    et = state.get("event_type", "")
    if et == "deploy.triggered":
        return "trigger_deploy"
    elif et == "deploy.failed":
        return "fetch_logs"
    elif et == "deploy.succeeded":
        return "resolve"
    return "error_handler"


def route_after_failure(state: OpsState) -> str:
    if state.get("failure_count", 0) >= 3:
        return "escalate"
    return "__end__"


# ── Graph ────────────────────────────────────────────────────────────────────

def compile() -> Any:
    graph = StateGraph(OpsState)

    def add(name: str, node: Any, describe: Any) -> None:
        graph.add_node(name, traced("ops", name, node, describe))

    def diagnosis(state: OpsState) -> str:
        found = state["diagnosis"] or {}
        source = "Known pattern" if found.get("engine") == "rules" else "AI"
        return f"{source} diagnosis of {state['service_name']}, {round(found.get('confidence', 0) * 100)}% sure: {found.get('root_cause')}"

    def outcome(state: OpsState) -> str:
        if state["rolled_back"]:
            return "Rolled back automatically."
        if (state["diagnosis"] or {}).get("confidence", 0) >= 0.8:
            return "The cause is clear, but the fix needs a person, so nothing was rolled back."
        return "Not sure enough to roll back, so a person decides."

    add("route_event", route_event_node, lambda s: f"Picked up {s['event_type']} for {s['service_name']}.")
    add("trigger_deploy", trigger_deploy_node, lambda s: (
        f"Started deployment {s['deployment_id']} of {s['service_name']} at {s['commit_id'][:7]}."))
    add("fetch_logs", fetch_logs_node, lambda s: (
        f"Read {len((s['error_logs'] or '').splitlines())} log lines from {s['deployment_id']}."))
    add("diagnose", diagnose_node, diagnosis)
    add("notify_failure", notify_failure_node, lambda s: (
        f"Told the developer and the ops channel. {outcome(s)}"))
    add("escalate", escalate_node, lambda s: (
        f"{s['service_name']} failed {s['failure_count']} times in a row. Escalated to the team lead."))
    add("resolve", resolve_node, lambda s: (
        f"{s['service_name']} is live. Resolved ticket {s.get('jira_ticket_key') or 'none'}."))
    add("error_handler", error_handler_node, lambda s: "Stopped because of an unknown event.")

    graph.set_entry_point("route_event")

    graph.add_conditional_edges("route_event", route_by_event_type, {
        "trigger_deploy": "trigger_deploy",
        "fetch_logs": "fetch_logs",
        "resolve": "resolve",
        "error_handler": "error_handler",
    })

    graph.add_edge("trigger_deploy", END)
    graph.add_edge("fetch_logs", "diagnose")
    graph.add_edge("diagnose", "notify_failure")

    graph.add_conditional_edges("notify_failure", route_after_failure, {
        "escalate": "escalate",
        "__end__": END,
    })

    graph.add_edge("escalate", END)
    graph.add_edge("resolve", END)
    graph.add_edge("error_handler", END)

    return graph.compile()


async def run_ops(event: dict[str, Any]) -> dict[str, Any]:
    """Run the Ops Agent for a single event."""
    payload = event.get("payload", event)

    initial: OpsState = {
        "event_type": event.get("event_type", payload.get("event_type", "")),
        "deployment_id": payload.get("deployment_id", ""),
        "application_name": payload.get("application_name", ""),
        "deployment_group": payload.get("deployment_group", ""),
        "github_repo": payload.get("github_repo", ""),
        "commit_id": payload.get("commit_id", ""),
        "pr_number": payload.get("pr_number", 0),
        "service_name": payload.get("service_name", ""),
        "developer_slack_id": payload.get("developer_slack_id", ""),
        "team_lead_slack_id": payload.get("team_lead_slack_id", ""),
        "jira_ticket_key": payload.get("jira_ticket_key", ""),
        "notion_page_id": payload.get("notion_page_id"),
        "error_logs": payload.get("error_message", None),
        "diagnosis": None,
        "failure_count": payload.get("failure_count", 0),
        "deploy_start_time": payload.get("deploy_start_time", ""),
        "slack_notified": False,
        "rolled_back": False,
        "error": None,
    }

    app = compile()
    return await app.ainvoke(initial)


def handle_event(event: dict[str, Any]) -> None:
    """Run the ops agent for one event, adding who to tell and the failure streak."""
    payload = dict(event["payload"])
    kind = event["event_type"]
    service = payload.get("service_name", "")
    state = get_state()
    streak_id = f"failures#{service}"

    if kind in ("deploy.failed", "deploy.succeeded"):
        graph = get_graph()
        try:
            owner = graph.get_service_owner(service)
        finally:
            graph.close()
        payload.setdefault("developer_slack_id", owner.get("slack_user_id", ""))
        payload.setdefault("team_lead_slack_id", owner.get("slack_channel_id", ""))
    if kind == "deploy.failed":
        saved = state.get_agent_checkpoint(streak_id)
        payload["failure_count"] = int(saved["data"].get("count", 0)) if saved else 0

    result = asyncio.run(run_ops({**event, "payload": payload}))
    if result.get("error"):
        raise RuntimeError(result["error"])

    if kind == "deploy.failed":
        state.save_agent_checkpoint(streak_id, {"count": result["failure_count"]})
        if get_settings().SANDBOX:
            from shared import pg
            pg.save_artifact("deploy", result["deployment_id"], {"diagnosis": result["diagnosis"]})
    elif kind == "deploy.succeeded":
        state.save_agent_checkpoint(streak_id, {"count": 0})
    elif kind == "deploy.triggered" and get_settings().SANDBOX:
        from shared.sandbox import report_deployment
        report_deployment(result)


if __name__ == "__main__":
    from shared.kafka_utils import KaosConsumer

    logger.info("Starting Ops Agent consumer...")

    OPS_TOPICS = ["deploy.triggered", "deploy.failed", "deploy.succeeded"]

    KaosConsumer(topic=OPS_TOPICS, group_id="artilery-ops-agent").consume(handle_event)
