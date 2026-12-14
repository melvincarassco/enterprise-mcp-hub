"""Shared pytest fixtures for Enterprise MCP Hub."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from enterprise_mcp_hub.adapters import AdapterBundle, build_adapter_bundle
from enterprise_mcp_hub.config import HubSettings
from enterprise_mcp_hub.guardrails import GuardrailEngine
from enterprise_mcp_hub.idempotency import IdempotencyStore


@pytest.fixture
def mock_settings() -> HubSettings:
    """Default zero-API-key settings."""
    return HubSettings(
        MOCK_MODE=True,
        HUB_ALLOW_WRITES=True,
        HUB_IDEMPOTENCY_DB_PATH=":memory:",
    )


@pytest.fixture
def mock_adapters(mock_settings: HubSettings) -> AdapterBundle:
    """Fresh isolated mock adapters per test."""
    return build_adapter_bundle(mock_settings)


@pytest.fixture
def idempotency_store() -> Iterator[IdempotencyStore]:
    """In-memory SQLite idempotency store closed cleanly after each test."""
    store = IdempotencyStore(":memory:")
    yield store
    store.close()


@pytest.fixture
def guardrails(idempotency_store: IdempotencyStore) -> GuardrailEngine:
    """GuardrailEngine backed by isolated in-memory idempotency store."""
    return GuardrailEngine(idempotency_store=idempotency_store, allow_writes=True)
