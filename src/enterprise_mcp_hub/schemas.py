"""Unified canonical schemas and vendor normalization helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

VendorSource = Literal["salesforce", "zendesk", "zapier", "hub"]
CustomerTier = Literal["enterprise", "mid_market", "smb", "starter"]
AccountStatus = Literal["active", "trial", "at_risk", "churned"]
TicketPriority = Literal["urgent", "high", "normal", "low"]
TicketStatus = Literal["new", "open", "pending", "on_hold", "solved", "closed"]
WriteOutcome = Literal["executed", "replayed", "dry_run", "blocked"]


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
        raise ValueError(f"Invalid email address: {value!r}")
    return cleaned


class CustomerRecord(BaseModel):
    """Canonical CRM customer record shared across Salesforce, Zendesk, and Zapier."""

    model_config = ConfigDict(extra="forbid")

    canonical_id: str = Field(..., min_length=1, description="Hub-wide canonical customer ID")
    name: str = Field(..., min_length=1, description="Primary contact full name")
    email: str = Field(..., description="Primary contact email (normalized lowercase)")
    company: str = Field(..., min_length=1, description="Account / organization name")
    tier: CustomerTier = Field(default="smb", description="Normalized commercial tier")
    account_status: AccountStatus = Field(default="active", description="Account health/lifecycle")
    arr_usd: float = Field(default=0.0, ge=0.0, description="Annual recurring revenue in USD")
    owner_email: str | None = Field(default=None, description="Assigned account executive / CSM")
    external_ids: dict[str, str] = Field(
        default_factory=dict,
        description="Vendor-specific identifiers keyed by vendor name",
    )
    tags: list[str] = Field(default_factory=list)
    source: VendorSource = Field(default="salesforce")
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        """Normalize primary email address to lowercase."""
        return _normalize_email(value)

    @field_validator("owner_email")
    @classmethod
    def validate_owner_email(cls, value: str | None) -> str | None:
        """Normalize optional owner email address to lowercase."""
        return _normalize_email(value) if value is not None else None


class TicketComment(BaseModel):
    """Canonical comment/note attached to a SupportTicket."""

    model_config = ConfigDict(extra="forbid")

    author_email: str
    body: str = Field(..., min_length=1)
    public: bool = Field(default=False, description="False for internal agent notes")
    created_at: datetime = Field(default_factory=utc_now)


class SupportTicket(BaseModel):
    """Canonical support ticket normalized from Zendesk (or other ticketing systems)."""

    model_config = ConfigDict(extra="forbid")

    canonical_id: str = Field(..., min_length=1, description="Hub-wide canonical ticket ID")
    external_id: str = Field(..., min_length=1, description="Vendor ticket ID")
    source: VendorSource = Field(default="zendesk")
    customer_id: str | None = Field(default=None, description="Linked canonical customer ID")
    requester_email: str = Field(..., description="Ticket requester email (normalized lowercase)")
    subject: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    status: TicketStatus = Field(default="open")
    priority: TicketPriority = Field(default="normal")
    assignee_email: str | None = Field(default=None)
    comments: list[TicketComment] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("requester_email")
    @classmethod
    def validate_requester_email(cls, value: str) -> str:
        """Normalize requester email address to lowercase."""
        return _normalize_email(value)

    @field_validator("assignee_email")
    @classmethod
    def validate_assignee_email(cls, value: str | None) -> str | None:
        """Normalize optional assignee email address to lowercase."""
        return _normalize_email(value) if value is not None else None


class Customer360View(BaseModel):
    """Cross-system read projection combining Salesforce CRM + Zendesk tickets."""

    model_config = ConfigDict(extra="forbid")

    query_email: str
    customer: CustomerRecord | None = None
    open_tickets: list[SupportTicket] = Field(default_factory=list)
    all_tickets: list[SupportTicket] = Field(default_factory=list)
    urgent_ticket_count: int = Field(default=0, ge=0)
    escalation_recommended: bool = Field(default=False)
    summary: str


class AutomationDispatchResult(BaseModel):
    """Canonical receipt for a Zapier workflow trigger."""

    model_config = ConfigDict(extra="forbid")

    dispatch_id: str
    workflow_name: str
    status: Literal["accepted", "queued"] = "accepted"
    target: str
    payload: dict[str, Any] = Field(default_factory=dict)
    dispatched_at: datetime = Field(default_factory=utc_now)


class WriteActionResult(BaseModel):
    """Structured response returned by all guarded write tools."""

    model_config = ConfigDict(extra="forbid")

    status: WriteOutcome
    tool_name: str
    target_system: VendorSource
    idempotency_key: str
    payload_hash: str
    replayed: bool = False
    resource_id: str | None = None
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    executed_at: datetime = Field(default_factory=utc_now)


class AuditEvent(BaseModel):
    """Audit trail entry recorded for hub reads and guarded writes."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    tool_name: str
    access_mode: Literal["read", "write"]
    outcome: str
    idempotency_key: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)


class CustomerLookupResult(BaseModel):
    """MCP response envelope for Salesforce customer lookup."""

    model_config = ConfigDict(extra="forbid")

    found: bool
    query: str
    customer: CustomerRecord | None = None


class TicketLookupResult(BaseModel):
    """MCP response envelope for single Zendesk ticket lookup."""

    model_config = ConfigDict(extra="forbid")

    found: bool
    ticket_id: str
    ticket: SupportTicket | None = None


