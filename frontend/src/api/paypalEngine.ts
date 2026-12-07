export interface OrderRecord {
  order_id: string;
  request_id: string;
  sku: string;
  description: string;
  amount_cents: number;
  currency: string;
  status: 'CREATED' | 'APPROVED' | 'CAPTURED' | string;
  mode: string;
  approve_url?: string | null;
  capture_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface LedgerEntry {
  entry_id: number;
  order_id: string;
  entry_type: 'GROSS_CREDIT' | 'PROCESSOR_FEE_DEBIT' | 'NET_SETTLEMENT' | string;
  amount_cents: number;
  currency: string;
  reference: string;
  created_at: string;
}

export interface WebhookLog {
  transmission_id: string;
  event_type: string;
  order_id: string | null;
  verified: number | boolean;
  received_at: string;
}

export interface LedgerSummary {
  gross_captured_cents: number;
  net_settled_cents: number;
  orders: OrderRecord[];
  ledger_entries: LedgerEntry[];
  webhook_events: WebhookLog[];
}

export interface SkuProduct {
  sku: string;
  title: string;
  subtitle: string;
  amountCents: number;
  currency: string;
}

export const CATALOG_SKUS: SkuProduct[] = [
  {
    sku: 'SPECLAB-PRO',
    title: 'SpecLab Scientific Research Suite',
    subtitle: 'Full AsLS + Savitzky-Golay IR/Raman Spectral Workstation License',
    amountCents: 4900,
    currency: 'USD',
  },
  {
    sku: 'AGENTOPS-AUDIT',
    title: 'AgentOps Architecture Sprint',
    subtitle: 'DAG Rollback, HITL Gate & OpenTelemetry Instrumentation Review',
    amountCents: 19900,
    currency: 'USD',
  },
  {
    sku: 'FRONTIER-LAB-BUILD',
    title: 'Custom Scientific Web Simulator',
    subtitle: 'Bespoke React 19 + TypeScript Physics Engine & Interactive Plotter',
    amountCents: 49900,
    currency: 'USD',
  },
  {
    sku: 'OPEN-SCIENCE-SPONSOR',
    title: 'Open-Source Sponsor Tier',
    subtitle: 'Support Subrat Labs Public AI & Computational Chemistry Releases',
    amountCents: 1500,
    currency: 'USD',
  },
];

export function formatMoney(cents: number, currency = 'USD'): string {
  return `${currency} ${(cents / 100).toFixed(2)}`;
}

export function buildPayPalMeUrl(handle: string, amountCents: number, currency = 'USD'): string {
  const clean = handle.trim().replace(/^@/, '').replace(/^https?:\/\/(www\.)?paypal\.me\//i, '').replace(/\/+$/, '');
  if (!clean) return '';
  return `https://www.paypal.com/paypalme/${encodeURIComponent(clean)}/${(amountCents / 100).toFixed(2)}${currency}`;
}

export class LocalSandboxLedgerEngine {
  private orders: OrderRecord[] = [];
  private entries: LedgerEntry[] = [];
  private webhooks: WebhookLog[] = [];
  private nextEntryId = 1;

  constructor(seedDefault = true) {
    if (seedDefault) {
      const { order } = this.createOrder('SPECLAB-PRO', 'SpecLab Scientific Research Suite', 4900, 'USD', 'seed-init-001');
      this.approveOrder(order.order_id);
      this.captureOrder(order.order_id);
      this.simulateWebhook(order.order_id);
    }
  }

  createOrder(sku: string, description: string, amountCents: number, currency: string, requestId: string): { idempotent_replay: boolean; order: OrderRecord } {
    if (amountCents <= 0) throw new Error('amount_cents must be > 0');
    const existing = this.orders.find((o) => o.request_id === requestId);
    if (existing) return { idempotent_replay: true, order: { ...existing } };

    const now = new Date().toISOString();
    const order: OrderRecord = {
      order_id: `PP-SIM-${Math.random().toString(16).slice(2, 10).toUpperCase()}`,
      request_id: requestId,
      sku,
      description,
      amount_cents: amountCents,
      currency,
      status: 'CREATED',
      mode: 'sandbox_client_mirror',
      approve_url: '#local-approve',
      capture_id: null,
      created_at: now,
      updated_at: now,
    };
    this.orders.unshift(order);
    return { idempotent_replay: false, order: { ...order } };
  }

  approveOrder(orderId: string): OrderRecord {
    const o = this.orders.find((x) => x.order_id === orderId);
    if (!o) throw new Error('Order not found');
    if (o.status === 'CAPTURED') throw new Error('Order already captured');
    o.status = 'APPROVED';
    o.updated_at = new Date().toISOString();
    return { ...o };
  }

  captureOrder(orderId: string): { order: OrderRecord; capture_id: string } {
    const o = this.orders.find((x) => x.order_id === orderId);
    if (!o) throw new Error('Order not found');
    if (o.status === 'CAPTURED') throw new Error('409 Conflict: Order already captured');
    if (o.status !== 'APPROVED') throw new Error('409 Conflict: Order must be APPROVED before capture');

    const capId = `CAP-${Math.random().toString(16).slice(2, 12).toUpperCase()}`;
    const fee = Math.max(1, Math.round(o.amount_cents * 0.0349) + 49);
    const net = o.amount_cents - fee;
    const now = new Date().toISOString();

    o.status = 'CAPTURED';
    o.capture_id = capId;
    o.updated_at = now;

    this.entries.unshift(
      { entry_id: this.nextEntryId++, order_id: o.order_id, entry_type: 'NET_SETTLEMENT', amount_cents: net, currency: o.currency, reference: `capture:${capId}`, created_at: now },
      { entry_id: this.nextEntryId++, order_id: o.order_id, entry_type: 'PROCESSOR_FEE_DEBIT', amount_cents: -fee, currency: o.currency, reference: `fee:${capId}`, created_at: now },
      { entry_id: this.nextEntryId++, order_id: o.order_id, entry_type: 'GROSS_CREDIT', amount_cents: o.amount_cents, currency: o.currency, reference: `capture:${capId}`, created_at: now }
    );
    return { order: { ...o }, capture_id: capId };
  }

  simulateWebhook(orderId: string, txId?: string): { duplicate_replay: boolean; transmission_id: string } {
    const id = txId || `WH-${Math.random().toString(16).slice(2, 12).toUpperCase()}`;
    if (this.webhooks.some((w) => w.transmission_id === id)) {
      return { duplicate_replay: true, transmission_id: id };
    }
    this.webhooks.unshift({
      transmission_id: id,
      event_type: 'PAYMENT.CAPTURE.COMPLETED',
      order_id: orderId,
      verified: true,
      received_at: new Date().toISOString(),
    });
    return { duplicate_replay: false, transmission_id: id };
  }

  summary(): LedgerSummary {
    const gross = this.entries.filter((e) => e.entry_type === 'GROSS_CREDIT').reduce((a, b) => a + b.amount_cents, 0);
    const net = this.entries.filter((e) => e.entry_type === 'NET_SETTLEMENT').reduce((a, b) => a + b.amount_cents, 0);
    return {
      gross_captured_cents: gross,
      net_settled_cents: net,
      orders: [...this.orders],
      ledger_entries: [...this.entries],
      webhook_events: [...this.webhooks],
    };
  }

  toCsv(): string {
    const header = 'entry_id,order_id,entry_type,amount_cents,currency,reference,created_at';
    const rows = this.entries.map(
      (r) => `${r.entry_id},${r.order_id},${r.entry_type},${r.amount_cents},${r.currency},${r.reference},${r.created_at}`
    );
    return [header, ...rows].join('\n');
  }
}
