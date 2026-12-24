"""
Artilery — Core flow tests.

Run the agents against an in-memory DynamoDB (moto) instead of mocking state,
so an event that relies on what an earlier event saved is really exercised.
"""

from __future__ import annotations

import asyncio
import math
from unittest.mock import AsyncMock, MagicMock, patch

import boto3
import httpx
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from agents.chatbot import retrievers
from agents.ops.agent import run_ops
from agents.ops.tools import diagnose_with_bedrock, tidy_diagnosis
from agents.review.agent import run_review
from agents.triage.agent import run_triage
from api.main import app, keep_awake
from shared import context, visitor_keys
from shared.config import ArtilerySettings
from shared.llm import LLMUnavailable, invoke_llm, parse_json_response
from shared.log_rules import diagnose
from shared.providers import PROVIDERS, Connection, ProviderError, clean_base_url, list_models, public_address
from shared.sandbox import redact
from shared.vector_store import VectorStore

PR = {
    "pr_number": 47,
    "pr_title": "Fix payment timeout",
    "pr_url": "https://github.com/acme/payments/pull/47",
    "pr_author": {"login": "alice"},
    "service_name": "PaymentService",
    "repo_full_name": "acme/payments",
    "commit_id": "abc123",
    "head_sha": "abc123",
}


@pytest.fixture
def dynamo():
    settings = ArtilerySettings(
        _env_file=None, ARTILERY_ENV="production", DYNAMODB_ENDPOINT_URL=None,
        DYNAMODB_TABLE_NAME="artilery_state",
        AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
    )
    with mock_aws(), patch("shared.dynamo_utils.get_settings", return_value=settings):
        boto3.client("dynamodb", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test").create_table(
            TableName="artilery_state",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("pk", "sk")],
            BillingMode="PAY_PER_REQUEST",
        )
        yield


@pytest.fixture
def review(dynamo):
    """Run review events with outside services stubbed; exposes what was called."""
    stubs = MagicMock()
    stubs.publish = MagicMock()
    producer = MagicMock()
    producer.return_value.__enter__.return_value.publish = stubs.publish
    producer.return_value.__exit__.return_value = False
    stubs.jira_status = AsyncMock(return_value=True)
    stubs.notify_changes = AsyncMock(return_value=True)
    with (
        patch("agents.review.agent.KaosProducer", producer),
        patch("agents.review.tools.assign_reviewer", AsyncMock(return_value={"reviewer_name": "Bob", "reviewer_slack_id": "U1"})),
        patch("agents.review.tools.notify_reviewer_slack", AsyncMock(return_value=True)),
        patch("agents.review.tools.ensure_jira_ticket", AsyncMock(return_value="ART-9")),
        patch("agents.review.tools.create_notion_tracking_page", AsyncMock(return_value="page-1")),
        patch("agents.review.tools.update_notion_pr_status", AsyncMock(return_value=True)),
        patch("agents.review.tools.update_jira_pr_status", stubs.jira_status),
        patch("agents.review.tools.notify_developer_changes_requested", stubs.notify_changes),
    ):
        stubs.run = lambda kind, **extra: asyncio.run(run_review({"event_type": kind, "payload": {**PR, **extra}}))
        yield stubs


def test_opened_then_approved_deploys_the_right_commit(review) -> None:
    review.run("pr.opened")
    result = review.run("pr.approved")

    assert result["error"] is None
    assert result["reviewer"]["reviewer_name"] == "Bob"
    review.jira_status.assert_awaited_once_with("ART-9", "Approved", PR["pr_url"], "Bob")
    payload = review.publish.call_args.kwargs["value"]
    assert (payload["github_repo"], payload["commit_id"]) == ("acme/payments", "abc123")

    # The published payload must be enough for the Ops agent to deploy.
    trigger = AsyncMock(return_value={"deployment_id": "d-1"})
    with patch("agents.ops.tools.trigger_codedeploy", trigger):
        ops = asyncio.run(run_ops({"event_type": "deploy.triggered", "payload": payload}))
    assert ops["deployment_id"] == "d-1"
    assert trigger.call_args.kwargs["application_name"] == "PaymentService"
    assert trigger.call_args.kwargs["commit_id"] == "abc123"


