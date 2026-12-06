import { useEffect, useState } from "react";
import { api } from "../api";
import { getCurrentRole } from "../roles";

type Evidence = {
  broker?: { connected?: boolean; error?: string; last_checked?: string; real_money_orders_enabled?: boolean };
  trading?: { live?: { technical_checks?: Record<string, boolean>; authorization_checks?: Record<string, boolean>; real_money_enabled?: boolean } };
  options?: { cap?: number; reserved?: number | null; remaining?: number | null; states?: Record<string, number> | null; master?: { ok?: boolean; reason?: string } };
};

export function evidenceLabel(value: unknown) {
  return value === true ? "Verified" : value === false ? "Blocked" : "Unavailable";
}

export function premiumLabel(value: unknown) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value.toLocaleString("en-IN", { style: "currency", currency: "INR" })
    : "Unavailable";
}

export default function TradingSafetyPanel() {
  const [data, setData] = useState<Evidence>({});
  const [loading, setLoading] = useState(true);
  const [role, setRole] = useState(getCurrentRole);
  const privileged = ["admin", "ops"].includes(role);
  useEffect(() => {
    const refresh = () => {
      setData({});
      setRole(getCurrentRole());
    };
    window.addEventListener("quantgrid-role-change", refresh);
    window.addEventListener("storage", refresh);
    return () => {
      window.removeEventListener("quantgrid-role-change", refresh);
      window.removeEventListener("storage", refresh);
    };
  }, []);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      setLoading(true);
      setData({});
      const [broker, trading, options] = await Promise.allSettled([
        api.brokerStatus(), api.tradingSafetyReadiness(),
        privileged ? api.optionSafetyReadiness() : Promise.resolve(undefined),
      ]);
      if (!active) return;
      setData({
        broker: broker.status === "fulfilled" ? broker.value : undefined,
        trading: trading.status === "fulfilled" ? trading.value : undefined,
        options: options.status === "fulfilled" ? options.value : undefined,
      });
      setLoading(false);
      timer = setTimeout(load, 30000);
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  }, [role, privileged]);
  const checks = data.trading?.live?.technical_checks;
  const auth = data.trading?.live?.authorization_checks;
  const options = privileged ? data.options : undefined;
  const states = options?.states;
  return <section className="dashboard-section qg-safety-panel" aria-label="Trading safety readiness">
    <div className="section-header"><div><h2>Trading safety</h2><p>Read-only evidence · live trading unavailable from this panel</p></div></div>
    {loading && <p role="status">Checking server readiness…</p>}
    {!loading && (!data.broker || !data.trading || (privileged && !data.options)) && <p role="alert">Some readiness evidence is unavailable.</p>}
    <div className="metric-grid">
      <div className="metric-card"><span>Broker connection</span><strong>{evidenceLabel(data.broker?.connected)}</strong><small>{data.broker?.error ?? data.broker?.last_checked ?? "Not reported"}</small></div>
      <div className="metric-card"><span>Kill switch clear</span><strong>{evidenceLabel(checks?.kill_switch_clear)}</strong></div>
      <div className="metric-card"><span>Trusted instrument master</span><strong>{evidenceLabel(options?.master?.ok)}</strong><small>{options?.master?.reason ?? "Not reported"}</small></div>
      <div className="metric-card"><span>Reconciliation</span><strong>{evidenceLabel(checks?.reconciliation_clean)}</strong></div>
      <div className="metric-card"><span>Live reservation cap</span><strong>{premiumLabel(options?.cap)}</strong></div>
      <div className="metric-card"><span>Reserved premium</span><strong>{premiumLabel(options?.reserved)}</strong></div>
      <div className="metric-card"><span>Remaining reservation capacity</span><strong>{premiumLabel(options?.remaining)}</strong></div>
    </div>
    {!privileged && <p>Account-wide reservation evidence is restricted to administrators and operations.</p>}
    <p>Reservation capacity is not broker cash or authorization to trade.</p>
    <details><summary>Reservation states (not broker order status)</summary>
    {states ? <ul>{Object.entries(states).map(([state, count]) => <li key={state}>{state}: {count}</li>)}</ul> : <p>Unavailable</p>}
    </details><details><summary>Server readiness checks</summary>
    <ul>{Object.entries({...checks, ...auth}).map(([key, value]) => <li key={key}>{key.replaceAll("_", " ")}: {evidenceLabel(value)}</li>)}</ul>
    </details><button type="button" disabled>Live trading unavailable</button>
  </section>;
}
