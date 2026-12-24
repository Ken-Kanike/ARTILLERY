"""
Artilery — Simulated Jira, Notion, Slack and CodeDeploy.

The agents call these exactly as they would call the real clients. Results are
stored per visitor session, so nothing leaves the app.
"""

from __future__ import annotations

import re
import secrets
from types import SimpleNamespace
from typing import Any

from shared import context, pg

# What a deployment prints when it goes wrong, by scenario.
FAILURE_LOGS: dict[str, str] = {
    "port_conflict": (
        "[deploy] starting container {service}:{commit}\n"
        "INFO  booting HTTP server\n"
        "ERROR listen tcp 0.0.0.0:8080: bind: address already in use\n"
        "[deploy] health check GET /healthz failed: connection refused (5/5)\n"
        "[deploy] container exited with code 1"
    ),
    "missing_config": (
        "[deploy] starting container {service}:{commit}\n"
        "INFO  loading configuration\n"
        "ERROR KeyError: 'DATABASE_URL'\n"
        "FATAL required environment variable DATABASE_URL is not set\n"
        "[deploy] container exited with code 1"
    ),
    "out_of_memory": (
        "[deploy] starting container {service}:{commit}\n"
        "INFO  warming cache: 48210 entries\n"
        "WARN  heap usage 497MiB of 512MiB\n"
        "[kubelet] container terminated: OOMKilled (exit code 137)\n"
        "[deploy] rollout stalled: 0 of 3 replicas ready"
    ),
    "bad_migration": (
        "[deploy] running migrations for {service}:{commit}\n"
        "INFO  applying 0042_add_status_column\n"
        'ERROR psycopg.errors.NotNullViolation: column "status" of relation "orders" contains null values\n'
        "[deploy] migration failed, release aborted"
    ),
}

FAULTS = ("notion_once", "jira_down")


class SandboxError(RuntimeError):
    """An outage the visitor asked for."""


class SandboxSlack:
    def conversations_open(self, users: list[str]) -> dict[str, Any]:
        return {"channel": {"id": users[0]}}

    def chat_postMessage(self, channel: str, text: str, blocks: Any = None) -> dict[str, Any]:  # noqa: N802
        number = pg.next_number("slack", 1)
        lines = []
        for block in blocks or []:
            body = block.get("text")
            if isinstance(body, dict):
                lines.append(body["text"])
        pg.save_artifact("slack", f"{number:06d}", {"channel": channel, "text": text, "lines": lines})
        return {"ok": True, "ts": str(number)}


class SandboxJira:
    def create_issue(self, fields: dict[str, Any]) -> dict[str, str]:
        if context.fault.get() == "jira_down":
            raise SandboxError("Jira returned 503 Service Unavailable")
        number = pg.next_number("jira", 1)
        key = f"{fields['project']['key']}-{number}"
        pg.save_artifact("jira", key, {
            "summary": fields["summary"],
            "type": fields["issuetype"]["name"],
            "priority": fields.get("priority", {}).get("name", "Medium"),
            "status": "Open",
            "comments": [],
        })
        return {"key": key, "id": str(number)}

    def issue(self, key: str) -> dict[str, Any]:
        issue = pg.get_artifact("jira", key)
        if issue is None:
            raise KeyError(key)
        return issue

    def issue_add_comment(self, key: str, comment: str) -> None:
        pg.save_artifact("jira", key, {"comments": [*self.issue(key).get("comments", []), comment]})

    def get_issue_transitions(self, key: str) -> list[dict[str, str]]:
        return [{"name": name} for name in ("Approved", "Changes Requested", "Resolved")]

    def set_issue_status(self, key: str, status: str) -> None:
        pg.save_artifact("jira", key, {"status": status})


