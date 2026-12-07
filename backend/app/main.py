"""FastAPI REST v2 Service for PayPal Orders, Idempotent SQLite Ledger & Webhook Verification."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import uuid

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import load_settings
from .ledger import PaymentLedger
from .paypal_client import PayPalRestClient


class CreateOrderRequest(BaseModel):
    sku: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1, max_length=160)
    amount_cents: int = Field(..., gt=0, le=100_000_00)
    currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    return_url: str = Field(default="http://localhost:8000/?status=approved")
    cancel_url: str = Field(default="http://localhost:8000/?status=cancelled")


def create_app(db_path: str | None = None) -> FastAPI:
    settings = load_settings()
    ledger = PaymentLedger(db_path or settings.db_path)
    pp = PayPalRestClient(settings)

    app = FastAPI(
        title="PayPal REST v2 Order & Ledger Engine — Subrat Labs",
        version="1.0.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = settings
    app.state.ledger = ledger
    app.state.pp = pp

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mode": settings.paypal_mode,
            "live_api_configured": settings.is_live_api_configured,
        }

    @app.get("/api/config/public")
    def public_config() -> dict[str, Any]:
        # Only expose non-secret public fields (never secret/hmac!)
        return {
            "paypal_mode": settings.paypal_mode,
            "live_api_configured": settings.is_live_api_configured,
            "paypal_client_id": settings.paypal_client_id if settings.is_live_api_configured else "",
            "paypal_me_handle": settings.paypal_me_handle,
        }

    @app.post("/api/orders")
    async def create_order(
        body: CreateOrderRequest,
        paypal_request_id: str | None = Header(default=None, alias="PayPal-Request-Id"),
    ) -> dict[str, Any]:
        req_id = (paypal_request_id or "").strip() or uuid.uuid4().hex
        existing = ledger.get_order_by_request_id(req_id)
        if existing:
            return {"idempotent_replay": True, "order": existing}

        remote = await pp.create_order(
            sku=body.sku,
            description=body.description,
            amount_cents=body.amount_cents,
            currency=body.currency,
            request_id=req_id,
            return_url=body.return_url,
            cancel_url=body.cancel_url,
        )
        order = ledger.insert_order(
            order_id=remote["id"],
            request_id=req_id,
            sku=body.sku,
            description=body.description,
            amount_cents=body.amount_cents,
            currency=body.currency,
            status=remote["status"],
            mode=remote["mode"],
            approve_url=remote.get("approve_url"),
        )
        return {"idempotent_replay": False, "order": order}

    @app.post("/api/orders/{order_id}/approve-sim")
    def approve_order_simulator(order_id: str) -> dict[str, Any]:
        if settings.is_live_api_configured:
            raise HTTPException(status_code=400, detail="Use PayPal approve_url when live/sandbox API keys are configured")
        order = ledger.get_order(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["status"] == "CAPTURED":
            raise HTTPException(status_code=409, detail="Order already captured")
        updated = ledger.update_order_status(order_id, "APPROVED")
        return {"order": updated}

    @app.post("/api/orders/{order_id}/capture")
    async def capture_order(order_id: str) -> dict[str, Any]:
        order = ledger.get_order(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["status"] == "CAPTURED":
            raise HTTPException(status_code=409, detail="Order already captured")
        if not settings.is_live_api_configured and order["status"] != "APPROVED":
            raise HTTPException(status_code=409, detail="Sandbox simulator order must be APPROVED before capture")

        cap = await pp.capture_order(order_id, order["request_id"])
        try:
            updated = ledger.credit_capture_once(
                order_id=order_id,
                capture_id=cap["capture_id"],
                amount_cents=order["amount_cents"],
                currency=order["currency"],
                reference=f"capture:{cap['capture_id']}",
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"order": updated, "capture_id": cap["capture_id"]}

    @app.post("/api/webhooks/paypal")
    async def receive_webhook(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = await request.json()
        verification = await pp.verify_webhook_signature(dict(request.headers), payload)
        if not verification.get("verified"):
            raise HTTPException(status_code=401, detail=verification.get("reason", "Invalid webhook signature"))

        transmission_id = request.headers.get("paypal-transmission-id", "")
        event_type = str(payload.get("event_type", "PAYMENT.CAPTURE.COMPLETED"))
        resource = payload.get("resource") or {}
        related = (resource.get("supplementary_data") or {}).get("related_ids") or {}
        order_id = related.get("order_id") or resource.get("id")

        is_new = ledger.record_webhook_idempotent(
            transmission_id=transmission_id,
            event_type=event_type,
            order_id=order_id,
            verified=True,
            payload=payload,
        )
        return {
            "accepted": True,
            "duplicate_replay": not is_new,
            "transmission_id": transmission_id,
            "event_type": event_type,
            "verification": verification,
        }

    @app.post("/api/webhooks/simulate-signed/{order_id}")
    async def simulate_signed_webhook(order_id: str) -> dict[str, Any]:
        """Generates a real signed local-HMAC PayPal PAYMENT.CAPTURE.COMPLETED webhook and delivers it through verification."""
        if settings.is_live_api_configured:
            raise HTTPException(status_code=400, detail="Signed simulator helper disabled when live/sandbox keys are active")
        order = ledger.get_order(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        tx_id = f"WH-{uuid.uuid4().hex[:12].upper()}"
        tx_time = datetime.now(timezone.utc).isoformat()
        payload = {
            "id": f"EVT-{uuid.uuid4().hex[:8].upper()}",
            "event_type": "PAYMENT.CAPTURE.COMPLETED",
            "resource": {
                "id": order.get("capture_id") or f"CAP-{order_id}",
                "status": "COMPLETED",
                "amount": {"currency_code": order["currency"], "value": f"{order['amount_cents'] / 100:.2f}"},
                "supplementary_data": {"related_ids": {"order_id": order_id}},
            },
        }
        sig = pp.compute_local_hmac(tx_id, tx_time, payload)
        fake_headers = {
            "paypal-transmission-id": tx_id,
            "paypal-transmission-time": tx_time,
            "paypal-transmission-sig": sig,
            "paypal-cert-url": "https://api.sandbox.paypal.com/v1/notifications/certs/CERT-SIM",
            "paypal-auth-algo": "SHA256withRSA",
        }
        verification = await pp.verify_webhook_signature(fake_headers, payload)
        is_new = ledger.record_webhook_idempotent(
            transmission_id=tx_id,
            event_type=payload["event_type"],
            order_id=order_id,
            verified=bool(verification["verified"]),
            payload=payload,
        )
        return {"accepted": True, "duplicate_replay": not is_new, "transmission_id": tx_id, "verification": verification}

    @app.get("/api/ledger")
    def get_ledger() -> dict[str, Any]:
        return ledger.summary()

    @app.get("/api/ledger.csv")
    def export_ledger_csv() -> Response:
        data = ledger.summary()
        lines = ["entry_id,order_id,entry_type,amount_cents,currency,reference,created_at"]
        for row in data["ledger_entries"]:
            lines.append(
                f"{row['entry_id']},{row['order_id']},{row['entry_type']},{row['amount_cents']},{row['currency']},{row['reference']},{row['created_at']}"
            )
        return Response(content="\n".join(lines), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=paypal_ledger.csv"})

    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()
