"""
Artilery — End-to-end tests of the public app.

Starts the real API and agents and talks to them over HTTP, as a browser would.

    TEST_DATABASE_URL   Postgres to use (required, otherwise these are skipped)
    TEST_KAFKA          Kafka bootstrap servers. When set, runs again over Kafka
    TEST_NEO4J_URI      Neo4j with the demo organization. When set, used with Kafka
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import psycopg
import pytest

DATABASE = os.getenv("TEST_DATABASE_URL")
KAFKA = os.getenv("TEST_KAFKA")
server_log = None  # path of the running server's output, set by the fixture
pytestmark = pytest.mark.skipif(not DATABASE, reason="TEST_DATABASE_URL is not set")


GOOD_KEY = "visitor-key-" + "g" * 20
SPENT_KEY = "visitor-key-" + "s" * 20


ANSWER = json.dumps({"root_cause": "Found by the model", "suggested_fix": ["Fix it", "Ship it"], "confidence": "95%",
                     "auto_fixable": True, "action_items": "Check the port"})


class FakeProviders(BaseHTTPRequestHandler):
    """Stands in for every AI provider, and refuses requests that are not in that provider's format."""

    def _reply(self, status: int, body: dict) -> None:
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def _key(self, provider: str) -> str:
        if provider == "gemini":
            return self.headers["x-goog-api-key"] or ""
        if provider == "anthropic":
            return (self.headers["anthropic-version"] and self.headers["x-api-key"]) or ""
        return (self.headers["Authorization"] or "").removeprefix("Bearer ")

    def do_GET(self) -> None:  # noqa: N802
        _, provider, path = self.path.split("?")[0].split("/", 2)
        if provider == "openrouter" and path == "models":
            return self._reply(200, {"data": [{"id": "some/model"}, {"id": "some/model:free"}]})
        if self._key(provider) not in (GOOD_KEY, SPENT_KEY):
            return self._reply(400 if provider == "gemini" else 401, {})
        if provider == "custom":
            return self._reply(404, {})
        if provider == "gemini":
            return self._reply(200, {"models": [
                {"name": "models/gemini-9-pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-9-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-embedding-9", "supportedGenerationMethods": ["embedContent"]}]})
        return self._reply(200, {"data": [{"id": "big-model"}, {"id": "whisper-large"}, {"id": "broken-model"}]})

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _, provider, path = self.path.split("/", 2)
        if self._key(provider) != GOOD_KEY:
            return self._reply(429, {})
        if body.get("model") == "broken-model":
            return self._reply(400, {})
        if provider == "gemini":
            ok = path.endswith(":generateContent") and body["contents"][0]["parts"][0]["text"]
            reply = {"candidates": [{"content": {"parts": [{"text": ANSWER}]}}]}
        elif provider == "anthropic":
            ok = path == "messages" and body["max_tokens"] and set(body) <= {"model", "max_tokens", "messages", "system"}
            reply = {"content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": ANSWER}]}
        else:
            limit = "max_tokens" if provider in ("openrouter", "custom") else "max_completion_tokens"
            ok = path == "chat/completions" and set(body) == {"model", "messages", limit}
            reply = {"choices": [{"message": {"content": f"<think>hm</think>{ANSWER}"}}]}
        self._reply(200, reply) if ok else self._reply(422, {})

    def log_message(self, *args) -> None:
        pass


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
def base(request, tmp_path_factory):
    bus = request.param
    if bus == "kafka" and not KAFKA:
        pytest.skip("TEST_KAFKA is not set")
    providers = ThreadingHTTPServer(("127.0.0.1", 0), FakeProviders)
    threading.Thread(target=providers.serve_forever, daemon=True).start()
    env = {
        **os.environ, "SANDBOX": "true", "RUN_WORKERS": "true", "ARTILERY_ENV": "production",
        "DATABASE_URL": DATABASE, "EVENT_BUS": bus, "GRAPH_BACKEND": "memory",
        "GEMINI_API_KEY": GOOD_KEY,  # not shared, so visitors must never get answers from it
        "KAFKA_BOOTSTRAP_SERVERS": KAFKA or "", "CLIENT_IP_HEADER": "x-test-ip",
        "AI_STAND_IN_URL": f"http://127.0.0.1:{providers.server_port}", "ACTIONS_PER_HOUR": "500", "SLACK_BOT_TOKEN": "must-not-be-used",
    }
    if bus == "kafka" and os.getenv("TEST_NEO4J_URI"):
        env |= {
            "GRAPH_BACKEND": "neo4j", "NEO4J_URI": os.environ["TEST_NEO4J_URI"],
            "NEO4J_USERNAME": "neo4j", "NEO4J_PASSWORD": os.environ["TEST_NEO4J_PASSWORD"],
        }
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = tmp_path_factory.mktemp("api") / "output.log"
    request.module.server_log = log
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "api.main:app", "--port", str(port)],
            env=env, stdout=output, stderr=subprocess.STDOUT)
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
            pytest.fail(f"The API did not start:\n{log.read_text()[-3000:]}")
        yield url
    finally:
        process.terminate()
        process.wait(20)
        providers.shutdown()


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