def test_approval_and_merge_deploy_once(review) -> None:
    review.run("pr.opened")
    review.run("pr.approved")
    review.run("pr.approved", commit_id="merge999")
    assert review.publish.call_count == 1


def test_failed_publish_can_be_retried(review) -> None:
    review.publish.side_effect = [RuntimeError("kafka down"), None]
    assert review.run("pr.approved")["error"] == "kafka down"
    assert review.run("pr.approved")["error"] is None
    assert review.publish.call_count == 2


def test_changes_requested_without_saved_state(review) -> None:
    assert review.run("pr.reviewed", changes_requested=True)["error"] is None
    review.notify_changes.assert_awaited_once()


def test_chatbot_finds_pr_by_number(review) -> None:
    review.run("pr.opened")
    answer = asyncio.run(retrievers.retrieve_from_dynamo("status of PR #47?", "pr_status", {}))
    assert "Fix payment timeout" in answer and "Bob" in answer


def test_deploy_without_commit_is_refused() -> None:
    trigger = AsyncMock()
    with patch("agents.ops.tools.trigger_codedeploy", trigger):
        result = asyncio.run(run_ops({"event_type": "deploy.triggered", "payload": {"service_name": "S"}}))
    assert "commit_id" in result["error"]
    trigger.assert_not_called()


def test_notion_failure_creates_one_jira_ticket() -> None:
    jira = AsyncMock(return_value={"ticket_key": "ART-1", "ticket_url": "u"})
    notion = AsyncMock(side_effect=[RuntimeError("down"), {"page_id": "p", "page_url": "u"}])
    neo4j = MagicMock()
    neo4j.return_value.get_service_owner.return_value = {"slack_user_id": "U1"}
    with (
        patch("agents.triage.agent.get_graph", neo4j),
        patch("agents.triage.tools.create_jira_ticket", jira),
        patch("agents.triage.tools.create_notion_page", notion),
        patch("agents.triage.tools.send_slack_dm", AsyncMock(return_value=True)),
        patch("agents.triage.tools.publish_ticket_created", AsyncMock()),
    ):
        result = asyncio.run(run_triage({"payload": {"bug_id": "B1", "service": "S"}}))
    assert result["kafka_published"] is True
    assert jira.await_count == 1
    assert notion.await_count == 2


@pytest.mark.parametrize("reply", [
    '{"root_cause": "x"}',
    '```json\n{"root_cause": "x"}\n```',
    'Here you go:\n{"root_cause": "x"}\nUse {care}.',
])
def test_llm_json_is_parsed(reply: str) -> None:
    assert parse_json_response(reply) == {"root_cause": "x"}


def test_fenced_diagnosis_is_used() -> None:
    reply = '```json\n{"root_cause": "port in use", "confidence": 0.9}\n```'
    with patch("shared.llm.invoke_llm", AsyncMock(return_value=reply)), patch("shared.s3_utils.S3Client"):
        assert asyncio.run(diagnose_with_bedrock("d-1", "log", "S"))["root_cause"] == "port in use"


def test_fallback_embedding_ranks_shared_words_higher() -> None:
    query, near, far = (VectorStore._hash_embedding(t) for t in (
        "payment timeout", "timeout in payment checkout", "login page colour"))
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))
    assert dot(query, near) > dot(query, far)
    assert all(math.isfinite(x) for x in VectorStore._hash_embedding(""))


def test_webhook_refuses_events_when_secret_missing_in_production() -> None:
    settings = MagicMock(GITHUB_WEBHOOK_SECRET=None, is_local=False)
    with patch("api.routers.github.get_settings", return_value=settings):
        response = TestClient(app).post("/webhook/github", json={}, headers={"X-GitHub-Event": "ping"})
    assert response.status_code == 503


