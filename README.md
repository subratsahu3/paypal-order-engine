# PayPal REST v2 Order & Ledger Engine (`Subrat Labs`)

[![Live Demo](https://img.shields.io/badge/LIVE_DEMO-Subrat_Labs-0070ba?style=for-the-badge&logo=paypal&logoColor=white)](https://subratsahu3.github.io/paypal-order-engine/)
[![CI](https://img.shields.io/badge/Pytest_%2B_Vitest-Automated_CI-10b981?style=for-the-badge&logo=githubactions&logoColor=white)](./.github/workflows/deploy.yml)

A full-stack **PayPal Orders v2 + Signed Webhook Verifier + ACID Double-Entry SQLite Ledger** built with **FastAPI (Python)** and **React 19 + TypeScript (Vite)** under **Subrat Labs** (`@subratsahu3`).

> Runs live against **real PayPal Sandbox/Live REST v2 APIs** when you set credentials in a local `.env` file, and seamlessly mirrors identical state-machine + idempotency guarantees in browser-only Sandbox mode on [GitHub Pages](https://subratsahu3.github.io/paypal-order-engine/) with **zero secrets exposed**.

---

## Core Engineering Guarantees
- **Idempotent Orders (`PayPal-Request-Id`)**: Replaying `POST /api/orders` with the same `PayPal-Request-Id` returns the existing persisted order without creating duplicate PayPal charges.
- **Strict State Machine (`CREATED -> APPROVED -> CAPTURED`)**: Unapproved or already-captured orders return `409 Conflict` to prevent double-capture accounting corruption.
- **Double-Entry Financial Ledger (SQLite)**: Atomic capture credits `GROSS_CREDIT`, debits `PROCESSOR_FEE_DEBIT`, and records `NET_SETTLEMENT`, exportable as `/api/ledger.csv`.
- **Webhook Signature Verification & Replay Protection**: Validates all 5 required PayPal headers (`paypal-transmission-id`, `paypal-transmission-time`, `paypal-transmission-sig`, `paypal-cert-url`, `paypal-auth-algo`) via `/v1/notifications/verify-webhook-signature` (or deterministic local HMAC-SHA256 in offline sandbox dev) and deduplicates repeated `transmission_id` deliveries.

---

## Local Setup With Your PayPal Account (Sandbox or Live)

1. Copy `.env.example` to `.env` (never commit `.env`!):
   ```bash
   cp .env.example .env
   ```
2. Add your PayPal Developer App **Sandbox** credentials from [developer.paypal.com](https://developer.paypal.com/dashboard/applications/sandbox) (or set your public `PAYPAL_ME_HANDLE`):
   ```env
   PAYPAL_MODE=sandbox
   PAYPAL_CLIENT_ID=your_sandbox_client_id
   PAYPAL_CLIENT_SECRET=your_sandbox_client_secret
   PAYPAL_WEBHOOK_ID=your_webhook_id
   PAYPAL_ME_HANDLE=your_public_handle
   ```
3. Run backend tests & server:
   ```bash
   cd backend
   pytest -v
   uvicorn app.main:app --reload --port 8000
   ```
4. Run frontend dev UI & tests:
   ```bash
   cd frontend
   npm install
   npm test
   npm run dev
   ```
