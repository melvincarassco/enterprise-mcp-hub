"""Adapter bundle factory selecting MOCK_MODE=true or live HTTP adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import httpx

from enterprise_mcp_hub.adapters.base import SalesforceAdapter, ZapierAdapter, ZendeskAdapter
from enterprise_mcp_hub.adapters.salesforce import HttpSalesforceAdapter, MockSalesforceAdapter
from enterprise_mcp_hub.adapters.zapier import HttpZapierAdapter, MockZapierAdapter
from enterprise_mcp_hub.adapters.zendesk import HttpZendeskAdapter, MockZendeskAdapter
from enterprise_mcp_hub.config import HubSettings


@dataclass(slots=True)
class AdapterBundle:
    """Resolved vendor adapters plus active execution mode."""

    mode: Literal["mock", "http"]
    salesforce: SalesforceAdapter
    zendesk: ZendeskAdapter
    zapier: ZapierAdapter


def build_adapter_bundle(
    settings: HubSettings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> AdapterBundle:
    """Instantiate either local mock adapters or configured HTTP adapters."""
    if settings.mock_mode:
        return AdapterBundle(
            mode="mock",
            salesforce=MockSalesforceAdapter(),
            zendesk=MockZendeskAdapter(),
            zapier=MockZapierAdapter(),
        )

    sf_url, sf_token, sf_ver = settings.require_salesforce_credentials()
    zd_subdomain, zd_email, zd_token = settings.require_zendesk_credentials()
    zap_url = settings.require_zapier_webhook()

    return AdapterBundle(
        mode="http",
        salesforce=HttpSalesforceAdapter(
            instance_url=sf_url,
            access_token=sf_token,
            api_version=sf_ver,
            timeout_seconds=settings.http_timeout_seconds,
            http_client=http_client,
        ),
        zendesk=HttpZendeskAdapter(
            subdomain=zd_subdomain,
            email=zd_email,
            api_token=zd_token,
            timeout_seconds=settings.http_timeout_seconds,
            http_client=http_client,
        ),
        zapier=HttpZapierAdapter(
            webhook_url=zap_url,
            timeout_seconds=settings.http_timeout_seconds,
            http_client=http_client,
        ),
    )
