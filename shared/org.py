"""The fictional organization used for the demo. No real people or accounts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

TEAMS = [
    {"id": "team-backend", "name": "Backend", "slack_channel_id": "#team-backend"},
    {"id": "team-platform", "name": "Platform", "slack_channel_id": "#team-platform"},
    {"id": "team-frontend", "name": "Frontend", "slack_channel_id": "#team-frontend"},
]


def _developer(number: int, name: str, team: str, skills: list[str]) -> dict:
    handle = name.lower().replace(" ", ".")
    return {
        "id": f"dev-{number:03d}", "name": name, "slack_user_id": f"@{handle}",
        "email": f"{handle}@example.com", "jira_account_id": f"demo-{number:03d}",
        "team": team, "skills": skills,
    }


DEVELOPERS = [
    _developer(1, "Kabir Rao", "Backend", ["Python", "Kafka", "PostgreSQL"]),
    _developer(2, "Arjun Mehta", "Backend", ["Python", "Java", "Redis"]),
    _developer(3, "Priya Sharma", "Platform", ["DevOps", "Terraform", "AWS", "Python"]),
    _developer(4, "Rohan Desai", "Platform", ["DevOps", "Kubernetes", "Go"]),
    _developer(5, "Ananya Iyer", "Frontend", ["TypeScript", "React", "GraphQL"]),
    _developer(6, "Vikram Joshi", "Frontend", ["TypeScript", "Vue", "CSS"]),
    _developer(7, "Neha Kulkarni", "Backend", ["Python", "Java", "Kafka", "DevOps"]),
    _developer(8, "Aditya Patel", "Platform", ["DevOps", "AWS", "Python", "Terraform"]),
]


def _service(slug: str, name: str, component: str, team: str) -> dict:
    return {
        "id": f"svc-{slug}", "name": name, "repo_url": f"https://git.example.com/acme/{slug}-service",
        "jira_component": component, "owner_team": team,
    }


SERVICES = [
    _service("payment", "PaymentService", "Payments", "Backend"),
    _service("auth", "AuthService", "Authentication", "Backend"),
    _service("notification", "NotificationService", "Notifications", "Platform"),
    _service("gateway", "APIGateway", "Gateway", "Platform"),
    _service("user", "UserService", "Users", "Frontend"),
]

# On-call: 1 developer per service (current rotation)
ON_CALL_ASSIGNMENTS = [
    {"developer_id": "dev-001", "service_name": "PaymentService"},
    {"developer_id": "dev-002", "service_name": "AuthService"},
    {"developer_id": "dev-003", "service_name": "NotificationService"},
    {"developer_id": "dev-004", "service_name": "APIGateway"},
    {"developer_id": "dev-005", "service_name": "UserService"},
]

SERVICE_DEPENDENCIES = [
    {"from": "APIGateway", "to": "AuthService"},
    {"from": "APIGateway", "to": "PaymentService"},
    {"from": "APIGateway", "to": "UserService"},
    {"from": "PaymentService", "to": "AuthService"},
    {"from": "NotificationService", "to": "UserService"},
]


def on_call_window() -> tuple[str, str]:
    """The current rotation, Monday to Sunday."""
    today = datetime.now(timezone.utc).date()
    monday = today - timedelta(days=today.weekday())
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()
