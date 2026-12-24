"""In-memory version of Neo4jClient, for hosting without a Neo4j server."""

from __future__ import annotations

import os
from typing import Any, Optional

from shared import org
from shared.neo4j_utils import EXT_TO_SKILL


class MemoryGraph:
    """Answers the same questions as Neo4jClient from the data in shared/org.py."""

    def close(self) -> None:
        pass

    @staticmethod
    def _service(name: str) -> Optional[dict[str, Any]]:
        return next((s for s in org.SERVICES if s["name"].lower() == name.lower()), None)

    @staticmethod
    def _team(name: str) -> list[dict[str, Any]]:
        return [d for d in org.DEVELOPERS if d["team"].lower() == name.lower()]

    @staticmethod
    def _on_call_ids(service: Optional[str] = None) -> list[str]:
        return [a["developer_id"] for a in org.ON_CALL_ASSIGNMENTS if service in (None, a["service_name"])]

    def get_service_owner(self, service_name: str) -> dict[str, Any]:
        service = self._service(service_name)
        if not service:
            return {}
        members = self._team(service["owner_team"])
        on_call = self._on_call_ids(service["name"])
        dev = next((d for d in members if d["id"] in on_call), members[0])
        team = next(t for t in org.TEAMS if t["name"] == service["owner_team"])
        return {
            "developer_name": dev["name"], "developer_id": dev["id"],
            "slack_user_id": dev["slack_user_id"], "jira_account_id": dev["jira_account_id"],
            "email": dev["email"], "team_name": team["name"], "slack_channel_id": team["slack_channel_id"],
        }

    def get_reviewer_for_service(
        self, service_name: str, exclude_developer_id: str, file_extensions: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        service = self._service(service_name)
        if not service:
            return {}
        wanted = {EXT_TO_SKILL[e] for e in file_extensions or [] if e in EXT_TO_SKILL} or {"Python"}
        on_call = self._on_call_ids()

        def score(dev: dict[str, Any]) -> int:
            busy = dev["id"] in on_call
            return 2 * len(wanted & set(dev["skills"])) + (0 if busy else 1) + on_call.count(dev["id"])

        candidates = [
            d for d in self._team(service["owner_team"])
            if exclude_developer_id not in (d["id"], d["slack_user_id"])
        ]
        if not candidates:
            return {}
        best = max(candidates, key=score)
        return {
            "reviewer_name": best["name"], "reviewer_id": best["id"],
            "reviewer_slack_id": best["slack_user_id"], "reviewer_jira_id": best["jira_account_id"],
            "reviewer_email": best["email"], "team_name": service["owner_team"], "score": score(best),
        }

    def list_services(self) -> list[dict[str, Any]]:
        names = {d["id"]: d["name"] for d in org.DEVELOPERS}
        return [{
            "name": s["name"],
            "dependencies": [d["to"] for d in org.SERVICE_DEPENDENCIES if d["from"] == s["name"]],
            "oncall": [names[i] for i in self._on_call_ids(s["name"])],
            "teams": [s["owner_team"]],
        } for s in org.SERVICES]

    def list_teams(self) -> list[dict[str, Any]]:
        return [{
            "name": t["name"],
            "members": [{k: d[k] for k in ("name", "email", "skills")} for d in self._team(t["name"])],
            "services": [s["name"] for s in org.SERVICES if s["owner_team"] == t["name"]],
        } for t in org.TEAMS]

    def list_on_call(self) -> list[dict[str, Any]]:
        start, end = org.on_call_window()
        devs = {d["id"]: d for d in org.DEVELOPERS}
        return [{
            "developer": devs[a["developer_id"]]["name"], "email": devs[a["developer_id"]]["email"],
            "service": a["service_name"], "team": devs[a["developer_id"]]["team"],
            "start_date": start, "end_date": end,
        } for a in org.ON_CALL_ASSIGNMENTS]
