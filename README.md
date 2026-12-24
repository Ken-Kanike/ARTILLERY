# Artilery

[![CI](https://github.com/Ken-Kanike/ARTILLERY/actions/workflows/ci.yml/badge.svg)](https://github.com/Ken-Kanike/ARTILLERY/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-17764a.svg)](LICENSE)

Event-driven agents that triage bugs, assign reviewers, and diagnose and roll back failed deployments.

| | |
|---|---|
| **Website** | <https://artillery-system.vercel.app> |
| **API** | <https://artilery-api.onrender.com> ([health](https://artilery-api.onrender.com/health), [reference](https://artilery-api.onrender.com/docs)) |

![The control room after a failed deploy. The track shows the pull request, review, approval, failed deploy and diagnosis.](docs/images/control-room.png)

Break a deploy in the public sandbox and watch the agents deal with it. Each visitor gets a private
session. The agents, queue, retries and dead letters are real. Jira, Notion, Slack and the
deploy target are simulated.

## Try it

1. Open the [control room](https://artillery-system.vercel.app), choose how the deploy should fail and open a pull request.
2. Approve it. The deploy fails, and the Ops agent reads the log, finds the cause and rolls back if it safely can.
3. Report a bug with Jira down. It is retried, parked as a dead letter, and handled once you replay it.
4. Optional: connect your own AI key on the [Models](https://artillery-system.vercel.app/models) page.

You need no account and no key. Without a key, built-in rules diagnose the failures.

## What it looks like

**Agents.** What each one is doing now, and the queue that connects them.

![Four agents under a queue bar. Review is working and the others are idle.](docs/images/agents.png)

**Models.** Bring your own key and choose the model.

![The Models page with a choice of seven providers and a field for an API key.](docs/images/models.png)

**Ask.** Questions about the organization and what the agents did.

![The chatbot explains that the last deployment ran out of memory.](docs/images/ask.png)

**Organization.** Who owns each service, who is on call, and what depends on what.

![A map of five services with arrows for their dependencies.](docs/images/organization.png)

## How it works

```mermaid
flowchart LR
    V[Visitor or GitHub webhook] --> API[FastAPI]
    API --> Q[(Kafka or Postgres queue)]
    Q --> T[Triage agent] --> Q
    Q --> R[Review agent] --> Q
    Q --> O[Ops agent] --> Q
    T & R & O --> S[(Postgres: state, event log, steps)]
    T & R --> G[(Neo4j: teams, services, on-call)]
    O --> L[The visitor's AI model, or built-in rules]
    S --> UI[Next.js control room]
```

| Agent | Listens for | Does |
|---|---|---|
| Triage | `bug.ingested` | Finds who is on call, opens a ticket, mirrors it to Notion, messages the owner |
| Review | `pr.opened`, `pr.reviewed`, `pr.approved` | Picks a reviewer by skill and workload, then requests the deploy |
| Ops | `deploy.triggered`, `deploy.failed`, `deploy.succeeded` | Diagnoses failures, rolls back when at least 80% sure, escalates after three in a row |
| Chatbot | API | Answers from the organization graph and what the agents did |

## Design decisions

- **At-least-once delivery, handled once.** Kafka offsets are stored only after an event is handled,
  and finished event IDs are remembered, so a crash repeats work without repeating its effects.
- **Retries keep what worked.** If Notion fails after the Jira ticket was created, the retry starts at Notion.
- **One deploy per commit.** GitHub reports both the approval and the merge of a pull request. A lock on the
  commit turns that into one deployment, and is released if publishing fails.
- **Dead letters can be replayed.** An event that keeps failing is parked with its error, never dropped.
- **Two transports, one contract.** The Postgres queue keeps Kafka's durability and per-key order
  (`FOR UPDATE SKIP LOCKED`), so the app fits on a 512 MB server. The same end-to-end tests run on both.
- **The AI is optional.** Without a key, or when the provider fails, rules take over, and the page says
  which one answered.
- **The free server stays awake, and the database does not.** The API visits its own address every
  10 minutes, and its health check skips the database, so the free hours of both last the month.

## AI providers

| Provider | Models offered |
|---|---|
| Google Gemini, OpenAI, Groq, Grok (xAI), Anthropic Claude, OpenRouter | The chat models your key can use, read from the provider |
| Any other OpenAI-compatible service, such as Mistral, DeepSeek or Together | The ones it lists, or a name you type |

- **Keys are never stored.** A key stays in the server's memory for one session and is dropped after an hour
  without use. It never reaches the database, the queue or the logs. A test checks all three.
- **A model is tested before it is used**, with one very short question.
- **Custom addresses cannot reach private networks.** They must be public and use https. The server connects to
  the exact address it checked and does not follow redirects.

To add a provider, add an entry to `PROVIDERS` in [`shared/providers.py`](shared/providers.py).

## Run it

With Docker, including real Kafka and Neo4j:

```bash
docker compose -f compose.full.yml up --build
# open http://localhost:3000
```

Without Docker, using any Postgres and Python 3.13:

```bash
pip install -r requirements-app.txt
export SANDBOX=true RUN_WORKERS=true EVENT_BUS=postgres GRAPH_BACKEND=memory
export DATABASE_URL=postgresql://localhost/artilery
uvicorn api.main:app --port 8001

cd frontend && npm ci && npm run dev
```

To put it online for free, follow [docs/DEPLOY.md](docs/DEPLOY.md).

## Test it

```bash
pip install -r requirements.txt
export TEST_DATABASE_URL=postgresql://localhost/artilery_test   # needed for the end-to-end tests
export TEST_KAFKA=localhost:9092                                # optional, repeats them over Kafka
pytest
```

## Where things are

| Path | Contents |
|---|---|
| `agents/` | The four LangGraph agents |
| `api/` | FastAPI app: sandbox, chat, graph, GitHub webhook |
| `shared/kafka_utils.py`, `shared/pg_bus.py` | The two event transports |
| `shared/pg.py` | Postgres storage: sessions, event log, state, limits |
| `shared/sandbox.py` | Simulated Jira, Notion, Slack and CodeDeploy |
| `shared/providers.py`, `shared/visitor_keys.py` | AI providers, and the keys visitors bring |
| `shared/worker.py` | Runs the agents |
| `frontend/` | Next.js control room |

## Real integrations on AWS

With `SANDBOX` off, the agents use real Jira, Notion, Slack, CodeDeploy and Bedrock accounts, set
through `.env` (see `.env.example`). GitHub webhooks go to `POST /webhook/github` and must be signed.
The chatbot API needs the sandbox. This path is covered by unit tests only.

```bash
# Set ARTILERY_ENV=production in .env and fill in cloud credentials

# 1. Package agents as Lambda deployment ZIPs
python -m scripts.package_lambda

# 2. Deploy all AWS resources (DynamoDB, S3, Lambda, API Gateway)
python -m scripts.deploy_aws

# 3. Set up Kafka → Lambda event source mappings
python -m scripts.setup_kafka_triggers

# 4. Create CloudWatch alarms and SNS alerts
python -m scripts.create_cloudwatch_alarms

# 5. Run end-to-end validation
python -m scripts.e2e_test

# 6. (Optional) Teardown all resources
python -m scripts.teardown_aws --dry-run  # Preview first
python -m scripts.teardown_aws            # Execute
```

## License

[MIT](LICENSE)
