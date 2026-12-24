"""Clients for outside services. In sandbox mode these are simulated."""

from __future__ import annotations

from typing import Any

from shared.config import get_settings


def slack_client() -> Any:
    settings = get_settings()
    if settings.SANDBOX:
        from shared.sandbox import SandboxSlack
        return SandboxSlack()
    from slack_sdk import WebClient
    return WebClient(token=settings.SLACK_BOT_TOKEN)


def jira_client() -> Any:
    settings = get_settings()
    if settings.SANDBOX:
        from shared.sandbox import SandboxJira
        return SandboxJira()
    from atlassian import Jira
    return Jira(url=settings.JIRA_URL, username=settings.JIRA_USERNAME, password=settings.JIRA_API_TOKEN)


def notion_client() -> Any:
    settings = get_settings()
    if settings.SANDBOX:
        from shared.sandbox import SandboxNotion
        return SandboxNotion()
    from notion_client import Client
    return Client(auth=settings.NOTION_TOKEN)


def codedeploy_client() -> Any:
    settings = get_settings()
    if settings.SANDBOX:
        from shared.sandbox import SandboxCodeDeploy
        return SandboxCodeDeploy()
    import boto3
    return boto3.client(
        "codedeploy", region_name=settings.AWS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
    )
