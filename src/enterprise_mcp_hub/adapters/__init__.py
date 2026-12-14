"""Vendor adapters for Salesforce, Zendesk, and Zapier."""

from enterprise_mcp_hub.adapters.base import (
    AdapterError,
    ResourceNotFoundError,
    SalesforceAdapter,
    ZapierAdapter,
    ZendeskAdapter,
)
from enterprise_mcp_hub.adapters.registry import AdapterBundle, build_adapter_bundle
from enterprise_mcp_hub.adapters.salesforce import HttpSalesforceAdapter, MockSalesforceAdapter
from enterprise_mcp_hub.adapters.zapier import HttpZapierAdapter, MockZapierAdapter
from enterprise_mcp_hub.adapters.zendesk import HttpZendeskAdapter, MockZendeskAdapter

__all__ = [
    "AdapterBundle",
    "AdapterError",
    "HttpSalesforceAdapter",
    "HttpZapierAdapter",
    "HttpZendeskAdapter",
    "MockSalesforceAdapter",
    "MockZapierAdapter",
    "MockZendeskAdapter",
    "ResourceNotFoundError",
    "SalesforceAdapter",
    "ZapierAdapter",
    "ZendeskAdapter",
    "build_adapter_bundle",
]
