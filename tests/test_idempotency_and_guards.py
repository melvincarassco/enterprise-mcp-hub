"""Tests for guarded write policy, dry-run previews, and idempotency keys."""

from __future__ import annotations

import pytest

from enterprise_mcp_hub.guardrails import GuardrailEngine, WriteGuardrailError
from enterprise_mcp_hub.idempotency import (
    IdempotencyConflictError,
    IdempotencyKeyError,
    IdempotencyStore,
)


async def test_dry_run_does_not_execute_or_consume_idempotency_key(
    guardrails: GuardrailEngine,
) -> None:
    calls = 0

    async def executor() -> tuple[str | None, dict[str, object], str]:
        nonlocal calls
        calls += 1
        return "tkt_zd_999", {"created": True}, "Created ticket"

    preview = await guardrails.execute_guarded_write(
        tool_name="zd_create_ticket",
        target_system="zendesk",
        idempotency_key="key-create-001",
        confirm_write=False,
        payload={"subject": "SSO outage"},
        executor=executor,
    )
    assert preview.status == "dry_run"
    assert preview.replayed is False
    assert calls == 0
    assert guardrails.idempotency_store.count() == 0

    executed = await guardrails.execute_guarded_write(
        tool_name="zd_create_ticket",
        target_system="zendesk",
        idempotency_key="key-create-001",
        confirm_write=True,
        payload={"subject": "SSO outage"},
        executor=executor,
    )
    assert executed.status == "executed"
    assert calls == 1
    assert guardrails.idempotency_store.count() == 1


async def test_idempotent_replay_returns_cached_result_without_reexecuting(
    guardrails: GuardrailEngine,
) -> None:
    calls = 0

    async def executor() -> tuple[str | None, dict[str, object], str]:
        nonlocal calls
        calls += 1
        return "zap_001", {"ok": True}, "Dispatched"

    first = await guardrails.execute_guarded_write(
        tool_name="zapier_trigger_workflow",
        target_system="zapier",
        idempotency_key="zap-idem-42",
        confirm_write=True,
        payload={"workflow_name": "slack-escalation", "payload": {"id": "1042"}},
        executor=executor,
    )
    second = await guardrails.execute_guarded_write(
        tool_name="zapier_trigger_workflow",
        target_system="zapier",
        idempotency_key="zap-idem-42",
        confirm_write=True,
        payload={"workflow_name": "slack-escalation", "payload": {"id": "1042"}},
        executor=executor,
    )

    assert calls == 1
    assert first.status == "executed"
    assert first.replayed is False
    assert second.status == "replayed"
    assert second.replayed is True
    assert second.resource_id == "zap_001"


async def test_idempotency_key_conflict_on_payload_or_tool_mismatch(
    guardrails: GuardrailEngine,
) -> None:
    async def executor() -> tuple[str | None, dict[str, object], str]:
        return "res_1", {}, "ok"

    await guardrails.execute_guarded_write(
        tool_name="zd_add_ticket_comment",
        target_system="zendesk",
        idempotency_key="shared-key-01",
        confirm_write=True,
        payload={"ticket_id": "tkt_zd_1042", "comment": "First"},
        executor=executor,
    )

    with pytest.raises(IdempotencyConflictError, match="different payload"):
        await guardrails.execute_guarded_write(
            tool_name="zd_add_ticket_comment",
            target_system="zendesk",
            idempotency_key="shared-key-01",
            confirm_write=True,
            payload={"ticket_id": "tkt_zd_1042", "comment": "Mutated!"},
            executor=executor,
        )

    with pytest.raises(IdempotencyConflictError):
        await guardrails.execute_guarded_write(
            tool_name="zapier_trigger_workflow",
            target_system="zapier",
            idempotency_key="shared-key-01",
            confirm_write=True,
            payload={"ticket_id": "tkt_zd_1042", "comment": "First"},
            executor=executor,
        )


async def test_invalid_idempotency_key_and_disabled_writes_are_blocked(
    idempotency_store: IdempotencyStore,
) -> None:
    guardrails = GuardrailEngine(idempotency_store=idempotency_store, allow_writes=False)

    async def executor() -> tuple[str | None, dict[str, object], str]:
        return "none", {}, "never"

    with pytest.raises(IdempotencyKeyError):
        await guardrails.execute_guarded_write(
            tool_name="zd_create_ticket",
            target_system="zendesk",
            idempotency_key="ab",
            confirm_write=True,
            payload={},
            executor=executor,
        )

    with pytest.raises(WriteGuardrailError, match="HUB_ALLOW_WRITES=false"):
        await guardrails.execute_guarded_write(
            tool_name="zd_create_ticket",
            target_system="zendesk",
            idempotency_key="valid-key-99",
            confirm_write=True,
            payload={"subject": "Blocked"},
            executor=executor,
        )
