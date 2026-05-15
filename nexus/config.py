"""
NEXUS Configuration Module

Centralizes all environment variables and application settings using Pydantic BaseSettings.
All API keys, tokens, and endpoints are loaded from .env file on startup.
"""

from pydantic_settings import BaseSettings
from pydantic import Field
from typing import Optional


class NexusSettings(BaseSettings):
    """
    Application-wide settings loaded from environment variables.
    
    All secrets and configuration are injected via .env file or environment.
    Never hardcode API keys or endpoints in source code.
    """

    # ──────────────────────────────────────────────
    # LLM Provider — LiteLLM abstraction layer
    # ──────────────────────────────────────────────
    LITELLM_MODEL: str = Field(
        default="nvidia/llama-3.1-nemotron-70b-instruct",
        description="LiteLLM model identifier"
    )
    LITELLM_API_KEY: str = Field(
        default="",
        description="API key for the chosen LLM provider"
    )
    LITELLM_BASE_URL: str = Field(
        default="",
        description="Optional custom base URL for OpenAI-compatible endpoints (e.g. NVIDIA NIM)"
    )

    # ──────────────────────────────────────────────
    # Temporal Workflow Engine
    # ──────────────────────────────────────────────
    TEMPORAL_HOST: str = Field(
        default="localhost:7233",
        description="Temporal server gRPC address"
    )
    TEMPORAL_TASK_QUEUE: str = Field(
        default="nexus-incident-queue",
        description="Temporal task queue name"
    )

    # ──────────────────────────────────────────────
    # Research Tools
    # ──────────────────────────────────────────────
    TAVILY_API_KEY: str = Field(
        default="",
        description="Tavily search API key"
    )
    FIRECRAWL_API_KEY: str = Field(
        default="",
        description="Firecrawl web scraping API key"
    )

    # ──────────────────────────────────────────────
    # GitHub Integration
    # ──────────────────────────────────────────────
    GITHUB_TOKEN: str = Field(
        default="",
        description="GitHub personal access token with repo scope"
    )
    GITHUB_REPO: str = Field(
        default="",
        description="Target repository in format 'owner/repo'"
    )
    GITHUB_WEBHOOK_SECRET: str = Field(
        default="",
        description="GitHub webhook HMAC secret for signature validation"
    )
    GITHUB_CLIENT_ID: str = Field(
        default="",
        description="GitHub OAuth App client ID (for web OAuth flow)"
    )
    GITHUB_CLIENT_SECRET: str = Field(
        default="",
        description="GitHub OAuth App client secret (for web OAuth flow)"
    )

    # ──────────────────────────────────────────────
    # Slack Integration
    # ──────────────────────────────────────────────
    SLACK_BOT_TOKEN: str = Field(
        default="",
        description="Slack Bot OAuth token (xoxb-...)"
    )
    SLACK_INCIDENTS_CHANNEL: str = Field(
        default="#incidents",
        description="Slack channel for incident notifications"
    )
    SLACK_SIGNING_SECRET: str = Field(
        default="",
        description="Slack signing secret for request verification"
    )

    # ──────────────────────────────────────────────
    # Jira Integration
    # ──────────────────────────────────────────────
    JIRA_SERVER: str = Field(
        default="",
        description="Jira server URL (e.g., https://yourcompany.atlassian.net)"
    )
    JIRA_EMAIL: str = Field(
        default="",
        description="Jira account email"
    )
    JIRA_API_TOKEN: str = Field(
        default="",
        description="Jira API token"
    )
    JIRA_PROJECT_KEY: str = Field(
        default="ENG",
        description="Jira project key for ticket creation"
    )

    # ──────────────────────────────────────────────
    # Notion Integration
    # ──────────────────────────────────────────────
    NOTION_TOKEN: str = Field(
        default="",
        description="Notion integration token (secret_...)"
    )
    NOTION_RUNBOOK_DATABASE_ID: str = Field(
        default="",
        description="Notion database ID for runbook pages"
    )

    # ──────────────────────────────────────────────
    # Observability — Omium SDK
    # ──────────────────────────────────────────────
    OMIUM_API_KEY: str = Field(
        default="",
        description="Omium SDK API key for distributed tracing"
    )

    # ──────────────────────────────────────────────
    # PagerDuty (optional — P0 incidents only)
    # ──────────────────────────────────────────────
    PAGERDUTY_ROUTING_KEY: Optional[str] = Field(
        default=None,
        description="PagerDuty Events API v2 routing key"
    )

    # ──────────────────────────────────────────────
    # Sentry Integration
    # ──────────────────────────────────────────────
    SENTRY_DSN: Optional[str] = Field(
        default=None,
        description="Sentry DSN for error tracking"
    )
    SENTRY_AUTH_TOKEN: Optional[str] = Field(
        default=None,
        description="Sentry auth token for API access"
    )
    SENTRY_WEBHOOK_SECRET: str = Field(
        default="",
        description="Sentry webhook secret for signature validation"
    )

    # ──────────────────────────────────────────────
    # Linear Integration
    # ──────────────────────────────────────────────
    LINEAR_WEBHOOK_SECRET: str = Field(
        default="",
        description="Linear webhook signing secret"
    )

    # ──────────────────────────────────────────────
    # Demo Configuration
    # ──────────────────────────────────────────────
    DEMO_REPO: str = Field(
        default="",
        description="Demo repository for triggering test incidents"
    )
    DEMO_BRANCH: str = Field(
        default="demo-branch",
        description="Demo branch name"
    )

    # ──────────────────────────────────────────────
    # Feature Config — Rollback Agent (F03)
    # ──────────────────────────────────────────────
    ROLLBACK_CONFIDENCE_THRESHOLD: float = Field(default=0.85, description="Min confidence for autonomous rollback")
    ROLLBACK_BLAST_THRESHOLD: float = Field(default=0.60, description="Min blast radius score for rollback")
    ROLLBACK_WAIT_MINUTES: int = Field(default=10, description="Minutes to wait for PR review before rollback")

    # ──────────────────────────────────────────────
    # Feature Config — SLA Tracker (F11)
    # ──────────────────────────────────────────────
    SLA_P0_MINUTES: int = Field(default=30, description="P0 SLA threshold in minutes")
    SLA_P1_MINUTES: int = Field(default=60, description="P1 SLA threshold in minutes")
    SLA_P2_MINUTES: int = Field(default=240, description="P2 SLA threshold in minutes")
    SLA_P3_MINUTES: int = Field(default=1440, description="P3 SLA threshold in minutes")

    # ──────────────────────────────────────────────
    # Feature Config — Predictive Detection (F01)
    # ──────────────────────────────────────────────
    PREDICTOR_RISK_THRESHOLD: float = Field(default=0.70, description="Min risk score to send preemptive alert")
    PREDICTOR_POLL_SECONDS: int = Field(default=900, description="Predictor polling interval (seconds)")

    # ──────────────────────────────────────────────
    # Feature Config — Blast Radius (F02)
    # ──────────────────────────────────────────────
    REVENUE_PER_USER_PER_MINUTE: float = Field(default=0.05, description="Revenue per user per minute (₹)")
    TOTAL_ACTIVE_USERS: int = Field(default=50000, description="Total active user count for blast radius calc")

    # ──────────────────────────────────────────────
    # Feature Config — Voice Briefing (F09)
    # ──────────────────────────────────────────────
    TWILIO_ACCOUNT_SID: str = Field(default="", description="Twilio Account SID")
    TWILIO_AUTH_TOKEN: str = Field(default="", description="Twilio Auth Token")
    TWILIO_FROM_NUMBER: str = Field(default="", description="Twilio sender phone number")
    ONCALL_PHONE_NUMBER: str = Field(default="", description="On-call engineer phone number for voice alerts")

    # ──────────────────────────────────────────────
    # Application Settings
    # ──────────────────────────────────────────────
    APP_HOST: str = Field(default="0.0.0.0", description="FastAPI bind host")
    APP_PORT: int = Field(default=8000, description="FastAPI bind port")
    SQLITE_DB_PATH: str = Field(default="./nexus_data/nexus.db", description="SQLite database file path")
    CHROMA_DB_PATH: str = Field(default="./nexus_data/chroma_db", description="ChromaDB persistence directory")
    NEXUS_PUBLIC_URL: str = Field(default="http://localhost:8000", description="Public URL for webhook registration")

    # ──────────────────────────────────────────────
    # Confidence Thresholds
    # ──────────────────────────────────────────────
    CONFIDENCE_THRESHOLD: float = Field(default=0.82, description="Minimum confidence to proceed with PR creation")
    ESCALATION_THRESHOLD: float = Field(default=0.60, description="Below this confidence after max loops → escalate to human")
    MAX_REASONING_LOOPS: int = Field(default=3, description="Maximum self-critique reasoning loops before escalation")

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",
    }


# Singleton settings instance — import this everywhere
settings = NexusSettings()
