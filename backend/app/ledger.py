"""ACID SQLite double-entry payment & idempotency ledger."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PaymentLedger:
    """Manages idempotent PayPal Orders v2 records, financial ledger entries, and webhook deduplication."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL UNIQUE,
                    sku TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
                    currency TEXT NOT NULL,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    approve_url TEXT,
                    capture_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ledger_entries (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id TEXT NOT NULL,
                    entry_type TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL,
                    reference TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(order_id) REFERENCES orders(order_id)
                );

                CREATE TABLE IF NOT EXISTS webhook_events (
                    transmission_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    order_id TEXT,
                    verified INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    received_at TEXT NOT NULL
                );
                """
            )

    def get_order_by_request_id(self, request_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM orders WHERE request_id = ?", (request_id,)).fetchone()
            return dict(row) if row else None

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            return dict(row) if row else None

    def insert_order(
        self,
        *,
        order_id: str,
        request_id: str,
        sku: str,
        description: str,
        amount_cents: int,
        currency: str,
        status: str,
        mode: str,
        approve_url: str | None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_id, request_id, sku, description, amount_cents, currency,
                    status, mode, approve_url, capture_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (order_id, request_id, sku, description, amount_cents, currency, status, mode, approve_url, now, now),
            )
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            return dict(row)

    def update_order_status(self, order_id: str, status: str, capture_id: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE orders
                SET status = ?, capture_id = COALESCE(?, capture_id), updated_at = ?
                WHERE order_id = ?
                """,
                (status, capture_id, now, order_id),
            )
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if not row:
                raise KeyError(order_id)
            return dict(row)

    def credit_capture_once(
        self,
        *,
        order_id: str,
        capture_id: str,
        amount_cents: int,
        currency: str,
        reference: str,
    ) -> dict[str, Any]:
        """Atomically transition order to CAPTURED and write fee + net revenue rows once."""
        now = utc_now_iso()
        with self._conn() as conn:
            existing = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if not existing:
                raise KeyError(order_id)
            if existing["status"] == "CAPTURED":
                raise ValueError("Order already captured")

            fee_cents = max(1, round(amount_cents * 0.0349) + 49) if currency == "USD" else max(1, round(amount_cents * 0.039))
            net_cents = amount_cents - fee_cents

            conn.execute(
                "UPDATE orders SET status = 'CAPTURED', capture_id = ?, updated_at = ? WHERE order_id = ?",
                (capture_id, now, order_id),
            )
            conn.execute(
                """
                INSERT INTO ledger_entries (order_id, entry_type, amount_cents, currency, reference, created_at)
                VALUES (?, 'GROSS_CREDIT', ?, ?, ?, ?),
                       (?, 'PROCESSOR_FEE_DEBIT', ?, ?, ?, ?)
                """,
                (order_id, amount_cents, currency, reference, now, order_id, -fee_cents, currency, f"fee:{capture_id}", now),
            )
            conn.execute(
                """
                INSERT INTO ledger_entries (order_id, entry_type, amount_cents, currency, reference, created_at)
                VALUES (?, 'NET_SETTLEMENT', ?, ?, ?, ?)
                """,
                (order_id, net_cents, currency, reference, now),
            )
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            return dict(row)

    def record_webhook_idempotent(
        self,
        *,
        transmission_id: str,
        event_type: str,
        order_id: str | None,
        verified: bool,
        payload: dict[str, Any],
    ) -> bool:
        """Store webhook transmission once; returns True if newly inserted, False if duplicate replay."""
        now = utc_now_iso()
        with self._conn() as conn:
            found = conn.execute(
                "SELECT transmission_id FROM webhook_events WHERE transmission_id = ?", (transmission_id,)
            ).fetchone()
            if found:
                return False
            conn.execute(
                """
                INSERT INTO webhook_events (transmission_id, event_type, order_id, verified, payload_json, received_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (transmission_id, event_type, order_id, int(verified), json.dumps(payload), now),
            )
            return True

    def summary(self) -> dict[str, Any]:
        with self._conn() as conn:
            orders = [dict(r) for r in conn.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 50").fetchall()]
            entries = [dict(r) for r in conn.execute("SELECT * FROM ledger_entries ORDER BY entry_id DESC LIMIT 80").fetchall()]
            webhooks = [dict(r) for r in conn.execute("SELECT transmission_id, event_type, order_id, verified, received_at FROM webhook_events ORDER BY received_at DESC LIMIT 30").fetchall()]
            gross_row = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM ledger_entries WHERE entry_type = 'GROSS_CREDIT'"
            ).fetchone()
            net_row = conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM ledger_entries WHERE entry_type = 'NET_SETTLEMENT'"
            ).fetchone()
            return {
                "gross_captured_cents": int(gross_row["total"]),
                "net_settled_cents": int(net_row["total"]),
                "orders": orders,
                "ledger_entries": entries,
                "webhook_events": webhooks,
            }
