"""Zapier workflow trigger adapters: stateful local mock + Catch Hook HTTP stub."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from enterprise_mcp_hub.adapters.base import AdapterError
from enterprise_mcp_hub.schemas import AutomationDispatchResult


class MockZapierAdapter:
    """In-memory Zapier adapter recording triggered workflows for local runs & tests."""

    def __init__(self) -> None:
        self.dispatches: list[AutomationDispatchResult] = []

    async def trigger_workflow(
        self,
        *,
        workflow_name: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> AutomationDispatchResult:
        del idempotency_key
        receipt = AutomationDispatchResult(
            dispatch_id=f"zap_{uuid.uuid4().hex[:10]}",
            workflow_name=workflow_name,
            status="accepted",
            target=f"mock://zapier/hooks/{workflow_name}",
            payload=dict(payload),
        )
        self.dispatches.append(receipt)
        return receipt.model_copy(deep=True)


class HttpZapierAdapter:
    """Zapier Catch Hook adapter stub posting JSON payloads over HTTPS."""

    def __init__(
        self,
        *,
        webhook_url: str,
        timeout_seconds: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.webhook_url = webhook_url
        self.timeout_seconds = timeout_seconds
        self._external_client = http_client

    async def trigger_workflow(
        self,
        *,
        workflow_name: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> AutomationDispatchResult:
        headers = {
            "Content-Type": "application/json",
            "X-Idempotency-Key": idempotency_key,
        }
        body = {
            "workflow_name": workflow_name,
            "idempotency_key": idempotency_key,
            "payload": payload,
        }

        if self._external_client is not None:
            response = await self._external_client.post(
                self.webhook_url,
                headers=headers,
                json=body,
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    self.webhook_url,
                    headers=headers,
                    json=body,
                )

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AdapterError(
                f"Zapier webhook error {exc.response.status_code}: {exc.response.text}"
            ) from exc

        resp_data = response.json() if response.content else {}
        dispatch_id = str(resp_data.get("id") or resp_data.get("request_id") or uuid.uuid4().hex)
        return AutomationDispatchResult(
            dispatch_id=dispatch_id,
            workflow_name=workflow_name,
            status="accepted",
            target=self.webhook_url,
            payload=dict(payload),
        )
