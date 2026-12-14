"""Standard Model Context Protocol (MCP) server for Enterprise MCP Hub."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from enterprise_mcp_hub.adapters import (
    AdapterBundle,
    AdapterError,
    ResourceNotFoundError,
    build_adapter_bundle,
)
from enterprise_mcp_hub.config import HubSettings
from enterprise_mcp_hub.guardrails import (
    GUARDED_WRITE_TOOL_NAMES,
    READ_TOOL_NAMES,
    GuardrailEngine,
    WriteGuardrailError,
)
from enterprise_mcp_hub.idempotency import (
    IdempotencyConflictError,
    IdempotencyKeyError,
    IdempotencyStore,
)
from enterprise_mcp_hub.schemas import (
    AccountStatus,
    AuditLogResult,
    Customer360View,
    CustomerLookupResult,
    CustomerRecord,
    CustomerTier,
    SupportTicket,
    TicketListResult,
    TicketLookupResult,
    TicketPriority,
    TicketStatus,
    WriteActionResult,
)

READ_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

GUARDED_WRITE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)


def create_mcp_server(
    settings: HubSettings | None = None,
    *,
    adapters: AdapterBundle | None = None,
    guardrails: GuardrailEngine | None = None,
) -> MCPServer:
    """Build and configure the standard MCPServer with read and guarded-write tools."""
    resolved_settings = settings or HubSettings()
    resolved_adapters = adapters or build_adapter_bundle(resolved_settings)
    resolved_guardrails = guardrails or GuardrailEngine(
        idempotency_store=IdempotencyStore(resolved_settings.hub_idempotency_db_path),
        allow_writes=resolved_settings.hub_allow_writes,
    )

    mcp = MCPServer(
        name="enterprise-mcp-hub",
        instructions=(
            "Enterprise MCP Hub unifying Salesforce, Zendesk, and Zapier. "
            "Always call read tools (sf_get_customer, zd_list_tickets, hub_get_customer_360) "
            "before proposing mutations. Every write tool is guarded and requires a unique "
            "idempotency_key and explicit confirm_write=True (confirm_write=False runs a dry-run)."
        ),
    )

    # ------------------------------------------------------------------
    # READ TOOLS (read_only_hint=True)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="sf_get_customer",
        description="Read a canonical CustomerRecord from Salesforce by email, company, or ID.",
        annotations=READ_ANNOTATIONS,
    )
    async def sf_get_customer(query: str) -> CustomerLookupResult:
        try:
            customer = await resolved_adapters.salesforce.get_customer(query)
        except AdapterError as exc:
            resolved_guardrails.record_read("sf_get_customer", f"error:{exc}")
            raise ToolError(str(exc)) from exc
        resolved_guardrails.record_read("sf_get_customer", "found" if customer else "not_found")
        return CustomerLookupResult(
            found=customer is not None,
            query=query,
            customer=customer,
        )

    @mcp.tool(
        name="zd_list_tickets",
        description=(
            "List canonical SupportTicket records from Zendesk, optionally filtered by "
            "customer_email or status."
        ),
        annotations=READ_ANNOTATIONS,
    )
    async def zd_list_tickets(
        customer_email: str | None = None,
        status: TicketStatus | None = None,
        limit: int = 10,
    ) -> TicketListResult:
        try:
            tickets = await resolved_adapters.zendesk.list_tickets(
                customer_email=customer_email,
                status=status,
                limit=limit,
            )
        except AdapterError as exc:
            resolved_guardrails.record_read("zd_list_tickets", f"error:{exc}")
            raise ToolError(str(exc)) from exc
        resolved_guardrails.record_read("zd_list_tickets", f"count={len(tickets)}")
        return TicketListResult(count=len(tickets), tickets=tickets)

    @mcp.tool(
        name="zd_get_ticket",
        description="Fetch a single canonical SupportTicket from Zendesk by ticket ID.",
        annotations=READ_ANNOTATIONS,
    )
    async def zd_get_ticket(ticket_id: str) -> TicketLookupResult:
        try:
            ticket = await resolved_adapters.zendesk.get_ticket(ticket_id)
        except AdapterError as exc:
            resolved_guardrails.record_read("zd_get_ticket", f"error:{exc}")
            raise ToolError(str(exc)) from exc
        resolved_guardrails.record_read("zd_get_ticket", "found" if ticket else "not_found")
        return TicketLookupResult(
            found=ticket is not None,
            ticket_id=ticket_id,
            ticket=ticket,
        )

    @mcp.tool(
        name="hub_get_customer_360",
        description=(
            "Cross-system read: correlate Salesforce CustomerRecord with Zendesk SupportTickets "
            "into a unified Customer360View."
        ),
        annotations=READ_ANNOTATIONS,
    )
    async def hub_get_customer_360(customer_email: str) -> Customer360View:
        normalized_email = customer_email.strip().lower()
        try:
            customer = await resolved_adapters.salesforce.get_customer(normalized_email)
            tickets = await resolved_adapters.zendesk.list_tickets(
                customer_email=normalized_email,
                limit=25,
            )
        except AdapterError as exc:
            resolved_guardrails.record_read("hub_get_customer_360", f"error:{exc}")
            raise ToolError(str(exc)) from exc

        open_tickets = [t for t in tickets if t.status not in {"solved", "closed"}]
        urgent_count = sum(1 for t in open_tickets if t.priority == "urgent")
        is_enterprise_or_risk = bool(
            customer and (customer.tier == "enterprise" or customer.account_status == "at_risk")
        )
        escalation_recommended = urgent_count > 0 or (
            is_enterprise_or_risk and len(open_tickets) > 0
        )

        company_label = customer.company if customer else normalized_email
        tier_label = customer.tier if customer else "unknown"
        summary = (
            f"{company_label} (tier={tier_label}): {len(open_tickets)} open ticket(s), "
            f"{urgent_count} urgent. Escalation recommended={escalation_recommended}."
        )
        resolved_guardrails.record_read("hub_get_customer_360", "ok")
        return Customer360View(
            query_email=normalized_email,
            customer=customer,
            open_tickets=open_tickets,
            all_tickets=tickets,
            urgent_ticket_count=urgent_count,
            escalation_recommended=escalation_recommended,
            summary=summary,
        )

    @mcp.tool(
        name="hub_get_audit_log",
        description="Read recent hub read/write audit events for observability.",
        annotations=READ_ANNOTATIONS,
    )
    async def hub_get_audit_log(limit: int = 20) -> AuditLogResult:
        events = resolved_guardrails.recent_audit_events(limit=limit)
        return AuditLogResult(
            mode=resolved_adapters.mode,
            count=len(events),
            events=events,
        )

    # ------------------------------------------------------------------
    # GUARDED WRITE TOOLS (read_only_hint=False, idempotent_hint=True)
    # ------------------------------------------------------------------

    @mcp.tool(
        name="zd_create_ticket",
        description=(
            "Guarded write: create a Zendesk support ticket. Requires idempotency_key; "
            "set confirm_write=True to execute or False for a dry-run preview."
        ),
        annotations=GUARDED_WRITE_ANNOTATIONS,
    )
    async def zd_create_ticket(
        requester_email: str,
        subject: str,
        description: str,
        idempotency_key: str,
        priority: TicketPriority = "normal",
        tags: list[str] | None = None,
        confirm_write: bool = False,
    ) -> WriteActionResult:
        payload = {
            "requester_email": requester_email.strip().lower(),
            "subject": subject.strip(),
            "description": description.strip(),
            "priority": priority,
            "tags": sorted(tags or []),
        }

        async def _execute() -> tuple[str | None, dict[str, Any], str]:
            ticket = await resolved_adapters.zendesk.create_ticket(
                requester_email=str(payload["requester_email"]),
                subject=str(payload["subject"]),
                description=str(payload["description"]),
                priority=priority,
                tags=list(tags or []),
                idempotency_key=idempotency_key,
            )
            return (
                ticket.canonical_id,
                {"ticket": ticket.model_dump(mode="json")},
                f"Created Zendesk ticket {ticket.canonical_id} ({ticket.priority}).",
            )

        try:
            return await resolved_guardrails.execute_guarded_write(
                tool_name="zd_create_ticket",
                target_system="zendesk",
                idempotency_key=idempotency_key,
                confirm_write=confirm_write,
                payload=payload,
                executor=_execute,
            )
        except (
            IdempotencyKeyError,
            IdempotencyConflictError,
            WriteGuardrailError,
            AdapterError,
        ) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="zd_add_ticket_comment",
        description=(
            "Guarded write: add an internal note or public reply to a Zendesk ticket. "
            "Requires idempotency_key and confirm_write=True to mutate."
        ),
        annotations=GUARDED_WRITE_ANNOTATIONS,
    )
    async def zd_add_ticket_comment(
        ticket_id: str,
        comment: str,
        idempotency_key: str,
        public: bool = False,
        new_status: TicketStatus | None = None,
        confirm_write: bool = False,
    ) -> WriteActionResult:
        payload = {
            "ticket_id": ticket_id.strip(),
            "comment": comment.strip(),
            "public": public,
            "new_status": new_status,
        }

        async def _execute() -> tuple[str | None, dict[str, Any], str]:
            ticket = await resolved_adapters.zendesk.add_comment(
                str(payload["ticket_id"]),
                comment=str(payload["comment"]),
                public=public,
                new_status=new_status,
                idempotency_key=idempotency_key,
            )
            return (
                ticket.canonical_id,
                {"ticket": ticket.model_dump(mode="json")},
                f"Added {'public' if public else 'internal'} comment to {ticket.canonical_id}.",
            )

        try:
            return await resolved_guardrails.execute_guarded_write(
                tool_name="zd_add_ticket_comment",
                target_system="zendesk",
                idempotency_key=idempotency_key,
                confirm_write=confirm_write,
                payload=payload,
                executor=_execute,
            )
        except (
            IdempotencyKeyError,
            IdempotencyConflictError,
            WriteGuardrailError,
            ResourceNotFoundError,
            AdapterError,
        ) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="sf_update_customer_tier",
        description=(
            "Guarded write: update a Salesforce customer's commercial tier or account status. "
            "Requires idempotency_key and confirm_write=True to mutate."
        ),
        annotations=GUARDED_WRITE_ANNOTATIONS,
    )
    async def sf_update_customer_tier(
        customer_id: str,
        idempotency_key: str,
        new_tier: CustomerTier | None = None,
        account_status: AccountStatus | None = None,
        note: str | None = None,
        confirm_write: bool = False,
    ) -> WriteActionResult:
        if new_tier is None and account_status is None and note is None:
            raise ToolError("At least one of new_tier, account_status, or note must be provided.")
        payload = {
            "customer_id": customer_id.strip(),
            "new_tier": new_tier,
            "account_status": account_status,
            "note": note,
        }

        async def _execute() -> tuple[str | None, dict[str, Any], str]:
            customer = await resolved_adapters.salesforce.update_customer_tier(
                str(payload["customer_id"]),
                new_tier=new_tier,
                account_status=account_status,
                note=note,
            )
            return (
                customer.canonical_id,
                {"customer": customer.model_dump(mode="json")},
                (
                    f"Updated Salesforce customer {customer.canonical_id}: "
                    f"tier={customer.tier}, status={customer.account_status}."
                ),
            )

        try:
            return await resolved_guardrails.execute_guarded_write(
                tool_name="sf_update_customer_tier",
                target_system="salesforce",
                idempotency_key=idempotency_key,
                confirm_write=confirm_write,
                payload=payload,
                executor=_execute,
            )
        except (
            IdempotencyKeyError,
            IdempotencyConflictError,
            WriteGuardrailError,
            ResourceNotFoundError,
            AdapterError,
        ) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        name="zapier_trigger_workflow",
        description=(
            "Guarded write: trigger a Zapier automation workflow (e.g., slack-escalation, "
            "pagerduty-page). Requires idempotency_key and confirm_write=True to dispatch."
        ),
        annotations=GUARDED_WRITE_ANNOTATIONS,
    )
    async def zapier_trigger_workflow(
        workflow_name: str,
        payload: dict[str, Any],
        idempotency_key: str,
        confirm_write: bool = False,
    ) -> WriteActionResult:
        normalized_payload = {
            "workflow_name": workflow_name.strip(),
            "payload": payload,
        }

        async def _execute() -> tuple[str | None, dict[str, Any], str]:
            dispatch = await resolved_adapters.zapier.trigger_workflow(
                workflow_name=str(normalized_payload["workflow_name"]),
                payload=payload,
                idempotency_key=idempotency_key,
            )
            return (
                dispatch.dispatch_id,
                {"dispatch": dispatch.model_dump(mode="json")},
                f"Dispatched Zapier workflow {dispatch.workflow_name!r} ({dispatch.dispatch_id}).",
            )

        try:
            return await resolved_guardrails.execute_guarded_write(
                tool_name="zapier_trigger_workflow",
                target_system="zapier",
                idempotency_key=idempotency_key,
                confirm_write=confirm_write,
                payload=normalized_payload,
                executor=_execute,
            )
        except (
            IdempotencyKeyError,
            IdempotencyConflictError,
            WriteGuardrailError,
            AdapterError,
        ) as exc:
            raise ToolError(str(exc)) from exc

    # ------------------------------------------------------------------
    # MCP RESOURCES
    # ------------------------------------------------------------------

    @mcp.resource(
        "hub://schemas/canonical",
        name="canonical_schemas",
        description=(
            "JSON schemas for CustomerRecord, SupportTicket, Customer360View, "
            "and WriteActionResult."
        ),
        mime_type="application/json",
    )
    def canonical_schemas_resource() -> str:
        return json.dumps(
            {
                "CustomerRecord": CustomerRecord.model_json_schema(),
                "SupportTicket": SupportTicket.model_json_schema(),
                "Customer360View": Customer360View.model_json_schema(),
                "WriteActionResult": WriteActionResult.model_json_schema(),
            },
            indent=2,
        )

    @mcp.resource(
        "hub://status",
        name="hub_status",
        description="Current Enterprise MCP Hub mode, write policy, and tool classifications.",
        mime_type="application/json",
    )
    def hub_status_resource() -> str:
        return json.dumps(
            {
                "mode": resolved_adapters.mode,
                "allow_writes": resolved_settings.hub_allow_writes,
                "read_tools": sorted(READ_TOOL_NAMES),
                "guarded_write_tools": sorted(GUARDED_WRITE_TOOL_NAMES),
            },
            indent=2,
        )

    return mcp


def main() -> None:
    """Run the Enterprise MCP Hub over standard MCP stdio transport."""
    server = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
