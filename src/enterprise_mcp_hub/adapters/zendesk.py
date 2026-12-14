"""Zendesk adapters: stateful local mock + real Support API v2 HTTP stub."""

from __future__ import annotations

from typing import Any

import httpx

from enterprise_mcp_hub.adapters.base import AdapterError, ResourceNotFoundError
from enterprise_mcp_hub.adapters.mock_data import seed_zendesk_tickets
from enterprise_mcp_hub.schemas import (
    SupportTicket,
    TicketComment,
    TicketPriority,
    TicketStatus,
    map_zendesk_to_canonical,
    utc_now,
)


class MockZendeskAdapter:
    """In-memory Zendesk adapter supporting reads, ticket creation, and comments."""

    def __init__(self, tickets: list[SupportTicket] | None = None) -> None:
        seeded = tickets if tickets is not None else seed_zendesk_tickets()
        self._tickets: dict[str, SupportTicket] = {t.canonical_id: t for t in seeded}
        self._next_id = 1100

    def _find(self, ticket_id: str) -> SupportTicket | None:
        needle = ticket_id.strip().lower()
        for ticket in self._tickets.values():
            if needle in {ticket.canonical_id.lower(), ticket.external_id.lower()}:
                return ticket
        return None

    async def list_tickets(
        self,
        *,
        customer_email: str | None = None,
        status: TicketStatus | None = None,
        limit: int = 10,
    ) -> list[SupportTicket]:
        results: list[SupportTicket] = []
        target_email = customer_email.strip().lower() if customer_email else None
        for ticket in self._tickets.values():
            if target_email and ticket.requester_email != target_email:
                continue
            if status and ticket.status != status:
                continue
            results.append(ticket.model_copy(deep=True))
        results.sort(key=lambda t: t.updated_at, reverse=True)
        return results[: max(1, limit)]

    async def get_ticket(self, ticket_id: str) -> SupportTicket | None:
        found = self._find(ticket_id)
        return found.model_copy(deep=True) if found is not None else None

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
        del idempotency_key
        ext_id = str(self._next_id)
        self._next_id += 1
        now = utc_now()
        ticket = SupportTicket(
            canonical_id=f"tkt_zd_{ext_id}",
            external_id=ext_id,
            source="zendesk",
            requester_email=requester_email,
            subject=subject,
            description=description,
            status="new",
            priority=priority,
            tags=list(tags or []),
            created_at=now,
            updated_at=now,
        )
        self._tickets[ticket.canonical_id] = ticket
        return ticket.model_copy(deep=True)

    async def add_comment(
        self,
        ticket_id: str,
        *,
        comment: str,
        public: bool = False,
        new_status: TicketStatus | None = None,
        idempotency_key: str | None = None,
    ) -> SupportTicket:
        del idempotency_key
        existing = self._find(ticket_id)
        if existing is None:
            raise ResourceNotFoundError(f"Zendesk ticket not found: {ticket_id!r}")

        now = utc_now()
        new_comment = TicketComment(
            author_email="mcp-hub@ourhub.io",
            body=comment,
            public=public,
            created_at=now,
        )
        updated = existing.model_copy(
            update={
                "status": new_status or existing.status,
                "comments": [*existing.comments, new_comment],
                "updated_at": now,
            }
        )
        self._tickets[updated.canonical_id] = updated
        return updated.model_copy(deep=True)


class HttpZendeskAdapter:
    """Zendesk Support API v2 adapter stub ready for live API token auth."""

    def __init__(
        self,
        *,
        subdomain: str,
        email: str,
        api_token: str,
        timeout_seconds: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = f"https://{subdomain}.zendesk.com/api/v2"
        self.auth = (f"{email}/token", api_token)
        self.timeout_seconds = timeout_seconds
        self._external_client = http_client

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if extra_headers:
            headers.update(extra_headers)

        if self._external_client is not None:
            response = await self._external_client.request(
                method,
                url,
                auth=self.auth,
                headers=headers,
                params=params,
                json=json_body,
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.request(
                    method,
                    url,
                    auth=self.auth,
                    headers=headers,
                    params=params,
                    json=json_body,
                )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AdapterError(
                f"Zendesk API error {exc.response.status_code}: {exc.response.text}"
            ) from exc
        return response

    async def list_tickets(
        self,
        *,
        customer_email: str | None = None,
        status: TicketStatus | None = None,
        limit: int = 10,
    ) -> list[SupportTicket]:
        if customer_email or status:
            terms = ["type:ticket"]
            if customer_email:
                terms.append(f"requester:{customer_email.strip().lower()}")
            if status:
                terms.append(f"status:{status}")
            response = await self._request(
                "GET",
                "/search.json",
                params={"query": " ".join(terms), "per_page": max(1, min(limit, 100))},
            )
            raw_items = response.json().get("results", [])
        else:
            response = await self._request(
                "GET",
                "/tickets.json",
                params={"per_page": max(1, min(limit, 100))},
            )
            raw_items = response.json().get("tickets", [])

        return [
            map_zendesk_to_canonical(item, requester_email=customer_email)
            for item in raw_items[: max(1, limit)]
        ]

    async def get_ticket(self, ticket_id: str) -> SupportTicket | None:
        numeric_id = ticket_id.removeprefix("tkt_zd_")
        try:
            response = await self._request("GET", f"/tickets/{numeric_id}.json")
        except AdapterError as exc:
            if "404" in str(exc):
                return None
            raise
        ticket_payload = response.json().get("ticket")
        return map_zendesk_to_canonical(ticket_payload) if ticket_payload else None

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
        body = {
            "ticket": {
                "requester": {"email": requester_email},
                "subject": subject,
                "comment": {"body": description},
                "priority": priority,
                "tags": list(tags or []),
            }
        }
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        response = await self._request(
            "POST", "/tickets.json", json_body=body, extra_headers=headers
        )
        ticket_payload = response.json()["ticket"]
        return map_zendesk_to_canonical(ticket_payload, requester_email=requester_email)

    async def add_comment(
        self,
        ticket_id: str,
        *,
        comment: str,
        public: bool = False,
        new_status: TicketStatus | None = None,
        idempotency_key: str | None = None,
    ) -> SupportTicket:
        numeric_id = ticket_id.removeprefix("tkt_zd_")
        ticket_update: dict[str, Any] = {
            "comment": {"body": comment, "public": public},
        }
        if new_status is not None:
            ticket_update["status"] = new_status
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        response = await self._request(
            "PUT",
            f"/tickets/{numeric_id}.json",
            json_body={"ticket": ticket_update},
            extra_headers=headers,
        )
        ticket_payload = response.json()["ticket"]
        return map_zendesk_to_canonical(ticket_payload)
