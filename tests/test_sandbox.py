"""
Artilery — End-to-end tests of the public app.

Starts the real API and agents and talks to them over HTTP, as a browser would.

    TEST_DATABASE_URL   Postgres to use (required, otherwise these are skipped)
    TEST_KAFKA          Kafka bootstrap servers. When set, runs again over Kafka
    TEST_NEO4J_URI      Neo4j with the demo organization. When set, used with Kafka
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid

import httpx
import pytest

DATABASE = os.getenv("TEST_DATABASE_URL")
KAFKA = os.getenv("TEST_KAFKA")
pytestmark = pytest.mark.skipif(not DATABASE, reason="TEST_DATABASE_URL is not set")


class Visitor:
    def __init__(self, base: str) -> None:
        self.http = httpx.Client(base_url=base, timeout=30)
        self.http.headers["x-test-ip"] = str(uuid.uuid4())
        self.http.headers["X-Session-Id"] = self.http.post("/sandbox/session").raise_for_status().json()["session_id"]

    def post(self, path: str, **body) -> dict:
        return self.http.post(path, json=body).raise_for_status().json()

    def state(self) -> dict:
        return self.http.get("/sandbox/state").raise_for_status().json()

    def wait(self, check, seconds: float = 30) -> dict:
        deadline = time.time() + seconds
        while time.time() < deadline:
            state = self.state()
            if check(state):
                return state
            time.sleep(0.15)
        pytest.fail(f"Timed out. Events: {[(e['topic'], e['status'], e['error']) for e in state['events']]}")

    def wait_pr(self, number: int, status: str) -> dict:
        return self.wait(lambda s: pr_of(s, number)["status"] == status)

    def ship(self, outcome: str, **extra) -> int:
        number = self.post("/sandbox/prs", service="PaymentService", title="Speed up checkout", outcome=outcome, **extra)["number"]
        self.wait_pr(number, "in_review")
        self.post(f"/sandbox/prs/{number}/review", decision="approve")
        return number


def pr_of(state: dict, number: int) -> dict:
    return next(p for p in state["artifacts"]["pr"] if p["number"] == number)


def idle(state: dict) -> bool:
    return all(e["status"] in ("done", "dead", "replayed") for e in state["events"])


@pytest.fixture(scope="module", params=["postgres", "kafka"])
def base(request):
    bus = request.param
    if bus == "kafka" and not KAFKA:
        pytest.skip("TEST_KAFKA is not set")
    env = {
        **os.environ, "SANDBOX": "true", "RUN_WORKERS": "true", "ARTILERY_ENV": "production",
        "DATABASE_URL": DATABASE, "EVENT_BUS": bus, "GRAPH_BACKEND": "memory", "GEMINI_API_KEY": "",
        "KAFKA_BOOTSTRAP_SERVERS": KAFKA or "", "CLIENT_IP_HEADER": "x-test-ip",
        "ACTIONS_PER_HOUR": "500", "SLACK_BOT_TOKEN": "must-not-be-used",
    }
    if bus == "kafka" and os.getenv("TEST_NEO4J_URI"):
        env |= {
            "GRAPH_BACKEND": "neo4j", "NEO4J_URI": os.environ["TEST_NEO4J_URI"],
            "NEO4J_USERNAME": "neo4j", "NEO4J_PASSWORD": os.environ["TEST_NEO4J_PASSWORD"],
        }
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api.main:app", "--port", str(port), "--log-level", "warning"], env=env)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            try:
                if httpx.get(f"{url}/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        else:
            pytest.fail("The API did not start")
        yield url
    finally:
        process.terminate()
        process.wait(20)


@pytest.fixture
def visitor(base) -> Visitor:
    return Visitor(base)


def test_bug_becomes_a_ticket_and_reaches_the_person_on_call(visitor) -> None:
    visitor.post("/sandbox/bugs", service="PaymentService", severity="Critical", description="Checkout times out")
    state = visitor.wait(lambda s: any(e["topic"] == "ticket.created" for e in s["events"]) and idle(s))
    ticket = state["artifacts"]["jira"][0]
    assert ticket["key"] == "DEMO-1" and ticket["priority"] == "Highest"
    assert state["artifacts"]["notion"] and state["artifacts"]["slack"][0]["channel"] == "@kabir.rao"
    assert all(s["status"] == "ok" for s in state["steps"])


def test_notion_outage_is_retried_without_a_second_ticket(visitor) -> None:
    visitor.post("/sandbox/bugs", service="AuthService", description="Login loops", fault="notion_once")
    state = visitor.wait(lambda s: any(e["topic"] == "ticket.created" for e in s["events"]) and idle(s))
    assert any(s["status"] == "error" and "Notion" in s["detail"] for s in state["steps"])
    assert len(state["artifacts"]["jira"]) == 1 and len(state["artifacts"]["notion"]) == 1


def test_jira_outage_goes_to_dead_letters_and_can_be_replayed(visitor) -> None:
    visitor.post("/sandbox/bugs", service="UserService", description="Avatar is blank", fault="jira_down")
    state = visitor.wait(lambda s: any(e["status"] == "dead" for e in s["events"]))
    assert "jira" not in state["artifacts"]
    dead = next(e for e in state["events"] if e["status"] == "dead")
    assert "503" in dead["error"]
    visitor.post(f"/sandbox/events/{dead['event_id']}/replay")
    state = visitor.wait(lambda s: any(e["topic"] == "ticket.created" for e in s["events"]) and idle(s))
    assert len(state["artifacts"]["jira"]) == 1
    assert visitor.http.post(f"/sandbox/events/{dead['event_id']}/replay").status_code == 409


def test_healthy_pull_request_is_deployed_and_ticket_resolved(visitor) -> None:
    number = visitor.ship("healthy")
    state = visitor.wait(lambda s: pr_of(s, number)["status"] == "deployed" and idle(s)
                         and any(e["topic"] == "ticket.resolved" for e in s["events"]))
    pr = pr_of(state, number)
    assert pr["reviewer_name"] not in ("", pr["author"])
    assert state["artifacts"]["jira"][0]["status"] == "Resolved"
    assert state["artifacts"]["deploy"][0]["status"] == "succeeded"


@pytest.mark.parametrize("outcome,cause", [
    ("port_conflict", "port"), ("missing_config", "DATABASE_URL"),
    ("out_of_memory", "memory"), ("bad_migration", "migration"),
])
def test_failed_deploy_is_diagnosed_and_rolled_back(visitor, outcome, cause) -> None:
    visitor.ship(outcome)
    state = visitor.wait(lambda s: s["artifacts"].get("deploy", [{}])[0].get("diagnosis"))
    deploy = state["artifacts"]["deploy"][0]
    assert cause in deploy["diagnosis"]["root_cause"]
    assert deploy["status"] == "rolled back"


def test_three_failures_escalate_then_a_fix_ships(visitor) -> None:
    number = visitor.ship("out_of_memory")
    for failures in (1, 2, 3):
        visitor.wait(lambda s: sum(e["topic"] == "deploy.failed" and e["status"] == "done" for e in s["events"]) == failures)
        if failures < 3:
            visitor.post(f"/sandbox/prs/{number}/redeploy", fixed=False)
    assert sum(s["name"] == "escalate" for s in visitor.state()["steps"]) == 1
    visitor.post(f"/sandbox/prs/{number}/redeploy", fixed=True)
    visitor.wait_pr(number, "deployed")


def test_changes_requested_then_approved(visitor) -> None:
    number = visitor.post("/sandbox/prs", service="APIGateway", title="Allow new origin")["number"]
    visitor.wait_pr(number, "in_review")
    visitor.post(f"/sandbox/prs/{number}/review", decision="request_changes", comment="Add a test")
    visitor.wait_pr(number, "changes requested")
    visitor.post(f"/sandbox/prs/{number}/review", decision="approve")
    visitor.wait_pr(number, "deployed")
    assert visitor.http.post(f"/sandbox/prs/{number}/review", json={"decision": "approve"}).status_code == 409


def test_pasted_log_is_diagnosed_and_secrets_are_removed(visitor) -> None:
    fake = "sk-" + "a1" * 12
    visitor.ship("custom", log=f"token={fake}\nowner me@corp.dev\npostgres://u:hunter2@db/x\nError: Cannot find module 'left-pad'")
    state = visitor.wait(lambda s: s["artifacts"].get("deploy", [{}])[0].get("diagnosis"))
    assert "dependency" in state["artifacts"]["deploy"][0]["diagnosis"]["root_cause"]
    text = visitor.http.get("/sandbox/state").text
    assert fake not in text and "me@corp.dev" not in text and "hunter2" not in text


def test_chatbot_answers_from_the_graph_and_the_session(visitor) -> None:
    number = visitor.ship("healthy")
    visitor.wait(lambda s: any(e["topic"] == "ticket.resolved" for e in s["events"]) and idle(s))
    ask = lambda q: visitor.post("/chat", query=q)["answer"]
    assert "Kabir Rao" in ask("Who is on call for PaymentService?")
    assert "Team Backend owns" in ask("What services does Team Backend own?")
    assert "AuthService" in ask("What does APIGateway depend on?")
    assert "Speed up checkout" in ask(f"What is the status of PR #{number}?")
    assert "PaymentService is live" in ask("What deployments happened recently?")
    assert "No failed deployments" in ask("Why did the last deployment fail?")
    assert len(visitor.http.get("/chat").json()["turns"]) == 12


def test_visitors_cannot_see_each_other(visitor, base) -> None:
    visitor.post("/sandbox/bugs", service="PaymentService", description="Private words here")
    visitor.wait(lambda s: s["steps"] and idle(s))
    other = Visitor(base)
    assert other.state()["events"] == []
    event = visitor.state()["events"][0]["event_id"]
    assert other.http.post(f"/sandbox/events/{event}/replay").status_code == 409
    assert "Private words" not in other.post("/chat", query="recent bugs")["answer"]


def test_requests_without_a_session_are_refused(base) -> None:
    assert httpx.get(f"{base}/sandbox/state").status_code == 401
    assert httpx.post(f"{base}/chat", json={"query": "hi"}).status_code == 401
    assert httpx.post(f"{base}/webhook/github", json={}).status_code == 503


def test_chat_is_rate_limited_per_visitor(base) -> None:
    visitor = Visitor(base)
    visitor.http.headers["x-test-ip"] = f"rate-{uuid.uuid4()}"
    codes = [visitor.http.post("/chat", json={"query": "who owns AuthService"}).status_code for _ in range(31)]
    assert codes == [200] * 30 + [429]
    visitor.http.headers["x-test-ip"] = "somebody-else"
    assert visitor.http.post("/chat", json={"query": "who owns AuthService"}).status_code == 200


def test_unchanged_state_is_cheap(visitor) -> None:
    revision = visitor.state()["revision"]
    assert visitor.http.get("/sandbox/state", params={"revision": revision}).json() == {"revision": revision, "changed": False}
