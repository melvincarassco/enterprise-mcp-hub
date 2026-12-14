"""Runtime configuration for Enterprise MCP Hub."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigurationError(RuntimeError):
    """Raised when live HTTP mode is enabled without required vendor credentials."""


class HubSettings(BaseSettings):
    """Configuration loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mock_mode: bool = Field(default=True, alias="MOCK_MODE")
    hub_allow_writes: bool = Field(default=True, alias="HUB_ALLOW_WRITES")
    hub_idempotency_db_path: str = Field(default=":memory:", alias="HUB_IDEMPOTENCY_DB_PATH")

    # Local Ollama settings for the LangGraph MCP client demo
    ollama_model: str = Field(default="qwen3", alias="OLLAMA_MODEL")
    ollama_base_url: str = Field(default="http://localhost:11434", alias="OLLAMA_BASE_URL")

    # Zendesk HTTP adapter configuration (required only when MOCK_MODE=false)
    zendesk_subdomain: str = Field(default="", alias="ZENDESK_SUBDOMAIN")
    zendesk_email: str = Field(default="", alias="ZENDESK_EMAIL")
    zendesk_api_token: str = Field(default="", alias="ZENDESK_API_TOKEN")

    # Salesforce HTTP adapter configuration (required only when MOCK_MODE=false)
    salesforce_instance_url: str = Field(default="", alias="SALESFORCE_INSTANCE_URL")
    salesforce_access_token: str = Field(default="", alias="SALESFORCE_ACCESS_TOKEN")
    salesforce_api_version: str = Field(default="v61.0", alias="SALESFORCE_API_VERSION")

    # Zapier HTTP adapter configuration (required only when MOCK_MODE=false)
    zapier_webhook_url: str = Field(default="", alias="ZAPIER_WEBHOOK_URL")

    http_timeout_seconds: float = Field(default=15.0, alias="HTTP_TIMEOUT_SECONDS")

    def require_zendesk_credentials(self) -> tuple[str, str, str]:
        """Return validated Zendesk credentials or raise ConfigurationError."""
        missing = [
            name
            for name, value in (
                ("ZENDESK_SUBDOMAIN", self.zendesk_subdomain),
                ("ZENDESK_EMAIL", self.zendesk_email),
                ("ZENDESK_API_TOKEN", self.zendesk_api_token),
            )
            if not value.strip()
        ]
        if missing:
            raise ConfigurationError(
                f"MOCK_MODE=false requires Zendesk configuration: {', '.join(missing)}"
            )
        return (
            self.zendesk_subdomain.strip(),
            self.zendesk_email.strip(),
            self.zendesk_api_token.strip(),
        )

    def require_salesforce_credentials(self) -> tuple[str, str, str]:
        """Return validated Salesforce credentials or raise ConfigurationError."""
        missing = [
            name
            for name, value in (
                ("SALESFORCE_INSTANCE_URL", self.salesforce_instance_url),
                ("SALESFORCE_ACCESS_TOKEN", self.salesforce_access_token),
            )
            if not value.strip()
        ]
        if missing:
            raise ConfigurationError(
                f"MOCK_MODE=false requires Salesforce configuration: {', '.join(missing)}"
            )
        return (
            self.salesforce_instance_url.rstrip("/"),
            self.salesforce_access_token.strip(),
            self.salesforce_api_version.strip() or "v61.0",
        )

    def require_zapier_webhook(self) -> str:
        """Return validated Zapier Catch Hook URL or raise ConfigurationError."""
        url = self.zapier_webhook_url.strip()
        if not url:
            raise ConfigurationError(
                "MOCK_MODE=false requires ZAPIER_WEBHOOK_URL to be configured."
            )
        return url