def test_chatbot_finds_a_failure_that_was_fixed_later(visitor) -> None:
    ask = lambda q: visitor.post("/chat", query=q)["answer"]
    assert "Nothing has failed" in ask("what went wrong")
    last_diagnosis(visitor)
    visitor.ship("healthy")
    visitor.wait(lambda s: any(e["topic"] == "ticket.resolved" for e in s["events"]) and idle(s))
    answer = ask("what went wrong")
    assert "port" in answer.lower() and "PaymentService is live" in answer


def last_diagnosis(visitor: Visitor) -> dict:
    """Break one more deploy and return its diagnosis."""
    number = visitor.ship("port_conflict")
    mine = lambda s: [d for d in s["artifacts"].get("deploy", []) if d.get("pr_number") == number and d.get("diagnosis")]
    return mine(visitor.wait(mine))[0]["diagnosis"]


def connect(visitor: Visitor, provider: str, key: str = GOOD_KEY, **extra) -> list[str]:
    return visitor.post("/sandbox/ai/key", provider=provider, key=key, **extra)["connected"]["models"]


@pytest.mark.parametrize("provider,models", [
    ("gemini", ["gemini-9-flash-lite", "gemini-9-pro"]),
    ("openai", ["big-model", "broken-model"]), ("groq", ["big-model", "broken-model"]),
    ("xai", ["big-model", "broken-model"]), ("anthropic", ["big-model", "broken-model"]),
    ("openrouter", ["some/model:free", "some/model"]), ("custom", []),
])
def test_every_provider_can_diagnose_with_a_visitors_key(visitor, provider, models) -> None:
    extra = {"base_url": "https://api.example.com/v1/"} if provider == "custom" else {}
    assert connect(visitor, provider, f" {GOOD_KEY} ", **extra) == models
    assert visitor.state()["ai"]["source"] == "rules", "nothing is used before a model is chosen"
    chosen = (models or ["typed-model"])[0]
    visitor.post("/sandbox/ai/model", model=chosen)
    ai = visitor.state()["ai"]
    assert (ai["source"], ai["model"]) == ("visitor", chosen)
    diagnosis = last_diagnosis(visitor)
    assert diagnosis["engine"] == "ai" and diagnosis["confidence"] == 0.95
    assert diagnosis["action_items"] == ["Check the port"] and diagnosis["remediation"] == "Fix it\nShip it"


def test_a_visitors_key_is_private_and_leaves_no_trace(visitor, base) -> None:
    connect(visitor, "openai")
    visitor.post("/sandbox/ai/model", model="big-model")
    assert last_diagnosis(visitor)["engine"] == "ai"
    other = Visitor(base)
    assert other.state()["ai"]["source"] == "rules" and other.http.get("/sandbox/ai").json()["connected"] is None

    assert GOOD_KEY not in visitor.http.get("/sandbox/ai").text
    assert visitor.post("/sandbox/ai/remove")["source"] == "rules"
    assert last_diagnosis(visitor)["engine"] == "rules"

    # The key must not have leaked anywhere it could be read later.
    assert GOOD_KEY not in visitor.http.get("/sandbox/state").text
    assert GOOD_KEY not in server_log.read_text()
    with psycopg.connect(DATABASE) as db:
        tables = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        for table in tables:
            found = db.execute(f'SELECT count(*) FROM "{table}" t WHERE t::text LIKE %s', (f"%{GOOD_KEY}%",)).fetchone()
            assert found[0] == 0, table


@pytest.mark.parametrize("body,message", [
    ({"provider": "openai", "key": "short"}, "does not look like"),
    ({"provider": "gemini", "key": "x" * 39}, "did not accept"),
    ({"provider": "openrouter", "key": "x" * 39}, "did not accept"),
    ({"provider": "custom", "key": GOOD_KEY, "base_url": "http://api.example.com"}, "https://"),
])
def test_bad_keys_and_addresses_are_refused(visitor, body, message) -> None:
    response = visitor.http.post("/sandbox/ai/key", json=body)
    assert response.status_code == 422 and message in response.json()["detail"]
    assert visitor.state()["ai"]["source"] == "rules"


def test_a_model_that_cannot_answer_is_not_selected(visitor) -> None:
    assert visitor.http.post("/sandbox/ai/model", json={"model": "big-model"}).status_code == 409
    connect(visitor, "groq")
    visitor.post("/sandbox/ai/model", model="big-model")
    for model, message in (("broken-model", "Choose another model"), ("not-listed", "from the list")):
        response = visitor.http.post("/sandbox/ai/model", json={"model": model})
        assert response.status_code == 422 and message in response.json()["detail"]
    assert visitor.state()["ai"]["model"] == "big-model"


def test_a_spent_key_says_so(visitor) -> None:
    connect(visitor, "gemini", SPENT_KEY)
    response = visitor.http.post("/sandbox/ai/model", json={"model": "gemini-9-pro"})
    assert response.status_code == 422 and "no quota" in response.json()["detail"]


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
    assert visitor.http.get("/sandbox/state", params={"revision": revision}).json() == {
        "revision": revision, "changed": False,
        "ai": {"source": "rules", "provider": None, "model": None, "problem": None, "can_add_key": True},
    }