def test_a_failing_key_is_reported_and_then_forgotten_about() -> None:
    connection = Connection(PROVIDERS["groq"], "k" * 20)
    visitor_keys.save("s", connection, ["m"])
    assert visitor_keys.choose("s", connection, "m")
    settings = MagicMock(SANDBOX=True)
    with context.event_context({"session_id": "s", "payload": {}}), patch("shared.llm.get_settings", return_value=settings):
        with patch("shared.llm.complete", AsyncMock(side_effect=ProviderError("no quota"))), pytest.raises(LLMUnavailable):
            asyncio.run(invoke_llm("hi"))
        assert visitor_keys.get("s").problem == "no quota"
        with patch("shared.llm.complete", AsyncMock(return_value="yes")):
            assert asyncio.run(invoke_llm("hi")) == "yes"
        assert visitor_keys.get("s").problem is None
    visitor_keys.remove("s")


@pytest.mark.parametrize("address", [
    "http://api.example.com", "https://user:pw@example.com", "https://example.com:8443", "https://example.com/v1?x=1",
    "https://[::1", "https://exa mple.com", "ftp://example.com", "", "https://example.com/v1/{x}",
])
def test_unsafe_provider_addresses_are_refused(address) -> None:
    with pytest.raises(ProviderError):
        clean_base_url(address)


def test_provider_address_is_tidied() -> None:
    assert clean_base_url(" https://API.example.com/v1/chat/completions/ ") == "https://api.example.com/v1"


@pytest.mark.parametrize("found", [
    ["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["100.64.0.1"], ["192.168.1.1"], ["0.0.0.0"], ["224.0.0.1"],
    ["8.8.8.8", "10.0.0.5"], [],
])
def test_provider_address_inside_a_private_network_is_refused(found) -> None:
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", (ip, 443)) for ip in found]), pytest.raises(ProviderError):
        public_address("sneaky.example.com")


def test_custom_provider_connects_to_the_address_that_was_checked() -> None:
    seen = []

    async def answer(self, request):
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    connection = Connection(PROVIDERS["custom"], "k" * 20, "https://api.example.com/v1")
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("8.8.8.8", 443))]), \
            patch("httpx.AsyncHTTPTransport.handle_async_request", answer), pytest.raises(ProviderError):
        asyncio.run(list_models(connection))
    assert len(seen) == 1, "redirects are not followed"
    assert seen[0].url.host == "8.8.8.8" and seen[0].headers["host"] == "api.example.com"
    assert seen[0].extensions["sni_hostname"] == "api.example.com"


@pytest.mark.parametrize("raw,confidence", [("95%", 0.95), (90, 0.9), (0.4, 0.4)])
def test_model_confidence_is_understood(raw, confidence) -> None:
    assert tidy_diagnosis({"confidence": raw})["confidence"] == confidence


def test_nonsense_confidence_never_triggers_a_rollback() -> None:
    for raw in ("very", "nan", -1, 1000):
        with pytest.raises(ValueError):
            tidy_diagnosis({"confidence": raw, "auto_fixable": True})


def test_health_checks_leave_the_database_asleep() -> None:
    with patch("shared.pg.query", side_effect=AssertionError("touched the database")):
        assert TestClient(app).get("/health").status_code == 200


def test_a_free_server_keeps_itself_awake() -> None:
    get = AsyncMock(side_effect=[httpx.ConnectError("blip"), None, asyncio.CancelledError()])
    with patch("httpx.AsyncClient.get", get), patch("api.main.KEEP_AWAKE_SECONDS", 0), pytest.raises(asyncio.CancelledError):
        asyncio.run(keep_awake("https://x.onrender.com/"))
    assert get.call_args.args == ("https://x.onrender.com/health",)


def test_sandbox_drops_real_credentials() -> None:
    settings = ArtilerySettings(_env_file=None, SANDBOX=True, DATABASE_URL="postgresql://x",
                                SLACK_BOT_TOKEN="a", JIRA_API_TOKEN="b", NOTION_TOKEN="c", AWS_SECRET_ACCESS_KEY="d")
    assert not any([settings.SLACK_BOT_TOKEN, settings.JIRA_API_TOKEN, settings.NOTION_TOKEN, settings.AWS_SECRET_ACCESS_KEY])


def test_redaction_keeps_the_useful_part_of_a_log() -> None:
    log = redact('DB_PASSWORD="hunter22" Bearer abcdefghijkl jane@corp.dev\nERROR bind: address already in use')
    assert not any(s in log for s in ("hunter22", "abcdefghijkl", "jane@corp.dev"))
    assert diagnose(log)["confidence"] > 0.9
