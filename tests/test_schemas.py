"""Tests for canonical Pydantic schemas and cross-vendor normalization."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from enterprise_mcp_hub.schemas import (
    CustomerRecord,
    SupportTicket,
    map_salesforce_to_canonical,
    map_zendesk_to_canonical,
)


def test_customer_record_normalizes_emails_and_rejects_invalid() -> None:
    record = CustomerRecord(
        canonical_id="cust_1",
        name="Sarah Chen",
        email="  SARAH.CHEN@ACME.IO ",
        company="Acme Corp",
        tier="enterprise",
        account_status="active",
        arr_usd=240_000.0,
        owner_email="ALEX@OURHUB.IO",
    )
    assert record.email == "sarah.chen@acme.io"
    assert record.owner_email == "alex@ourhub.io"

    with pytest.raises(ValidationError):
        CustomerRecord(
            canonical_id="cust_bad",
            name="Bad",
            email="not-an-email",
            company="Bad Co",
        )

    with pytest.raises(ValidationError):
        CustomerRecord(
            canonical_id="cust_neg",
            name="Neg",
            email="a@b.io",
            company="Neg Co",
            arr_usd=-10.0,
        )


def test_support_ticket_forbids_extra_fields_and_normalizes_email() -> None:
    ticket = SupportTicket(
        canonical_id="tkt_1",
        external_id="1",
        requester_email="USER@EXAMPLE.COM",
        subject="Test subject",
        description="Test body",
        assignee_email="AGENT@EXAMPLE.COM",
    )
    assert ticket.requester_email == "user@example.com"
    assert ticket.assignee_email == "agent@example.com"

    with pytest.raises(ValidationError):
        SupportTicket(
            canonical_id="tkt_2",
            external_id="2",
            requester_email="user@example.com",
            subject="Test",
            description="Body",
            unexpected_field="nope",  # type: ignore[call-arg]
        )


def test_map_salesforce_payload_to_canonical_customer() -> None:
    raw = {
        "Id": "001xx000003DGbY",
        "Name": "Wayne Enterprises",
        "ContactName": "Lucius Fox",
        "ContactEmail": "Lucius.Fox@Wayne.com",
        "Tier__c": "Strategic",
        "Account_Status__c": "At Risk",
        "AnnualRevenue": 500000,
        "Owner": {"Email": "csm@ourhub.io"},
        "Zendesk_Org_Id__c": "zd_org_42",
        "Tags__c": "vip,soc2",
        "LastModifiedDate": "2026-12-10T10:00:00Z",
    }
    customer = map_salesforce_to_canonical(raw)
    assert customer.canonical_id == "cust_sf_001xx000003dgby"
    assert customer.tier == "enterprise"
    assert customer.account_status == "at_risk"
    assert customer.email == "lucius.fox@wayne.com"
    assert customer.external_ids == {"salesforce": "001xx000003DGbY", "zendesk": "zd_org_42"}
    assert customer.tags == ["vip", "soc2"]


def test_map_zendesk_payload_to_canonical_ticket() -> None:
    raw = {
        "id": 9007,
        "subject": "Rate limit spike",
        "description": "429 errors on webhook endpoint",
        "status": "hold",
        "priority": "medium",
        "requester_email": "Dev@Customer.IO",
        "tags": ["api", "rate-limit"],
        "created_at": "2026-12-12T08:00:00Z",
        "updated_at": "2026-12-12T09:00:00Z",
    }
    ticket = map_zendesk_to_canonical(raw, customer_id="cust_123")
    assert ticket.canonical_id == "tkt_zd_9007"
    assert ticket.external_id == "9007"
    assert ticket.status == "on_hold"
    assert ticket.priority == "normal"
    assert ticket.customer_id == "cust_123"
    assert ticket.requester_email == "dev@customer.io"
