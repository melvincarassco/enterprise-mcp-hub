"""Deterministic local mock datasets for MOCK_MODE=true execution and tests."""

from __future__ import annotations

from datetime import UTC, datetime

from enterprise_mcp_hub.schemas import (
    CustomerRecord,
    SupportTicket,
    TicketComment,
    map_salesforce_to_canonical,
    map_zendesk_to_canonical,
)


def seed_salesforce_customers() -> list[CustomerRecord]:
    """Build fresh canonical CustomerRecord fixtures from realistic Salesforce payloads."""
    raw_accounts = [
        {
            "Id": "001xx000003DGbY",
            "Canonical_Id__c": "cust_acme_001",
            "Name": "Acme Corp",
            "ContactName": "Sarah Chen",
            "ContactEmail": "sarah.chen@acme.io",
            "Tier__c": "Enterprise",
            "Account_Status__c": "Active",
            "AnnualRevenue": 240000.0,
            "Owner": {"Email": "alex.rivera@ourhub.io"},
            "Zendesk_Org_Id__c": "zd_org_9001",
            "Tags__c": "sso,eu-region,strategic",
            "LastModifiedDate": "2026-12-10T18:30:00Z",
        },
        {
            "Id": "001xx000003DHaK",
            "Canonical_Id__c": "cust_globex_002",
            "Name": "Globex Inc",
            "ContactName": "Marcus Vance",
            "ContactEmail": "marcus.vance@globex.io",
            "Tier__c": "Mid-Market",
            "Account_Status__c": "At Risk",
            "AnnualRevenue": 72000.0,
            "Owner": {"Email": "priya.nair@ourhub.io"},
            "Zendesk_Org_Id__c": "zd_org_9002",
            "Tags__c": "renewal-q1,billing-watch",
            "LastModifiedDate": "2026-12-11T09:15:00Z",
        },
        {
            "Id": "001xx000003DJmP",
            "Canonical_Id__c": "cust_initech_003",
            "Name": "Initech",
            "ContactName": "Peter Gibbons",
            "ContactEmail": "peter.gibbons@initech.com",
            "Tier__c": "SMB",
            "Account_Status__c": "Active",
            "AnnualRevenue": 14400.0,
            "Owner": {"Email": "sam.lee@ourhub.io"},
            "Zendesk_Org_Id__c": "zd_org_9003",
            "Tags__c": "self-serve",
            "LastModifiedDate": "2026-12-09T14:00:00Z",
        },
    ]
    return [map_salesforce_to_canonical(item) for item in raw_accounts]


def seed_zendesk_tickets() -> list[SupportTicket]:
    """Build fresh canonical SupportTicket fixtures from realistic Zendesk payloads."""
    raw_tickets = [
        {
            "id": 1042,
            "canonical_id": "tkt_zd_1042",
            "customer_id": "cust_acme_001",
            "requester_email": "sarah.chen@acme.io",
            "subject": "SSO SAML login failing across EU region",
            "description": (
                "All EU employees receive HTTP 403 InvalidSignature during Okta SAML "
                "assertion callback since 08:15 UTC."
            ),
            "status": "open",
            "priority": "urgent",
            "assignee_email": "tier2-oncall@ourhub.io",
            "tags": ["sso", "saml", "eu-region", "p1"],
            "created_at": "2026-12-14T08:20:00Z",
            "updated_at": "2026-12-14T09:05:00Z",
            "comments": [
                TicketComment(
                    author_email="sarah.chen@acme.io",
                    body="120 engineers are currently blocked from logging in.",
                    public=True,
                    created_at=datetime(2026, 12, 14, 8, 25, tzinfo=UTC),
                )
            ],
        },
        {
            "id": 1048,
            "canonical_id": "tkt_zd_1048",
            "customer_id": "cust_acme_001",
            "requester_email": "sarah.chen@acme.io",
            "subject": "Audit log export webhook latency",
            "description": "Nightly audit export webhook takes ~45s instead of <5s.",
            "status": "pending",
            "priority": "normal",
            "assignee_email": "platform-support@ourhub.io",
            "tags": ["webhooks", "audit"],
            "created_at": "2026-12-12T11:00:00Z",
            "updated_at": "2026-12-13T16:45:00Z",
        },
        {
            "id": 1051,
            "canonical_id": "tkt_zd_1051",
            "customer_id": "cust_globex_002",
            "requester_email": "marcus.vance@globex.io",
            "subject": "Invoice PDF generation error during renewal",
            "description": "Finance portal returns 500 when downloading Q1 renewal invoice.",
            "status": "open",
            "priority": "high",
            "assignee_email": "billing-ops@ourhub.io",
            "tags": ["billing", "renewal"],
            "created_at": "2026-12-13T15:10:00Z",
            "updated_at": "2026-12-14T07:30:00Z",
        },
        {
            "id": 1030,
            "canonical_id": "tkt_zd_1030",
            "customer_id": "cust_initech_003",
            "requester_email": "peter.gibbons@initech.com",
            "subject": "How to add read-only seats?",
            "description": "Looking for instructions to invite 3 read-only auditors.",
            "status": "solved",
            "priority": "low",
            "assignee_email": "support@ourhub.io",
            "tags": ["billing", "seats"],
            "created_at": "2026-12-05T10:00:00Z",
            "updated_at": "2026-12-05T13:20:00Z",
        },
    ]
    return [map_zendesk_to_canonical(item) for item in raw_tickets]
