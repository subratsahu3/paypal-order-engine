"""Automated test suite for PayPal REST v2 Engine, idempotency ledger & webhook verifier."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=str(tmp_path / "test_ledger.db"))
    return TestClient(app)


def test_order_creation_and_request_id_idempotency(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    headers = {"PayPal-Request-Id": "req-speclab-001"}
    payload = {"sku": "SPECLAB-PRO", "description": "SpecLab Pro Research License", "amount_cents": 4900, "currency": "USD"}

    r1 = client.post("/api/orders", json=payload, headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["idempotent_replay"] is False
    assert d1["order"]["status"] == "CREATED"

    r2 = client.post("/api/orders", json=payload, headers=headers)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["idempotent_replay"] is True
    assert d2["order"]["order_id"] == d1["order"]["order_id"]


def test_approve_capture_ledger_accounting_and_double_capture_rejection(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    created = client.post(
        "/api/orders",
        json={"sku": "AGENTOPS-AUDIT", "description": "AgentOps DAG Audit", "amount_cents": 19900, "currency": "USD"},
        headers={"PayPal-Request-Id": "req-agentops-1"},
    ).json()["order"]
    order_id = created["order_id"]

    # Must approve before capture in sandbox simulator
    r_early = client.post(f"/api/orders/{order_id}/capture")
    assert r_early.status_code == 409

    r_app = client.post(f"/api/orders/{order_id}/approve-sim")
    assert r_app.status_code == 200
    assert r_app.json()["order"]["status"] == "APPROVED"

    r_cap = client.post(f"/api/orders/{order_id}/capture")
    assert r_cap.status_code == 200
    assert r_cap.json()["order"]["status"] == "CAPTURED"

    # Double-capture blocked
    r_dup = client.post(f"/api/orders/{order_id}/capture")
    assert r_dup.status_code == 409

    ledger = client.get("/api/ledger").json()
    assert ledger["gross_captured_cents"] == 19900
    assert ledger["net_settled_cents"] < 19900
    assert ledger["net_settled_cents"] > 18000
    assert len(ledger["ledger_entries"]) == 3


def test_webhook_signature_verification_and_replay_deduplication(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    order = client.post(
        "/api/orders",
        json={"sku": "SUPPORT-PACK", "description": "Open Science Sponsor", "amount_cents": 2500, "currency": "USD"},
        headers={"PayPal-Request-Id": "req-wh-1"},
    ).json()["order"]

    # Reject missing/unsigned headers
    bad = client.post("/api/webhooks/paypal", json={"event_type": "PAYMENT.CAPTURE.COMPLETED"})
    assert bad.status_code == 401

    # Valid HMAC webhook verification & replay deduplication
    tx_id = "WH-TEST-REPLAY-99"
    tx_time = datetime.now(timezone.utc).isoformat()
    ev_payload = {"event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": {"supplementary_data": {"related_ids": {"order_id": order["order_id"]}}}}
    sig = client.app.state.pp.compute_local_hmac(tx_id, tx_time, ev_payload)
    valid_headers = {
        "paypal-transmission-id": tx_id,
        "paypal-transmission-time": tx_time,
        "paypal-transmission-sig": sig,
        "paypal-cert-url": "https://api.sandbox.paypal.com/v1/notifications/certs/CERT",
        "paypal-auth-algo": "SHA256withRSA",
    }

    w1 = client.post("/api/webhooks/paypal", json=ev_payload, headers=valid_headers)
    assert w1.status_code == 200
    assert w1.json()["duplicate_replay"] is False

    w2 = client.post("/api/webhooks/paypal", json=ev_payload, headers=valid_headers)
    assert w2.status_code == 200
    assert w2.json()["duplicate_replay"] is True


def test_public_config_never_leaks_secrets(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    res = client.get("/api/config/public")
    assert res.status_code == 200
    data = res.json()
    assert "paypal_client_secret" not in data
    assert "local_hmac_secret" not in data
