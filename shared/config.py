"""
Artilery Shared Configuration — Environment Variable Loading & Validation.

Uses Pydantic Settings to load, type-check, and validate all environment
variables required across the Artilery platform. Each variable is optional
at load time but validated at runtime via the validate() method so that
agents fail fast with descriptive errors rather than cryptic KeyErrors deep
in business logic.

Supports two modes:
  - LOCAL: Docker-based infra (Kafka, Neo4j, DynamoDB, LocalStack) — no cloud accounts
  - CLOUD: Confluent Cloud, Neo4j Aura, AWS, Jira, Notion, Slack

Usage:
    from shared.config import get_settings
    settings = get_settings()
    settings.validate()  # raises ValueError if required vars are missing
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("artilery.config")


class ArtilerySettings(BaseSettings):
    """Central configuration for all Artilery services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ── Mode ─────────────────────────────────────────────────────────────
    ARTILERY_ENV: str = Field(
        default="local",
        description="Environment mode: 'local' (Docker infra) or 'production' (cloud services)",
    )

    # ── Hosted app ───────────────────────────────────────────────────────
    SANDBOX: bool = Field(
        default=False,
        description="Public demo: per-visitor sessions, and simulated Jira, Notion, Slack and CodeDeploy",
    )
    DATABASE_URL: Optional[str] = Field(
        default=None,
        description="Postgres URL. When set, Postgres replaces DynamoDB, S3 and ChromaDB",
    )
    EVENT_BUS: Literal["kafka", "postgres"] = Field(
        default="kafka",
        description="Event transport. 'postgres' needs no Kafka server",
    )
    GRAPH_BACKEND: Literal["neo4j", "memory"] = Field(
        default="neo4j",
        description="'memory' serves the demo organization without a Neo4j server",
    )
    RUN_WORKERS: bool = Field(
        default=False,
        description="Run the agents inside the API process instead of `python -m shared.worker`",
    )
    RENDER_EXTERNAL_URL: Optional[str] = Field(
        default=None,
        description="This server's public address. Render sets it by itself",
    )
    KEEP_AWAKE: bool = Field(
        default=True,
        description="On Render, visit our own address every 10 minutes so a free service does not go to sleep",
    )
    ALLOWED_ORIGINS: str = Field(
        default="*",
        description="Comma-separated origins allowed to call the API from a browser",
    )
    CLIENT_IP_HEADER: str = Field(
        default="",
        description="Header in which your proxy puts the visitor's IP. Empty uses the connection address",
    )
    ACTIONS_PER_HOUR: int = Field(default=60, description="Sandbox actions per visitor per hour")
    CHATS_PER_HOUR: int = Field(default=30, description="Sandbox questions per visitor per hour")
    ACTIONS_PER_DAY_TOTAL: int = Field(default=5000, description="Sandbox actions per day, all visitors")
    SHARE_GEMINI_KEY: bool = Field(
        default=False,
        description="Let visitors without their own key use GEMINI_API_KEY. Off, so that a key left here costs nothing",
    )
    LLM_CALLS_PER_DAY: int = Field(default=200, description="Calls per day with a shared GEMINI_API_KEY, all visitors. Visitors' own keys do not count")

    # ── Confluent Cloud (Kafka) — used in production mode ────────────────
    CONFLUENT_BOOTSTRAP_SERVERS: Optional[str] = Field(
        default=None,
        description="Confluent Cloud bootstrap servers (e.g. pkc-xxxxx.us-east-1.aws.confluent.cloud:9092)",
    )
    CONFLUENT_API_KEY: Optional[str] = Field(
        default=None,
        description="Confluent Cloud API key",
    )
    CONFLUENT_API_SECRET: Optional[str] = Field(
        default=None,
        description="Confluent Cloud API secret",
    )

    # ── Local Kafka ─────────────────────────────────────────────────────
    KAFKA_BOOTSTRAP_SERVERS: str = Field(
        default="localhost:9092",
        description="Local Kafka bootstrap servers (used when ARTILERY_ENV=local)",
    )

    # ── Neo4j AuraDB ────────────────────────────────────────────────────
    NEO4J_URI: Optional[str] = Field(
        default=None,
        description="Neo4j connection URI (e.g. neo4j+s://xxxx.databases.neo4j.io)",
    )
    NEO4J_USERNAME: Optional[str] = Field(
        default=None,
        description="Neo4j username",
    )
    NEO4J_PASSWORD: Optional[str] = Field(
        default=None,
        description="Neo4j password",
    )

    # ── AWS ──────────────────────────────────────────────────────────────
    AWS_ACCESS_KEY_ID: Optional[str] = Field(
        default=None,
        description="AWS IAM access key ID",
    )
    AWS_SECRET_ACCESS_KEY: Optional[str] = Field(
        default=None,
        description="AWS IAM secret access key",
    )
    AWS_REGION: str = Field(
        default="us-east-1",
        description="AWS region for all service calls",
    )
    AWS_BEDROCK_MODEL_ID: str = Field(
        default="anthropic.claude-3-sonnet-20240229-v1:0",
        description="AWS Bedrock model ID for AI diagnosis and chatbot",
    )

    # ── AWS S3 ───────────────────────────────────────────────────────────
    S3_BUCKET_NAME: Optional[str] = Field(
        default=None,
        description="S3 bucket name for event logs, deployment logs, and diagnoses",
    )

    # ── AWS DynamoDB ─────────────────────────────────────────────────────
    DYNAMODB_TABLE_NAME: Optional[str] = Field(
        default=None,
        description="DynamoDB table name prefix for state storage",
    )

    # ── Local Endpoints ──────────────────────────────────────────────────
    DYNAMODB_ENDPOINT_URL: Optional[str] = Field(
        default=None,
        description="DynamoDB endpoint URL (for local DynamoDB: http://localhost:8000)",
    )
    S3_ENDPOINT_URL: Optional[str] = Field(
        default=None,
        description="S3 endpoint URL (for LocalStack: http://localhost:4566)",
    )

    # ── Ollama (Local LLM) ──────────────────────────────────────────────
    OLLAMA_BASE_URL: str = Field(
        default="http://localhost:11434",
        description="Ollama API base URL for local LLM inference",
    )
    OLLAMA_MODEL: str = Field(
        default="llama3.2",
        description="Ollama model name for local inference",
    )

    # ── Gemini (Local LLM — Free Tier) ──────────────────────────────────
    GEMINI_API_KEY: Optional[str] = Field(
        default=None,
        description="Google Gemini API key (free from aistudio.google.com)",
    )
    AI_STAND_IN_URL: Optional[str] = Field(
        default=None,
        description="Tests only: send every AI provider's calls to this address instead",
    )
    GEMINI_MODEL: str = Field(
        default="gemini-3.5-flash-lite",
        description="Gemini model name",
    )

    # ── Slack ────────────────────────────────────────────────────────────
    SLACK_BOT_TOKEN: Optional[str] = Field(
        default=None,
        description="Slack Bot User OAuth Token (xoxb-...)",
    )

    # ── Jira ─────────────────────────────────────────────────────────────
    JIRA_URL: Optional[str] = Field(
        default=None,
        description="Jira instance URL (e.g. https://your-org.atlassian.net)",
    )
    JIRA_USERNAME: Optional[str] = Field(
        default=None,
        description="Jira username (email)",
    )
    JIRA_API_TOKEN: Optional[str] = Field(
        default=None,
        description="Jira API token",
    )
    JIRA_PROJECT_KEY: Optional[str] = Field(
        default=None,
        description="Jira project key (e.g. PROJ)",
    )

    # ── Notion ───────────────────────────────────────────────────────────
    NOTION_TOKEN: Optional[str] = Field(
        default=None,
        description="Notion internal integration token",
    )
    NOTION_DATABASE_ID: Optional[str] = Field(
        default=None,
        description="Notion database ID for ticket mirroring",
    )

    # ── GitHub ───────────────────────────────────────────────────────────
    GITHUB_WEBHOOK_SECRET: Optional[str] = Field(
        default=None,
        description="GitHub webhook HMAC secret for signature validation",
    )

    # ── Artilery Internal ────────────────────────────────────────────────
    DEFAULT_SLACK_CHANNEL: Optional[str] = Field(
        default=None,
        description="Fallback Slack channel ID when no on-call owner is found",
    )

    @model_validator(mode="after")
    def _isolate_sandbox(self) -> ArtilerySettings:
        """A sandbox never holds real integration credentials, even if they are set."""
        if self.SANDBOX:
            if not self.DATABASE_URL:
                raise ValueError("SANDBOX needs DATABASE_URL")
            self.SLACK_BOT_TOKEN = self.JIRA_API_TOKEN = self.JIRA_USERNAME = self.NOTION_TOKEN = None
            self.AWS_ACCESS_KEY_ID = self.AWS_SECRET_ACCESS_KEY = None
            self.JIRA_URL = "https://jira.example.com"
            self.JIRA_PROJECT_KEY = "DEMO"
            self.NOTION_DATABASE_ID = "demo"
            self.DEFAULT_SLACK_CHANNEL = "#ops-alerts"
        return self

    # ── Helpers ──────────────────────────────────────────────────────────

    @property
    def gemini_key(self) -> Optional[str]:
        """The server's own Gemini key, if it may be used here."""
        return self.GEMINI_API_KEY if self.SHARE_GEMINI_KEY or not self.SANDBOX else None

    @property
    def is_local(self) -> bool:
        """Check if running in local mode."""
        return self.ARTILERY_ENV == "local"

    def get_kafka_config(self) -> dict[str, str]:
        """Return Kafka connection config dict for producers/consumers.

        Local mode: plain TCP to localhost:9092 (Docker Kafka).
        Production: SASL_SSL to Confluent Cloud, or plain TCP to your own
        broker when no Confluent key is set.
        """
        if self.is_local or not self.CONFLUENT_API_KEY:
            return {
                "bootstrap.servers": self.KAFKA_BOOTSTRAP_SERVERS,
            }

        return {
            "bootstrap.servers": self.CONFLUENT_BOOTSTRAP_SERVERS or "",
            "security.protocol": "SASL_SSL",
            "sasl.mechanisms": "PLAIN",
            "sasl.username": self.CONFLUENT_API_KEY or "",
            "sasl.password": self.CONFLUENT_API_SECRET or "",
        }

    # ── Validation ───────────────────────────────────────────────────────

    # Variables required for the platform to function in production.
    _REQUIRED_VARS_PRODUCTION: list[str] = [
        "CONFLUENT_BOOTSTRAP_SERVERS",
        "CONFLUENT_API_KEY",
        "CONFLUENT_API_SECRET",
    ]

    # Local mode only needs Docker running — no cloud vars required.
    _REQUIRED_VARS_LOCAL: list[str] = []

    # Variables required per agent (checked contextually).
    _AGENT_REQUIRED: dict[str, list[str]] = {
        "triage": [
            "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD",
        ],
        "review": [
            "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD",
        ],
        "ops": [],
        "chatbot": [
            "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD",
        ],
    }

    def validate(self, agent: str | None = None) -> None:
        """Validate that all required environment variables are set.

        Args:
            agent: Optional agent name to validate agent-specific vars.
                   One of: 'triage', 'review', 'ops', 'chatbot'.

        Raises:
            ValueError: With a descriptive message listing all missing vars.
        """
        missing: list[str] = []

        # Check platform-level requirements based on mode.
        required = self._REQUIRED_VARS_LOCAL if self.is_local else self._REQUIRED_VARS_PRODUCTION
        for var_name in required:
            if getattr(self, var_name, None) is None:
                missing.append(var_name)

        # Check agent-specific requirements (only in production mode).
        if not self.is_local and agent and agent in self._AGENT_REQUIRED:
            for var_name in self._AGENT_REQUIRED[agent]:
                if getattr(self, var_name, None) is None:
                    missing.append(var_name)

        if missing:
            missing_list = "\n  - ".join(missing)
            raise ValueError(
                f"Artilery configuration error — the following required "
                f"environment variables are missing or empty:\n  - {missing_list}\n\n"
                f"Copy .env.example to .env and fill in the values. "
                f"See README.md for credential setup instructions."
            )

        logger.info(
            "Configuration validated | mode=%s%s",
            self.ARTILERY_ENV,
            f" | agent={agent}" if agent else "",
        )


@lru_cache(maxsize=1)
def get_settings() -> ArtilerySettings:
    """Return a cached singleton of ArtilerySettings.

    The settings object is created once and reused for the lifetime of the
    process. Uses lru_cache to avoid re-reading .env on every call.
    """
    return ArtilerySettings()