class SandboxNotion:
    def __init__(self) -> None:
        self.pages = SimpleNamespace(create=self._create, update=self._update)
        self.blocks = SimpleNamespace(children=SimpleNamespace(append=lambda **_: None))

    @staticmethod
    def _create(parent: Any, properties: dict[str, Any], children: Any = None) -> dict[str, str]:
        if context.fault.get() == "notion_once" and pg.PgState().save_idempotency_key(
            f"fault#{context.correlation_id.get()}"
        ):
            raise SandboxError("Notion timed out after 10s")
        page_id = f"page-{pg.next_number('notion', 1)}"
        pg.save_artifact("notion", page_id, {
            "title": properties["Name"]["title"][0]["text"]["content"],
            "status": properties["Status"]["select"]["name"],
        })
        return {"id": page_id, "url": f"https://notion.example.com/{page_id}"}

    @staticmethod
    def _update(page_id: str, properties: dict[str, Any]) -> None:
        pg.save_artifact("notion", page_id, {"status": properties["Status"]["select"]["name"]})


class SandboxCodeDeploy:
    def create_deployment(self, applicationName: str, revision: dict[str, Any], **_: Any) -> dict[str, str]:  # noqa: N803
        deployment_id = f"d-{secrets.token_hex(4).upper()}"
        pg.save_artifact("deploy", deployment_id, {
            "service": applicationName,
            "commit": revision["gitHubLocation"]["commitId"],
            "status": "running",
        })
        return {"deploymentId": deployment_id}

    def stop_deployment(self, deploymentId: str, autoRollbackEnabled: bool) -> None:  # noqa: N803
        pg.save_artifact("deploy", deploymentId, {"status": "rolled back"})


def plan_deploy(commit: str, scenario: str, log: str = "") -> None:
    """Decide in advance how the deployment of a commit will turn out."""
    pg.PgState().save_agent_checkpoint(f"scenario#{commit}", {"scenario": scenario, "log": log})


def report_deployment(state: dict[str, Any]) -> None:
    """Play the part of AWS: announce how a triggered deployment ended."""
    from shared.kafka_utils import KaosProducer

    commit = state["commit_id"]
    saved = pg.PgState().get_agent_checkpoint(f"scenario#{commit}")
    plan = saved["data"] if saved else {"scenario": "healthy"}
    failed = plan["scenario"] != "healthy"
    payload = {
        "deployment_id": state["deployment_id"],
        "service_name": state["service_name"],
        "commit_id": commit,
        "pr_number": state["pr_number"],
        "jira_ticket_key": state.get("jira_ticket_key") or "",
        "notion_page_id": state.get("notion_page_id"),
    }
    if failed:
        log = plan.get("log") or FAILURE_LOGS[plan["scenario"]].format(
            service=state["service_name"].lower(), commit=commit[:7])
        payload["error_message"] = log
        pg.save_artifact("deploy", state["deployment_id"], {"log": log})
    pg.save_artifact("deploy", state["deployment_id"], {
        "status": "failed" if failed else "succeeded", "pr_number": state["pr_number"],
    })
    pg.save_artifact("pr", str(state["pr_number"]), {"status": "deploy failed" if failed else "deployed"})
    with KaosProducer() as producer:
        producer.publish("deploy.failed" if failed else "deploy.succeeded", key=str(state["pr_number"]), value=payload)


# ── Redaction ────────────────────────────────────────────────────────────────

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghs|ghu|github_pat|glpat|xox[abeoprs]|ntn|secret|ATATT)[-_][\w-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[\w-]{30,}"),
    re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+"),
    re.compile(r"(?<=://)[^/\s:@]*:[^/\s@]+(?=@)"),
    re.compile(r"(?i)(?<=bearer )[\w.~+/-]{8,}=*"),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
]
_ASSIGNMENT = re.compile(
    r"(?i)([\w-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[\w-]*[\"']?\s*[=:]\s*)([\"']?)[^\s\"',;]+"
)


def redact(text: str) -> str:
    """Remove likely credentials and email addresses from text a visitor pasted."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[removed]", text)
    return _ASSIGNMENT.sub(r"\1\2[removed]", text)
