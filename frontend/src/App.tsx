import { useCallback, useEffect, useRef, useState } from 'react';
import {
  CATALOG_SKUS,
  LocalSandboxLedgerEngine,
  buildPayPalMeUrl,
  formatMoney,
  type LedgerSummary,
  type SkuProduct,
} from './api/paypalEngine';

function downloadText(filename: string, text: string, mime = 'text/csv') {
  const blob = new Blob([text], { type: mime });
  const u = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = u;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(u);
}

export default function App() {
  const mirrorRef = useRef<LocalSandboxLedgerEngine>(new LocalSandboxLedgerEngine(true));
  const [backendConnected, setBackendConnected] = useState<boolean>(false);
  const [apiModeLabel, setApiModeLabel] = useState<string>('Checking FastAPI Backend...');
  const [ledger, setLedger] = useState<LedgerSummary>(() => mirrorRef.current.summary());

  const [selectedSku, setSelectedSku] = useState<SkuProduct>(CATALOG_SKUS[0]);
  const [requestId, setRequestId] = useState<string>('req-subrat-001');
  const [paypalMeHandle, setPaypalMeHandle] = useState<string>('');
  const [busy, setBusy] = useState<boolean>(false);
  const [notice, setNotice] = useState<string>('');

  const showNotice = (msg: string) => {
    setNotice(msg);
    window.setTimeout(() => setNotice(''), 3400);
  };

  const refreshState = useCallback(async (isBackend: boolean) => {
    if (!isBackend) {
      setLedger(mirrorRef.current.summary());
      return;
    }
    try {
      const res = await fetch('/api/ledger');
      if (res.ok) setLedger(await res.json());
    } catch {
      setBackendConnected(false);
      setApiModeLabel('GitHub Pages Sandbox Mirror (Zero Secrets)');
      setLedger(mirrorRef.current.summary());
    }
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await fetch('/api/config/public');
        if (!res.ok) throw new Error('no backend');
        const cfg = await res.json();
        if (!alive) return;
        setBackendConnected(true);
        setApiModeLabel(
          cfg.live_api_configured
            ? `FastAPI Live (${cfg.paypal_mode.toUpperCase()} REST v2)`
            : 'FastAPI Local Sandbox + SQLite'
        );
        if (cfg.paypal_me_handle) setPaypalMeHandle(cfg.paypal_me_handle);
        refreshState(true);
      } catch {
        if (!alive) return;
        setBackendConnected(false);
        setApiModeLabel('GitHub Pages Sandbox Mirror (Zero Secrets)');
        setLedger(mirrorRef.current.summary());
      }
    })();
    return () => { alive = false; };
  }, [refreshState]);

  const handleCreateOrder = async () => {
    setBusy(true);
    try {
      const payload = {
        sku: selectedSku.sku,
        description: selectedSku.title,
        amount_cents: selectedSku.amountCents,
        currency: selectedSku.currency,
      };
      if (backendConnected) {
        const res = await fetch('/api/orders', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'PayPal-Request-Id': requestId || 'req-auto' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Create order failed');
        showNotice(
          data.idempotent_replay
            ? `Idempotent Replay: returned existing ${data.order.order_id}`
            : `Created PayPal Order ${data.order.order_id}`
        );
        await refreshState(true);
      } else {
        const data = mirrorRef.current.createOrder(
          payload.sku,
          payload.description,
          payload.amount_cents,
          payload.currency,
          requestId || `req-${Date.now()}`
        );
        showNotice(
          data.idempotent_replay
            ? `Idempotent Replay (PayPal-Request-Id matched): ${data.order.order_id}`
            : `Created Sandbox Order ${data.order.order_id}`
        );
        await refreshState(false);
      }
    } catch (err) {
      showNotice(`Error: ${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async (orderId: string) => {
    setBusy(true);
    try {
      if (backendConnected) {
        const res = await fetch(`/api/orders/${orderId}/approve-sim`, { method: 'POST' });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || 'Approve failed');
        await refreshState(true);
      } else {
        mirrorRef.current.approveOrder(orderId);
        await refreshState(false);
      }
      showNotice(`Buyer Approved Order ${orderId} -> Ready for Capture`);
    } catch (err) {
      showNotice(`Error: ${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleCapture = async (orderId: string) => {
    setBusy(true);
    try {
      if (backendConnected) {
        const res = await fetch(`/api/orders/${orderId}/capture`, { method: 'POST' });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || 'Capture failed');
        await refreshState(true);
        showNotice(`Captured ${orderId} (ID: ${d.capture_id}) & Credited Double-Entry Ledger`);
      } else {
        const res = mirrorRef.current.captureOrder(orderId);
        await refreshState(false);
        showNotice(`Captured ${orderId} (${res.capture_id}) & Credited Ledger`);
      }
    } catch (err) {
      showNotice(`Error: ${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const handleWebhookSim = async (orderId: string) => {
    setBusy(true);
    try {
      if (backendConnected) {
        const res = await fetch(`/api/webhooks/simulate-signed/${orderId}`, { method: 'POST' });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || 'Webhook failed');
        await refreshState(true);
        showNotice(`Verified Signed Webhook ${d.transmission_id} for ${orderId}`);
      } else {
        const d = mirrorRef.current.simulateWebhook(orderId);
        await refreshState(false);
        showNotice(`Verified & Logged Webhook ${d.transmission_id} for ${orderId}`);
      }
    } catch (err) {
      showNotice(`Error: ${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const paypalMeHref = buildPayPalMeUrl(paypalMeHandle, selectedSku.amountCents, selectedSku.currency);

  return (
    <div className="wrap">
      <header className="topbar">
        <div className="brand-box">
          <img src="emblem.png" alt="Subrat Labs" className="emblem" />
          <div>
            <div className="title">PayPal REST v2 Order &amp; Ledger Engine <span style={{ color: '#ffc439', fontSize: '0.78rem', fontFamily: 'var(--mono)' }}>// SUBRAT LABS</span></div>
            <div className="sub">Orders v2 + Idempotent PayPal-Request-Id + Signed Webhook Verifier + Double-Entry Accounting</div>
          </div>
        </div>
        <div className="pill-bar">
          <span className="mode-tag">{apiModeLabel}</span>
          <button
            type="button"
            className="btn"
            onClick={() => {
              if (backendConnected) window.open('/api/ledger.csv', '_blank');
              else downloadText('paypal_ledger.csv', mirrorRef.current.toCsv());
            }}
          >
            Export Ledger CSV
          </button>
          <a href="https://github.com/subratsahu3/paypal-order-engine" target="_blank" rel="noreferrer" className="btn">
            GitHub Repo &#8599;
          </a>
        </div>
      </header>

      {notice && (
        <div style={{ padding: '9px 14px', borderRadius: 10, background: 'rgba(0, 112, 186, 0.22)', border: '1px solid #00f0ff', fontFamily: 'var(--mono)', fontSize: '0.78rem', color: '#e0f2fe' }}>
          &#9670; {notice}
        </div>
      )}

      <section className="kpi-grid">
        <div className="kpi">
          <div className="kpi-k">Gross Captured Revenue</div>
          <div className="kpi-v" style={{ color: '#ffc439' }}>{formatMoney(ledger.gross_captured_cents)}</div>
        </div>
        <div className="kpi">
          <div className="kpi-k">Net Settlement (After Fee)</div>
          <div className="kpi-v" style={{ color: '#10b981' }}>{formatMoney(ledger.net_settled_cents)}</div>
        </div>
        <div className="kpi">
          <div className="kpi-k">Tracked Orders v2</div>
          <div className="kpi-v" style={{ color: '#00f0ff' }}>{ledger.orders.length}</div>
        </div>
        <div className="kpi">
          <div className="kpi-k">Verified Webhooks Logged</div>
          <div className="kpi-v" style={{ color: '#c084fc' }}>{ledger.webhook_events.length}</div>
        </div>
      </section>

      <section className="split">
        <aside className="card">
          <div className="card-h">&#9670; Create Idempotent PayPal Order</div>
          <div className="sku-list">
            {CATALOG_SKUS.map((sku) => (
              <button
                key={sku.sku}
                type="button"
                className={`sku-item ${selectedSku.sku === sku.sku ? 'active' : ''}`}
                onClick={() => setSelectedSku(sku)}
              >
                <div>
                  <div className="sku-title">{sku.title}</div>
                  <div className="sku-sub">{sku.subtitle}</div>
                </div>
                <div className="sku-price">{formatMoney(sku.amountCents, sku.currency)}</div>
              </button>
            ))}
          </div>

          <div className="field">
            <label htmlFor="reqid">PayPal-Request-Id (Idempotency Key — reuse to test dedupe)</label>
            <div style={{ display: 'flex', gap: 6 }}>
              <input id="reqid" style={{ flex: 1 }} value={requestId} onChange={(e) => setRequestId(e.target.value)} />
              <button type="button" className="btn" onClick={() => setRequestId(`req-${Math.random().toString(36).slice(2, 8)}`)}>New Key</button>
            </div>
          </div>

          <button type="button" disabled={busy} className="btn pp-gold" style={{ width: '100%', marginBottom: 14 }} onClick={handleCreateOrder}>
            POST /v2/checkout/orders ({formatMoney(selectedSku.amountCents, selectedSku.currency)})
          </button>

          <div style={{ borderTop: '1px solid rgba(255,255,255,0.1)', paddingTop: 12 }}>
            <div className="field" style={{ marginBottom: 8 }}>
              <label htmlFor="ppme">Optional Public PayPal.Me Handle (zero secret, client-side link)</label>
              <input id="ppme" placeholder="e.g. subratsahu3" value={paypalMeHandle} onChange={(e) => setPaypalMeHandle(e.target.value)} />
            </div>
            {paypalMeHref ? (
              <a href={paypalMeHref} target="_blank" rel="noreferrer" className="btn pp-blue" style={{ width: '100%' }}>
                Pay via PayPal.Me/{paypalMeHandle.replace(/^@/, '')} &#8599;
              </a>
            ) : (
              <div style={{ fontSize: '0.73rem', color: 'var(--muted)' }}>
                Enter your public PayPal.Me handle above (or set <code>PAYPAL_ME_HANDLE</code> / <code>PAYPAL_CLIENT_ID</code> in <code>.env</code> locally) to enable live checkout redirect.
              </div>
            )}
          </div>
        </aside>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="card">
            <div className="card-h">&#9670; Orders Lifecycle State Machine</div>
            <div className="tbl-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Order ID</th>
                    <th>SKU</th>
                    <th>Amount</th>
                    <th>Status</th>
                    <th>Lifecycle Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger.orders.map((o) => (
                    <tr key={o.order_id}>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: '0.74rem', color: '#a5f3fc' }}>
                        {o.order_id}
                        <div style={{ fontSize: '0.64rem', color: '#64748b' }}>req: {o.request_id}</div>
                      </td>
                      <td>{o.sku}</td>
                      <td style={{ fontFamily: 'var(--mono)' }}>{formatMoney(o.amount_cents, o.currency)}</td>
                      <td><span className={`status-pill st-${o.status}`}>{o.status}</span></td>
                      <td>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          {o.status === 'CREATED' && (
                            o.approve_url && !o.approve_url.startsWith('#') ? (
                              <a href={o.approve_url} target="_blank" rel="noreferrer" className="btn pp-gold" style={{ padding: '4px 10px', fontSize: '0.7rem' }}>
                                Approve in PayPal &#8599;
                              </a>
                            ) : (
                              <button type="button" className="btn pp-gold" style={{ padding: '4px 10px', fontSize: '0.7rem' }} onClick={() => handleApprove(o.order_id)}>
                                1. Approve (Sim)
                              </button>
                            )
                          )}
                          {o.status !== 'CAPTURED' && (
                            <button type="button" disabled={o.status !== 'APPROVED'} className="btn green" style={{ padding: '4px 10px', fontSize: '0.7rem' }} onClick={() => handleCapture(o.order_id)}>
                              2. Capture Funds
                            </button>
                          )}
                          <button type="button" className="btn" style={{ padding: '4px 10px', fontSize: '0.7rem' }} onClick={() => handleWebhookSim(o.order_id)}>
                            3. Signed Webhook
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <div className="card-h">&#9670; Double-Entry SQLite Accounting Ledger &amp; Webhook Log</div>
            <div className="tbl-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Entry</th>
                    <th>Order ID</th>
                    <th>Type</th>
                    <th>Amount</th>
                    <th>Reference</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger.ledger_entries.slice(0, 12).map((e) => (
                    <tr key={e.entry_id}>
                      <td style={{ fontFamily: 'var(--mono)' }}>#{e.entry_id}</td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: '0.72rem' }}>{e.order_id}</td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: '0.72rem', color: e.amount_cents < 0 ? '#fda4af' : '#6ee7b7' }}>{e.entry_type}</td>
                      <td style={{ fontFamily: 'var(--mono)', fontWeight: 700 }}>{formatMoney(e.amount_cents, e.currency)}</td>
                      <td style={{ fontFamily: 'var(--mono)', fontSize: '0.7rem', color: '#94a3b8' }}>{e.reference}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
