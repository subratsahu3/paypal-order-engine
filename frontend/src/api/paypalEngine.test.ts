import { describe, expect, it } from 'vitest';
import { LocalSandboxLedgerEngine, buildPayPalMeUrl } from './paypalEngine';

describe('PayPal client mirror & ledger engine', () => {
  it('enforces idempotent PayPal-Request-Id creation and prevents double capture', () => {
    const eng = new LocalSandboxLedgerEngine(false);
    const r1 = eng.createOrder('SPECLAB-PRO', 'SpecLab Pro', 4900, 'USD', 'req-123');
    expect(r1.idempotent_replay).toBe(false);

    const r2 = eng.createOrder('SPECLAB-PRO', 'SpecLab Pro', 4900, 'USD', 'req-123');
    expect(r2.idempotent_replay).toBe(true);
    expect(r2.order.order_id).toBe(r1.order.order_id);

    expect(() => eng.captureOrder(r1.order.order_id)).toThrow(/APPROVED/);
    eng.approveOrder(r1.order.order_id);
    eng.captureOrder(r1.order.order_id);
    expect(() => eng.captureOrder(r1.order.order_id)).toThrow(/already captured/);

    const sum = eng.summary();
    expect(sum.gross_captured_cents).toBe(4900);
    expect(sum.net_settled_cents).toBeGreaterThan(4500);
  });

  it('deduplicates repeated webhook transmission IDs cleanly and formats PayPal.Me links', () => {
    const eng = new LocalSandboxLedgerEngine(true);
    const orderId = eng.summary().orders[0].order_id;
    const w1 = eng.simulateWebhook(orderId, 'WH-FIXED-1');
    const w2 = eng.simulateWebhook(orderId, 'WH-FIXED-1');
    expect(w1.duplicate_replay).toBe(false);
    expect(w2.duplicate_replay).toBe(true);

    expect(buildPayPalMeUrl('subratsahu3', 4900, 'USD')).toBe('https://www.paypal.com/paypalme/subratsahu3/49.00USD');
    expect(buildPayPalMeUrl('', 4900, 'USD')).toBe('');
  });
});
