"""Async PayPal REST v2 Orders & Webhook Verification client with local Sandbox Simulator fallback."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
import uuid

import httpx

from .config import Settings

REQUIRED_PAYPAL_WEBHOOK_HEADERS = (
    "paypal-transmission-id",
    "paypal-transmission-time",
    "paypal-transmission-sig",
    "paypal-cert-url",
    "paypal-auth-algo",
)


class PayPalRestClient:
    """Handles OAuth2 token lifecycle, Orders v2 endpoints, and webhook signature validation."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cached_token: str | None = None
        self._token_expires_at: float = 0.0

    async def _get_access_token(self) -> str:
        now = time.monotonic()
        if self._cached_token and now < self._token_expires_at - 45:
            return self._cached_token

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.settings.base_url}/v1/oauth2/token",
                auth=(self.settings.paypal_client_id, self.settings.paypal_client_secret),
                data={"grant_type": "client_credentials"},
                headers={"Accept": "application/json"},
            )
            resp.raise_for_status()
            payload = resp.json()
            self._cached_token = payload["access_token"]
            self._token_expires_at = now + float(payload.get("expires_in", 300))
            return self._cached_token

    async def create_order(
        self,
        *,
        sku: str,
        description: str,
        amount_cents: int,
        currency: str,
        request_id: str,
        return_url: str,
        cancel_url: str,
    ) -> dict[str, Any]:
        value_str = f"{amount_cents / 100:.2f}"
        if not self.settings.is_live_api_configured:
            order_id = f"PP-SIM-{uuid.uuid5(uuid.NAMESPACE_OID, request_id).hex[:10].upper()}"
            return {
                "id": order_id,
                "status": "CREATED",
                "mode": "sandbox_simulator",
                "approve_url": f"#sim-approve/{order_id}",
                "raw": {"id": order_id, "status": "CREATED", "intent": "CAPTURE", "sku": sku, "value": value_str, "currency": currency},
            }

        token = await self._get_access_token()
        body = {
            "intent": "CAPTURE",
            "purchase_units": [
                {
                    "reference_id": sku,
                    "description": description,
                    "amount": {"currency_code": currency, "value": value_str},
                }
            ],
            "application_context": {
                "brand_name": "Subrat Labs",
                "user_action": "PAY_NOW",
                "return_url": return_url,
                "cancel_url": cancel_url,
            },
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.settings.base_url}/v2/checkout/orders",
                json=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "PayPal-Request-Id": request_id,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            approve_url = next((lnk["href"] for lnk in data.get("links", []) if lnk.get("rel") in {"approve", "payer-action"}), None)
            return {
                "id": data["id"],
                "status": data.get("status", "CREATED"),
                "mode": self.settings.paypal_mode,
                "approve_url": approve_url,
                "raw": data,
            }

    async def capture_order(self, order_id: str, request_id: str) -> dict[str, Any]:
        if not self.settings.is_live_api_configured:
            capture_id = f"CAP-{hashlib.sha256(order_id.encode()).hexdigest()[:12].upper()}"
            return {"order_id": order_id, "status": "COMPLETED", "capture_id": capture_id}

        token = await self._get_access_token()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.settings.base_url}/v2/checkout/orders/{order_id}/capture",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "PayPal-Request-Id": f"cap-{request_id}",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            captures = (data.get("purchase_units") or [{}])[0].get("payments", {}).get("captures", [])
            cap_id = captures[0]["id"] if captures else f"CAP-{order_id}"
            return {"order_id": data["id"], "status": data.get("status", "COMPLETED"), "capture_id": cap_id}

    def compute_local_hmac(self, transmission_id: str, transmission_time: str, payload: dict[str, Any]) -> str:
        """Deterministic SHA-256 HMAC digest used only when local simulator mode is active."""
        canonical = f"{transmission_id}|{transmission_time}|{json.dumps(payload, sort_keys=True, separators=(',', ':'))}"
        return hmac.new(self.settings.local_hmac_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()

    async def verify_webhook_signature(self, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        lowered = {k.lower(): v for k, v in headers.items()}
        missing = [h for h in REQUIRED_PAYPAL_WEBHOOK_HEADERS if not lowered.get(h)]
        if missing:
            return {"verified": False, "reason": f"Missing required PayPal webhook headers: {', '.join(missing)}"}

        if not self.settings.is_live_api_configured or not self.settings.paypal_webhook_id:
            expected = self.compute_local_hmac(
                lowered["paypal-transmission-id"], lowered["paypal-transmission-time"], payload
            )
            is_valid = hmac.compare_digest(expected, lowered["paypal-transmission-sig"])
            return {
                "verified": is_valid,
                "method": "local_hmac_simulator",
                "reason": "OK" if is_valid else "HMAC signature mismatch",
            }

        token = await self._get_access_token()
        verify_body = {
            "auth_algo": lowered["paypal-auth-algo"],
            "cert_url": lowered["paypal-cert-url"],
            "transmission_id": lowered["paypal-transmission-id"],
            "transmission_sig": lowered["paypal-transmission-sig"],
            "transmission_time": lowered["paypal-transmission-time"],
            "webhook_id": self.settings.paypal_webhook_id,
            "webhook_event": payload,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self.settings.base_url}/v1/notifications/verify-webhook-signature",
                json=verify_body,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
            resp.raise_for_status()
            data = resp.json()
            ok = data.get("verification_status") == "SUCCESS"
            return {"verified": ok, "method": "paypal_rest_api", "reason": data.get("verification_status", "FAILURE")}