class TicketListResult(BaseModel):
    """MCP response envelope for listing canonical Zendesk support tickets."""

    model_config = ConfigDict(extra="forbid")

    count: int = Field(ge=0)
    tickets: list[SupportTicket] = Field(default_factory=list)


class AuditLogResult(BaseModel):
    """MCP response envelope for recent hub audit events."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["mock", "http"]
    count: int = Field(ge=0)
    events: list[AuditEvent] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Vendor -> Canonical mapping helpers shared by mock & HTTP adapters
# ---------------------------------------------------------------------------

_SF_TIER_MAP: dict[str, CustomerTier] = {
    "enterprise": "enterprise",
    "strategic": "enterprise",
    "mid-market": "mid_market",
    "mid_market": "mid_market",
    "smb": "smb",
    "commercial": "smb",
    "starter": "starter",
    "free": "starter",
}

_SF_STATUS_MAP: dict[str, AccountStatus] = {
    "active": "active",
    "customer - direct": "active",
    "trial": "trial",
    "prospect": "trial",
    "at risk": "at_risk",
    "at_risk": "at_risk",
    "escalated": "at_risk",
    "churned": "churned",
    "inactive": "churned",
}

_ZD_STATUS_MAP: dict[str, TicketStatus] = {
    "new": "new",
    "open": "open",
    "pending": "pending",
    "hold": "on_hold",
    "on_hold": "on_hold",
    "solved": "solved",
    "closed": "closed",
}

_ZD_PRIORITY_MAP: dict[str, TicketPriority] = {
    "urgent": "urgent",
    "high": "high",
    "normal": "normal",
    "medium": "normal",
    "low": "low",
}


def map_salesforce_to_canonical(raw: dict[str, Any]) -> CustomerRecord:
    """Normalize a raw Salesforce Account/Contact payload into CustomerRecord."""
    sf_id = str(raw["Id"])
    raw_tier = str(raw.get("Tier__c") or raw.get("Customer_Tier__c") or "smb").strip().lower()
    raw_status = str(raw.get("Account_Status__c") or raw.get("Type") or "active").strip().lower()
    arr = float(raw.get("AnnualRevenue") or 0.0)
    owner = raw.get("Owner") or {}
    owner_email = owner.get("Email") if isinstance(owner, dict) else raw.get("OwnerEmail")
    updated_raw = raw.get("LastModifiedDate")
    updated_at = (
        datetime.fromisoformat(str(updated_raw).replace("Z", "+00:00"))
        if updated_raw
        else utc_now()
    )
    tags = [str(t) for t in raw.get("Tags__c", "").split(",") if t.strip()] if isinstance(
        raw.get("Tags__c"), str
    ) else list(raw.get("tags", []))

    external_ids = {"salesforce": sf_id}
    if raw.get("Zendesk_Org_Id__c"):
        external_ids["zendesk"] = str(raw["Zendesk_Org_Id__c"])

    return CustomerRecord(
        canonical_id=str(raw.get("Canonical_Id__c") or f"cust_sf_{sf_id.lower()}"),
        name=str(raw.get("ContactName") or raw.get("Primary_Contact_Name__c") or raw["Name"]),
        email=str(raw.get("ContactEmail") or raw.get("Primary_Contact_Email__c")),
        company=str(raw["Name"]),
        tier=_SF_TIER_MAP.get(raw_tier, "smb"),
        account_status=_SF_STATUS_MAP.get(raw_status, "active"),
        arr_usd=arr,
        owner_email=str(owner_email) if owner_email else None,
        external_ids=external_ids,
        tags=tags,
        source="salesforce",
        updated_at=updated_at,
    )


def map_zendesk_to_canonical(
    raw: dict[str, Any],
    *,
    requester_email: str | None = None,
    assignee_email: str | None = None,
    customer_id: str | None = None,
) -> SupportTicket:
    """Normalize a raw Zendesk v2 ticket payload into SupportTicket."""
    ext_id = str(raw["id"])
    raw_status = str(raw.get("status") or "open").strip().lower()
    raw_priority = str(raw.get("priority") or "normal").strip().lower()

    created_raw = raw.get("created_at")
    updated_raw = raw.get("updated_at")
    created_at = (
        datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
        if created_raw
        else utc_now()
    )
    updated_at = (
        datetime.fromisoformat(str(updated_raw).replace("Z", "+00:00"))
        if updated_raw
        else created_at
    )

    resolved_requester = (
        requester_email
        or raw.get("requester_email")
        or f"requester-{raw.get('requester_id', ext_id)}@unknown.invalid"
    )
    raw_comments = raw.get("comments", [])
    comments = [
        TicketComment.model_validate(c) if not isinstance(c, TicketComment) else c
        for c in raw_comments
    ]

    return SupportTicket(
        canonical_id=str(raw.get("canonical_id") or f"tkt_zd_{ext_id}"),
        external_id=ext_id,
        source="zendesk",
        customer_id=customer_id or raw.get("customer_id"),
        requester_email=str(resolved_requester),
        subject=str(raw["subject"]),
        description=str(raw.get("description") or raw["subject"]),
        status=_ZD_STATUS_MAP.get(raw_status, "open"),
        priority=_ZD_PRIORITY_MAP.get(raw_priority, "normal"),
        assignee_email=assignee_email or raw.get("assignee_email"),
        comments=comments,
        tags=[str(t) for t in raw.get("tags", [])],
        created_at=created_at,
        updated_at=updated_at,
    )
