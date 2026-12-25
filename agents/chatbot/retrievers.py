"""
Artilery Chatbot — Retriever Functions.

Provides data-source-specific retrieval for the RAG pipeline:
- retrieve_from_neo4j: Cypher queries based on intent + entities
- retrieve_from_dynamo: DynamoDB state lookups
- retrieve_from_vector_store: ChromaDB similarity search
"""

from __future__ import annotations

import logging
import re
from typing import Any

from shared.config import get_settings

logger = logging.getLogger("artilery.chatbot.retrievers")


async def retrieve_from_neo4j(question: str, intent: str, entities: dict[str, Any]) -> str:
    """Answer ownership, on-call, team and dependency questions from the graph."""
    from shared.backends import get_graph

    graph = get_graph()
    service = str(entities.get("service_name") or "").lower()
    team = str(entities.get("team_name") or "").lower()
    try:
        if intent == "on_call":
            rows = [r for r in graph.list_on_call() if service in ("", r["service"].lower())]
            lines = [f"{r['developer']} is on call for {r['service']} (team {r['team']}), {r['start_date']} to {r['end_date']}." for r in rows]
        elif intent == "team_info":
            lines = []
            for t in graph.list_teams():
                if team in ("", t["name"].lower()):
                    lines.append(f"Team {t['name']} owns {', '.join(t['services'])}. Members:")
                    lines += [f"- {m['name']}: {', '.join(m['skills'])}" for m in t["members"]]
        else:
            lines = [
                f"{s['name']} is owned by team {', '.join(s['teams'])}. On call: {', '.join(s['oncall']) or 'nobody'}. "
                f"Depends on: {', '.join(s['dependencies']) or 'nothing'}."
                for s in graph.list_services() if service in ("", s["name"].lower())
            ]
        return "\n".join(lines) or "The organization graph has no match for that name."
    except Exception as exc:
        logger.warning("RETRIEVER | Graph failed | error=%s", exc)
        return "Unable to query the knowledge graph at this time."
    finally:
        graph.close()


async def retrieve_from_dynamo(question: str, intent: str, entities: dict[str, Any]) -> str:
    """Retrieve state from DynamoDB based on intent and entities."""
    from shared.backends import get_state

    dynamo = get_state()

    try:
        if intent == "pr_status":
            pr_number = entities.get("pr_number")
            if not pr_number:
                pr_match = re.search(r"#?(\d+)", question)
                if pr_match:
                    pr_number = int(pr_match.group(1))

            if pr_number:
                state = dynamo.find_pr_state(int(pr_number))
                if state:
                    return (
                        f"PR #{pr_number}: {state.get('pr_title', 'N/A')}\n"
                        f"  Status: {state.get('status', 'unknown')}\n"
                        f"  Reviewer: {state.get('reviewer_name', 'not assigned')}\n"
                        f"  Service: {state.get('service_name', 'N/A')}\n"
                        f"  Jira: {state.get('jira_ticket_key', 'N/A')}"
                    )
                return f"No state found for PR #{pr_number}."

        elif intent == "deployment_history":
            dep_id = entities.get("deployment_id")
            if dep_id:
                state = dynamo.get_deployment(dep_id)
                if state:
                    return (
                        f"Deployment {dep_id}:\n"
                        f"  Status: {state.get('status', 'unknown')}\n"
                        f"  Service: {state.get('service_name', 'N/A')}\n"
                        f"  Updated: {state.get('updated_at', 'N/A')}"
                    )
                return f"No state found for deployment {dep_id}."

    except Exception as exc:
        logger.warning("RETRIEVER | DynamoDB failed | error=%s", exc)

    return "No relevant state data found."


async def retrieve_from_vector_store(question: str, entities: dict[str, Any]) -> str:
    """Search ChromaDB for semantically similar events and logs."""
    from shared import pg
    if pg.enabled():
        if re.search(r"\b(deploy|rollback|rolled back)", question, re.I):
            wants_cause = bool(re.search(r"\b(why|fail|cause|wrong|broke)", question, re.I))
            found = pg.recent_deployments(only_failures=wants_cause)
            if found:
                return "\n".join(f"- {line}" for line in found)
            return "No failed deployments in this session." if wants_cause else "No deployments in this session yet."
        if re.search(r"\b(wrong|fail\w*|broke\w*|errors?|problems?|crash\w*|cause\w*)\b", question, re.I):
            found = pg.recent_problems()
            return "\n".join(["Newest first:", *(f"- {line}" for line in found)]) if found else "Nothing has failed in this session."
        return "\n".join(f"- {line}" for line in pg.search_activity(question, entities.get("service_name")))

    from shared.vector_store import VectorStore

    vs = VectorStore(collection_name="event_logs")

    try:
        # Build filter from entities
        where_filter = None
        service = entities.get("service_name")
        if service:
            where_filter = {"service_name": service}

        results = vs.similarity_search(query=question, k=5, filter=where_filter)

        if not results:
            return "No relevant events found in the event log archive."

        lines = ["Relevant events from the archive:"]
        for i, r in enumerate(results, 1):
            score = f"{r['score']:.2f}" if r.get("score") else "N/A"
            lines.append(f"  {i}. [score={score}] {r['text'][:200]}")

        return "\n".join(lines)

    except Exception as exc:
        logger.warning("RETRIEVER | Vector search failed | error=%s", exc)
        return "Vector search is currently unavailable."
