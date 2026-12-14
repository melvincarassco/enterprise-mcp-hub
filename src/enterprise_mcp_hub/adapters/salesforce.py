"""Salesforce adapters: stateful local mock + real REST API vXX.0 HTTP stub."""

from __future__ import annotations

from typing import Any

import httpx

from enterprise_mcp_hub.adapters.base import AdapterError, ResourceNotFoundError
from enterprise_mcp_hub.adapters.mock_data import seed_salesforce_customers
from enterprise_mcp_hub.schemas import (
    AccountStatus,
    CustomerRecord,
    CustomerTier,
    map_salesforce_to_canonical,
    utc_now,
)


def _escape_soql(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class MockSalesforceAdapter:
    """In-memory Salesforce adapter for zero-credential local execution and testing."""

    def __init__(self, customers: list[CustomerRecord] | None = None) -> None:
        seeded = customers if customers is not None else seed_salesforce_customers()
        self._by_id: dict[str, CustomerRecord] = {c.canonical_id: c for c in seeded}

    async def get_customer(self, query: str) -> CustomerRecord | None:
        needle = query.strip().lower()
        if not needle:
            return None

        for customer in self._by_id.values():
            sf_id = customer.external_ids.get("salesforce", "").lower()
            if needle in {
                customer.canonical_id.lower(),
                customer.email.lower(),
                sf_id,
            }:
                return customer.model_copy(deep=True)

        for customer in self._by_id.values():
            if needle in customer.company.lower() or needle in customer.name.lower():
                return customer.model_copy(deep=True)
        return None

    async def update_customer_tier(
        self,
        customer_id: str,
        *,
        new_tier: CustomerTier | None = None,
        account_status: AccountStatus | None = None,
        note: str | None = None,
    ) -> CustomerRecord:
        existing = await self.get_customer(customer_id)
        if existing is None:
            raise ResourceNotFoundError(f"Salesforce customer not found for {customer_id!r}")

        tags = list(existing.tags)
        if note:
            tags.append(f"note:{note[:60]}")

        updated = existing.model_copy(
            update={
                "tier": new_tier or existing.tier,
                "account_status": account_status or existing.account_status,
                "tags": tags,
                "updated_at": utc_now(),
            }
        )
        self._by_id[updated.canonical_id] = updated
        return updated.model_copy(deep=True)


class HttpSalesforceAdapter:
    """Salesforce REST API adapter stub ready for live OAuth bearer tokens."""

    def __init__(
        self,
        *,
        instance_url: str,
        access_token: str,
        api_version: str = "v61.0",
        timeout_seconds: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.instance_url = instance_url.rstrip("/")
        self.access_token = access_token
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds
        self._external_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _base_api_url(self) -> str:
        return f"{self.instance_url}/services/data/{self.api_version}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        url = f"{self._base_api_url()}{path}"
        if self._external_client is not None:
            response = await self._external_client.request(
                method,
                url,
                headers=self._headers(),
                params=params,
                json=json_body,
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.request(
                    method,
                    url,
                    headers=self._headers(),
                    params=params,
                    json=json_body,
                )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AdapterError(
                f"Salesforce API error {exc.response.status_code}: {exc.response.text}"
            ) from exc
        return response

    async def get_customer(self, query: str) -> CustomerRecord | None:
        escaped = _escape_soql(query.strip())
        if not escaped:
            return None

        soql = (
            "SELECT Id, Name, AnnualRevenue, Tier__c, Account_Status__c, "
            "Primary_Contact_Name__c, Primary_Contact_Email__c, Owner.Email, "
            "Zendesk_Org_Id__c, LastModifiedDate "
            "FROM Account "
            f"WHERE Primary_Contact_Email__c = '{escaped}' "
            f"OR Id = '{escaped}' "
            f"OR Name LIKE '%{escaped}%' "
            "LIMIT 1"
        )
        response = await self._request("GET", "/query", params={"q": soql})
        payload = response.json()
        records = payload.get("records") or []
        if not records:
            return None
        return map_salesforce_to_canonical(records[0])

    async def update_customer_tier(
        self,
        customer_id: str,
        *,
        new_tier: CustomerTier | None = None,
        account_status: AccountStatus | None = None,
        note: str | None = None,
    ) -> CustomerRecord:
        current = await self.get_customer(customer_id)
        if current is None:
            raise ResourceNotFoundError(f"Salesforce customer not found for {customer_id!r}")

        sf_id = current.external_ids.get("salesforce", customer_id)
        patch_body: dict[str, Any] = {}
        if new_tier is not None:
            patch_body["Tier__c"] = new_tier
        if account_status is not None:
            patch_body["Account_Status__c"] = account_status
        if note is not None:
            patch_body["Description"] = note

        if patch_body:
            await self._request("PATCH", f"/sobjects/Account/{sf_id}", json_body=patch_body)

        refreshed = await self.get_customer(sf_id)
        if refreshed is None:
            raise AdapterError(f"Salesforce account {sf_id!r} disappeared after PATCH.")
        return refreshed
