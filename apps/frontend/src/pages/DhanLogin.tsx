import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useUiMode } from "../hooks/useUiMode";

export default function DhanLogin() {
  const [clientId, setClientId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [persist, setPersist] = useState(true);
  const [status, setStatus] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const developerMode = useUiMode() === "developer";

  const statusLabel = (() => {
    if (status?.connected && status?.paper_only) return "Paper mode only";
    if (status?.connected) return "Connected";
    if (status?.error === "missing_client_id") return "Client ID missing";
    if (status?.error === "token_missing") return "Token missing";
    if (status?.error === "token_expired") return "Token expired";
    if (status?.error === "invalid_token") return "Invalid token";
    if (status?.error === "api_timeout") return "API timeout";
    return "Check";
  })();

  const shared = status?.shared_credentials === true;
  const generation = useRef(0);
  const checking = useRef(false);
  const submitting = useRef(false);
  const [statusFailed, setStatusFailed] = useState(false);

  const loadStatus = useCallback(async () => {
    if (checking.current || submitting.current || document.hidden) return;
    checking.current = true;
    const current = generation.current;
    try {
      const data = await api.brokerStatus();
      if (current !== generation.current) return;
      setStatus(data);
      setStatusFailed(false);
    } catch {
      if (current === generation.current) setStatusFailed(true);
    } finally {
      if (current === generation.current) checking.current = false;
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    return () => {
      generation.current++;
      checking.current = false;
    };
  }, [loadStatus]);

  useEffect(() => {
    const refresh = () => void loadStatus();
    if (shared || !status) document.addEventListener("visibilitychange", refresh);
    const timer = shared ? window.setInterval(refresh, 30_000) : undefined;
    return () => {
      document.removeEventListener("visibilitychange", refresh);
      window.clearInterval(timer);
    };
  }, [shared, status === null, loadStatus]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    const current = ++generation.current;
    checking.current = false;
    setLoading(true);
    setError(null);
    try {
      const result = await api.dhanLogin({
        client_id: clientId.trim(),
        access_token: accessToken.trim(),
        persist: shared || persist,
      });
      if (current !== generation.current) return;
      setStatusFailed(false);
      setStatus(result);
      setAccessToken("");
    } catch (err: any) {
      if (current !== generation.current) return;
      setError(err?.response?.data?.detail ?? err?.message ?? "Dhan login failed.");
    } finally {
      if (current === generation.current) {
        submitting.current = false;
        setLoading(false);
      }
    }
  };

  return (
    <section className="dashboard-page">
      <div className="page-heading">
        <h1>Dhan Login</h1>
        <p>Connect Dhan credentials for broker status checks. Execution remains paper-only.</p>
      </div>

      {shared && (
        <p>QuantGrid automatically reads shared Dhan credentials on the server. Masked status refreshes every 30 seconds while this page is visible. An expired token must be replaced manually.</p>
      )}
      {statusFailed && <div role="alert">Unable to refresh broker status. Displayed information may be outdated.</div>}

      <div className="metric-grid">
        <div className="metric-card">
          <span className="metric-label">Provider</span>
          <strong className="metric-value">{status?.provider ?? "dhan"}</strong>
          <span className="metric-helper">{status?.configured ? "Configured" : "Not configured"}</span>
        </div>
        <div className="metric-card">
          <span className="metric-label">Connection</span>
          <strong className="metric-value">{statusLabel}</strong>
          <span className="metric-helper">{status?.client_id ? `Client ${status.client_id}` : "Awaiting login"}</span>
        </div>
        <div className="metric-card">
          <span className="metric-label">Trading Mode</span>
          <strong className="metric-value">Paper</strong>
          <span className="metric-helper">Real-money broker orders disabled</span>
        </div>
      </div>

      <form className="form-panel" onSubmit={submit}>
        <div className="form-panel-header">
          <div>
            <h2>Dhan Credentials</h2>
            <p>{status?.message ?? "Enter your Dhan client ID and access token."}</p>
          </div>
          <span className={`status-pill${status?.connected ? "" : " stale"}`}>
            {statusLabel}
          </span>
        </div>

        <div className="field-grid">
          <label>
            <span>Client ID</span>
            <input
              value={clientId}
              autoComplete="off"
              onChange={(event) => setClientId(event.target.value)}
              placeholder="Dhan client ID"
              required
            />
          </label>
          <label>
            <span>Access Token</span>
            <input
              value={accessToken}
              onChange={(event) => setAccessToken(event.target.value)}
              placeholder="Dhan access token"
              type="password"
              autoComplete="new-password"
              required
            />
          </label>
        </div>

        <label className="toggle-row">
          <input
            type="checkbox"
            checked={shared || persist}
            disabled={shared}
            onChange={(event) => setPersist(event.target.checked)}
          />
          <span>Save to backend .env</span>
        </label>

        <button type="submit" className="primary-action" disabled={loading}>
          {loading ? "Checking..." : "Login to Dhan"}
        </button>

        {error && <div className="alert alert-error">{error}</div>}
        {status?.message && !error && <div className={status?.connected ? "alert alert-success" : "alert alert-warning"}>{status.message}</div>}

        {developerMode && (
          <details className="technical-details" open>
            <summary>Broker Status Payload</summary>
            <pre>{JSON.stringify(status, null, 2)}</pre>
          </details>
        )}
      </form>
    </section>
  );
}
