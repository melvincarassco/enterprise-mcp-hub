"""Abstract adapter contracts and shared adapter exceptions."""

from __future__ import annotations

from typing import Any, Protocol

from enterprise_mcp_hub.schemas import (
    AccountStatus,
    AutomationDispatchResult,
    CustomerRecord,
    CustomerTier,
    SupportTicket,
    TicketPriority,
    TicketStatus,
)


class AdapterError(RuntimeError):
    """Raised when an upstream vendor API call fails."""


class ResourceNotFoundError(LookupError):
    """Raised when a requested CRM account or support ticket does not exist."""


class SalesforceAdapter(Protocol):
    """Contract for reading and updating canonical customers in Salesforce."""

    async def get_customer(self, query: str) -> CustomerRecord | None:
        """Look up a customer by email, company name, or Salesforce/canonical ID."""
        ...

    async def update_customer_tier(
        self,
        customer_id: str,
        *,
        new_tier: CustomerTier | None = None,
        account_status: AccountStatus | None = None,
        note: str | None = None,
    ) -> CustomerRecord:
        """Update a customer's commercial tier or account status."""
        ...


class ZendeskAdapter(Protocol):
    """Contract for reading and mutating canonical tickets in Zendesk."""

    async def list_tickets(
        self,
        *,
        customer_email: str | None = None,
        status: TicketStatus | None = None,
        limit: int = 10,
    ) -> list[SupportTicket]:
        """List support tickets filtered by optional requester email and status."""
        ...

    async def get_ticket(self, ticket_id: str) -> SupportTicket | None:
        """Retrieve a single ticket by canonical ID or numeric Zendesk ID."""
        ...

    async def create_ticket(
        self,
        *,
        requester_email: str,
        subject: str,
        description: str,
        priority: TicketPriority = "normal",
        tags: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> SupportTicket:
        """Create a new support ticket and return the canonical SupportTicket."""
        ...

    async def add_comment(
        self,
        ticket_id: str,
        *,
        comment: str,
        public: bool = False,
        new_status: TicketStatus | None = None,
        idempotency_key: str | None = None,
    ) -> SupportTicket:
        """Add an internal note or public reply to an existing ticket."""
        ...


class ZapierAdapter(Protocol):
    """Contract for dispatching Zapier automation workflows."""

    async def trigger_workflow(
        self,
        *,
        workflow_name: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> AutomationDispatchResult:
        """Trigger a Zapier workflow catch hook."""
        ...
