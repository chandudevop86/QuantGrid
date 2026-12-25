import { useMemo, useState } from "react";
import { useLiveJobs } from "../hooks/useLiveJobs";
import { api } from "../api";
import { formatLocalDateTime } from "../utils/time";

type JobRecord = {
  job_id?: string;
  id?: string;
  status?: string;
  symbol?: string;
  strategy?: string;
  created_at?: string;
  updated_at?: string;
  result?: unknown;
  error?: string;
};

const strategies = [
  "amd", "breakout", "btst", "cbt", "crt_tbs",
  "mean_reversion", "mtf", "mtfa", "supply_demand",
];

function pretty(value: unknown) {
  return value == null ? "No result published yet." : JSON.stringify(value, null, 2);
}

function statusClass(status?: string) {
  const normalized = String(status ?? "unknown").toLowerCase();
  if (normalized === "completed") return "status-pill";
  if (normalized === "failed" || normalized === "stale") return "status-pill stale";
  return "status-pill";
}

export default function Jobs() {
  const { jobs, error: jobsError, socketConnected } = useLiveJobs();
  const [symbol, setSymbol] = useState("NIFTY");
  const [strategy, setStrategy] = useState("breakout");
  const [interval, setInterval] = useState("1m");
  const [period, setPeriod] = useState("5d");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [recentlySubmitted, setRecentlySubmitted] = useState<JobRecord | null>(null);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);

  const visibleJobs = useMemo(() => {
    if (!recentlySubmitted) return jobs as JobRecord[];
    const id = recentlySubmitted.job_id ?? recentlySubmitted.id;
    return jobs.some((job: JobRecord) => (job.job_id ?? job.id) === id)
      ? jobs as JobRecord[]
      : [recentlySubmitted, ...jobs as JobRecord[]];
  }, [jobs, recentlySubmitted]);

  const selectedJob = visibleJobs.find((job) => (job.job_id ?? job.id) === selectedJobId)
    ?? visibleJobs[0];

  async function submitAnalysis(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const created = await api.runAnalysis({
        symbol,
        strategy,
        interval,
        period,
        capital: 100000,
        risk_pct: 1,
        rr_ratio: 2,
        auto_trade: false,
        execution_mode: "paper",
      });
      setRecentlySubmitted(created);
      setSelectedJobId(created.job_id ?? created.id ?? null);
    } catch (error: any) {
      setSubmitError(error?.response?.data?.detail ?? error?.message ?? "Could not queue analysis.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="dashboard-page">
      <div className="page-heading dashboard-heading">
        <div>
          <h1>Live Analysis Jobs</h1>
          <p>Queue strategy analysis, follow worker progress, and inspect completed results.</p>
        </div>
        <span className={statusClass(socketConnected ? "connected" : "polling")}>
          {socketConnected ? "LIVE UPDATES" : "POLLING FALLBACK"}
        </span>
      </div>

      <form className="form-panel" onSubmit={submitAnalysis}>
        <div className="form-panel-header">
          <div>
            <h2>New paper analysis</h2>
            <p>Jobs run in the worker. This form cannot enable live trading or place broker orders.</p>
          </div>
        </div>
        <div className="field-grid">
          <label>
            <span>Market</span>
            <select value={symbol} onChange={(event) => setSymbol(event.target.value)}>
              <option value="NIFTY">NIFTY</option>
              <option value="BANKNIFTY">BANKNIFTY</option>
              <option value="FINNIFTY">FINNIFTY</option>
            </select>
          </label>
          <label>
            <span>Strategy</span>
            <select value={strategy} onChange={(event) => setStrategy(event.target.value)}>
              {strategies.map((item) => <option key={item} value={item}>{item.replace(/_/g, " ")}</option>)}
            </select>
          </label>
          <label>
            <span>Interval</span>
            <select value={interval} onChange={(event) => setInterval(event.target.value)}>
              <option value="1m">1 minute</option>
              <option value="5m">5 minutes</option>
              <option value="15m">15 minutes</option>
            </select>
          </label>
          <label>
            <span>History window</span>
            <select value={period} onChange={(event) => setPeriod(event.target.value)}>
              <option value="1d">1 day</option>
              <option value="5d">5 days</option>
            </select>
          </label>
        </div>
        <div className="dashboard-actions">
          <span className="metric-helper">Execution mode: PAPER · Auto-trade: OFF</span>
          <button className="primary-action" type="submit" disabled={submitting}>
            {submitting ? "Queueing…" : "Queue analysis"}
          </button>
        </div>
        {submitError && <div className="alert alert-error" role="alert">{submitError}</div>}
      </form>

      {jobsError && <p className="error-text" role="alert">{jobsError}</p>}
      {!socketConnected && !jobsError && (
        <p className="warning-text" role="status">WebSocket is offline. Job status refreshes by polling every 3 seconds.</p>
      )}

      <section className="dashboard-section">
        <div className="section-header">
          <div>
            <h2>Recent jobs</h2>
            <span>{visibleJobs.length} recorded jobs</span>
          </div>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Job</th><th>Market</th><th>Strategy</th><th>Status</th><th>Updated</th><th>Result</th></tr>
            </thead>
            <tbody>
              {visibleJobs.map((job) => {
                const id = job.job_id ?? job.id ?? "";
                return (
                  <tr key={id}>
                    <td><button type="button" className="text-button" onClick={() => setSelectedJobId(id)}>{id.slice(0, 8) || "—"}</button></td>
                    <td>{job.symbol ?? "—"}</td>
                    <td>{job.strategy ?? "—"}</td>
                    <td><span className={statusClass(job.status)}>{job.status ?? "unknown"}</span></td>
                    <td>{formatLocalDateTime(job.updated_at ?? job.created_at)}</td>
                    <td>{job.error ? "Error" : job.result ? "Available" : "Pending"}</td>
                  </tr>
                );
              })}
              {visibleJobs.length === 0 && <tr><td colSpan={6}>No analysis jobs have been queued yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      {selectedJob && (
        <section className="form-panel">
          <div className="form-panel-header">
            <div>
              <h2>Selected job result</h2>
              <p>{selectedJob.job_id ?? selectedJob.id} · {selectedJob.symbol ?? "—"} · {selectedJob.strategy ?? "—"}</p>
            </div>
            <span className={statusClass(selectedJob.status)}>{selectedJob.status ?? "unknown"}</span>
          </div>
          {selectedJob.error && <div className="alert alert-error" role="alert">{selectedJob.error}</div>}
          <details className="technical-details" open={selectedJob.status === "completed" || Boolean(selectedJob.error)}>
            <summary>{selectedJob.status === "completed" ? "Analysis output" : "Job details"}</summary>
            <pre>{pretty(selectedJob.result ?? selectedJob)}</pre>
          </details>
        </section>
      )}
    </section>
  );
}
