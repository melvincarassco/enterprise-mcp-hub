"""Read vs. guarded-write policy enforcement and audit trail."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from enterprise_mcp_hub.idempotency import (
    IdempotencyConflictError,
    IdempotencyStore,
    compute_payload_hash,
)
from enterprise_mcp_hub.schemas import AuditEvent, VendorSource, WriteActionResult

READ_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "sf_get_customer",
        "zd_list_tickets",
        "zd_get_ticket",
        "hub_get_customer_360",
        "hub_get_audit_log",
    }
)

GUARDED_WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "zd_create_ticket",
        "zd_add_ticket_comment",
        "sf_update_customer_tier",
        "zapier_trigger_workflow",
    }
)


class WriteGuardrailError(PermissionError):
    """Raised when a guarded write violates hub execution policy."""


class GuardrailEngine:
    """Enforces confirmation gates, idempotency checks, and audit logging."""

    def __init__(
        self,
        *,
        idempotency_store: IdempotencyStore,
        allow_writes: bool = True,
    ) -> None:
        self.idempotency_store = idempotency_store
        self.allow_writes = allow_writes
        self._audit_log: list[AuditEvent] = []

    def record_read(self, tool_name: str, outcome: str = "ok") -> None:
        """Append a read tool invocation to the in-memory audit trail."""
        self._audit_log.append(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:12]}",
                tool_name=tool_name,
                access_mode="read",
                outcome=outcome,
            )
        )

    def _record_write(
        self,
        tool_name: str,
        outcome: str,
        idempotency_key: str | None = None,
    ) -> None:
        self._audit_log.append(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:12]}",
                tool_name=tool_name,
                access_mode="write",
                outcome=outcome,
                idempotency_key=idempotency_key,
            )
        )

    def recent_audit_events(self, limit: int = 20) -> list[AuditEvent]:
        """Return the most recent audit events (newest last)."""
        return self._audit_log[-max(1, limit) :]

    async def execute_guarded_write(
        self,
        *,
        tool_name: str,
        target_system: VendorSource,
        idempotency_key: str,
        confirm_write: bool,
        payload: dict[str, Any],
        executor: Callable[[], Awaitable[tuple[str | None, dict[str, Any], str]]],
    ) -> WriteActionResult:
        """Execute a guarded write tool with confirmation + idempotency guarantees.

        `executor` returns `(resource_id, result_data, human_message)`.
        """
        if tool_name not in GUARDED_WRITE_TOOL_NAMES:
            raise WriteGuardrailError(f"Tool {tool_name!r} is not registered as a guarded write.")

        validated_key = self.idempotency_store.validate_key(idempotency_key)
        payload_hash = compute_payload_hash(tool_name, payload)

        if not self.allow_writes:
            self._record_write(tool_name, "blocked_policy", validated_key)
            raise WriteGuardrailError(
                "Guarded write blocked: HUB_ALLOW_WRITES=false in current environment."
            )

        try:
            replayed = self.idempotency_store.lookup(
                idempotency_key=validated_key,
                tool_name=tool_name,
                payload_hash=payload_hash,
            )
        except IdempotencyConflictError:
            self._record_write(tool_name, "idempotency_conflict", validated_key)
            raise

        if replayed is not None:
            self._record_write(tool_name, "replayed", validated_key)
            return replayed

        if not confirm_write:
            self._record_write(tool_name, "dry_run", validated_key)
            return WriteActionResult(
                status="dry_run",
                tool_name=tool_name,
                target_system=target_system,
                idempotency_key=validated_key,
                payload_hash=payload_hash,
                replayed=False,
                resource_id=None,
                message=(
                    f"Dry-run preview for {tool_name}: no downstream mutation performed. "
                    "Re-invoke with confirm_write=True to execute."
                ),
                data={"planned_payload": payload},
            )

        resource_id, result_data, message = await executor()
        result = WriteActionResult(
            status="executed",
            tool_name=tool_name,
            target_system=target_system,
            idempotency_key=validated_key,
            payload_hash=payload_hash,
            replayed=False,
            resource_id=resource_id,
            message=message,
            data=result_data,
        )
        self.idempotency_store.save(result)
        self._record_write(tool_name, "executed", validated_key)
        return result
