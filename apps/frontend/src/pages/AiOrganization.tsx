import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";

type AgentStatus = "Existing" | "Partial" | "Proposed";
type Agent = {
  id: string;
  title: string;
  department: string;
  status: AgentStatus;
  responsibility: string;
  boundary: string;
};
type Task = {
  task_id: string;
  title: string;
  status: string;
  owner?: string;
  agent_id?: string | null;
  updated_at?: string;
};
type TaskEvent = {
  event_id: number;
  actor: string;
  event_type: string;
  from_status?: string | null;
  to_status?: string | null;
  summary: string;
  evidence: string[];
  created_at: string;
};

const agents: Agent[] = [
  { id: "executive", title: "AI CEO", department: "Executive coordination", status: "Existing", responsibility: "Prioritise work, coordinate specialists and consolidate evidence.", boundary: "Cannot approve its own work, merge code or deploy." },
  { id: "engineering", title: "AI CTO", department: "Engineering", status: "Existing", responsibility: "Architecture, backend, frontend, infrastructure and performance analysis.", boundary: "Proposes changes; production writes require owner approval." },
  { id: "finance", title: "AI CFO", department: "Finance", status: "Partial", responsibility: "Paper exposure and financial-risk review; future cost analysis.", boundary: "No payments, transfers or unsupported accounting claims." },
  { id: "legal_compliance", title: "AI Legal & Compliance", department: "Compliance research", status: "Proposed", responsibility: "Source-cited regulatory research checklists and issue escalation.", boundary: "Cannot provide legal sign-off or claim regulatory approval." },
  { id: "quant", title: "AI Quant Director", department: "Market research", status: "Existing", responsibility: "Market research, paper replay analysis and risk preflight.", boundary: "No live orders or live-trading activation." },
  { id: "security", title: "AI CISO", department: "Security", status: "Existing", responsibility: "Security scans, dependency checks and vulnerability findings.", boundary: "Cannot disclose secrets or bypass security gates." },
  { id: "assurance", title: "AI QA Director", department: "Independent assurance", status: "Existing", responsibility: "Test execution, evidence validation and independent-review reporting.", boundary: "Cannot approve its own changes or fabricate CI evidence." },
  { id: "growth", title: "AI CMO", department: "Marketing & growth", status: "Proposed", responsibility: "Draft product positioning and internal growth analysis.", boundary: "No external campaigns or spending without approval." },
  { id: "people", title: "AI HR Director", department: "People operations", status: "Proposed", responsibility: "Process documentation and workflow design.", boundary: "No personnel decisions or sensitive employee-data processing." },
  { id: "procurement", title: "AI Procurement", department: "Suppliers", status: "Proposed", responsibility: "Supplier comparison research and sourcing options.", boundary: "No purchase orders, payments or binding commitments." },
];

function Status({ status }: { status: string }) {
  const safeStatus = status.toLowerCase().replace(/[^a-z_]/g, "");
  return <span className={`qg-org-status qg-org-status-${safeStatus}`}>{status.replace(/_/g, " ")}</span>;
}

function formatDate(value?: string) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function AiOrganization() {
  const established = agents.filter((agent) => agent.status === "Existing").length;
  const partial = agents.filter((agent) => agent.status === "Partial").length;
  const proposed = agents.filter((agent) => agent.status === "Proposed").length;
  const [summary, setSummary] = useState<any>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [selectedTask, setSelectedTask] = useState<string | null>(null);
  const [taskEvents, setTaskEvents] = useState<TaskEvent[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [eventsError, setEventsError] = useState<string | null>(null);

  const loadLedger = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true);
    else setLoading(true);
    try {
      const [statusData, taskData] = await Promise.all([
        api.aiOrganizationStatus(),
        api.aiOrganizationTasks(50, 0),
      ]);
      setSummary(statusData);
      setTasks(Array.isArray(taskData?.items) ? taskData.items : []);
      setError(null);
    } catch (err: any) {
      const code = err?.response?.status;
      setError(code === 401 ? "Session expired. Sign in again."
        : code === 403 ? "Your account does not have permission to view the AI Organization ledger."
        : code === 503 ? "The AI Organization ledger is temporarily unavailable."
        : "Could not load the AI Organization ledger. Check the API connection and try again.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { void loadLedger(); }, [loadLedger]);

  const toggleTaskEvents = async (taskId: string) => {
    if (selectedTask === taskId) {
      setSelectedTask(null);
      setTaskEvents([]);
      setEventsError(null);
      return;
    }
    setSelectedTask(taskId);
    setTaskEvents([]);
    setEventsError(null);
    setEventsLoading(true);
    try {
      const data = await api.aiOrganizationTaskEvents(taskId);
      setTaskEvents(Array.isArray(data?.events) ? data.events : []);
    } catch (err: any) {
      const code = err?.response?.status;
      setEventsError(code === 404 ? "Task record was not found." : code === 403 ? "You do not have permission to view task history." : "Could not load task history. Try again.");
    } finally {
      setEventsLoading(false);
    }
  };

  return (
    <section className="dashboard-page qg-org-page">
      <header className="page-heading dashboard-heading">
        <div>
          <span className="page-eyebrow">Executive workspace · V1</span>
          <h1>AI Organization Command Centre</h1>
          <p>One governed view of QuantGrid specialist roles, responsibilities and delivery boundaries.</p>
        </div>
        <a className="qg-org-pr-link" href="https://github.com/chandudevop86/QuantGrid/pull/310" target="_blank" rel="noreferrer">Open implementation PR ↗</a>
      </header>

      <section className="qg-org-safety" aria-label="Organization safety status">
        <div><strong>Paper-only research</strong><span>Live broker orders are prohibited.</span></div>
        <div><strong>Owner-controlled releases</strong><span>No agent can merge or deploy.</span></div>
        <div><strong>Evidence before pass</strong><span>Unknown or missing evidence is not a pass.</span></div>
      </section>

      <section className="qg-org-metrics" aria-label="Agent implementation summary">
        <article><span>Departments</span><strong>{agents.length}</strong><small>Defined roles</small></article>
        <article><span>Existing agents</span><strong>{established}</strong><small>Repository capabilities mapped</small></article>
        <article><span>Partial coverage</span><strong>{partial}</strong><small>Limited capability only</small></article>
        <article><span>Proposed roles</span><strong>{proposed}</strong><small>Not yet implemented</small></article>
      </section>

      <section className="qg-org-section">
        <div className="qg-org-section-heading">
          <div><span className="page-eyebrow">Organization chart</span><h2>Executive departments</h2></div>
          <span>Read-only · implementation inventory</span>
        </div>
        <div className="qg-org-grid">
          {agents.map((agent) => (
            <article className="qg-org-card" key={agent.id} data-agent-id={agent.id}>
              <div className="qg-org-card-top"><span className="qg-org-department">{agent.department}</span><Status status={agent.status} /></div>
              <h3>{agent.title}</h3><p>{agent.responsibility}</p>
              <div className="qg-org-boundary"><strong>Authority boundary</strong><span>{agent.boundary}</span></div>
            </article>
          ))}
        </div>
      </section>

      <section className="qg-org-section qg-org-ledger">
        <div className="qg-org-section-heading">
          <div><span className="page-eyebrow">Delivery control</span><h2>Task ledger</h2></div>
          <Status status={summary?.status === "available" ? "Connected" : loading ? "Loading" : "Unavailable"} />
        </div>
        <div className="qg-org-actions">
          <p>Read-only data from the authenticated local SQLite ledger. This reports recorded tasks, not whether agents are currently running.</p>
          <button type="button" className="qg-org-pr-link" onClick={() => void loadLedger(true)} disabled={loading || refreshing}>{refreshing ? "Refreshing…" : "Refresh data"}</button>
        </div>
        {loading && <p role="status">Loading task ledger…</p>}
        {error && <p className="error-text" role="alert">{error}</p>}
        {!loading && !error && summary && (
          <>
            <div className="qg-org-ledger-grid">
              {Object.entries(summary.task_counts ?? {}).map(([name, count]) => (
                <div key={name}><span>{name.replace(/_/g, " ")}</span><strong>{String(count)}</strong></div>
              ))}
              <div><span>Tasks returned</span><strong>{summary.returned_tasks ?? tasks.length}</strong></div>
            </div>
            <p>{summary.note ?? "Task records do not establish agent execution health."}</p>
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Task</th><th>Status</th><th>Owner</th><th>Updated</th><th>History</th></tr></thead>
                <tbody>
                  {tasks.map((task) => <tr key={task.task_id}>
                    <td>{task.title || task.task_id}</td><td><Status status={task.status} /></td>
                    <td>{task.owner || task.agent_id || "—"}</td><td>{formatDate(task.updated_at)}</td>
                    <td><button type="button" className="qg-org-pr-link" aria-expanded={selectedTask === task.task_id} onClick={() => void toggleTaskEvents(task.task_id)}>{selectedTask === task.task_id ? "Hide history" : "View history"}</button></td>
                  </tr>)}
                  {tasks.length === 0 && <tr><td colSpan={5}>No tasks recorded in the ledger yet.</td></tr>}
                </tbody>
              </table>
            </div>
            {selectedTask && <section className="qg-org-task-history" aria-label={`Task history for ${selectedTask}`}>
              <h3>Task history · {selectedTask}</h3>
              {eventsLoading && <p role="status">Loading task history…</p>}
              {eventsError && <p role="alert" className="error-text">{eventsError}</p>}
              {!eventsLoading && !eventsError && taskEvents.length === 0 && <p>No events recorded for this task.</p>}
              {!eventsLoading && !eventsError && taskEvents.map((event) => <article key={event.event_id}>
                <div><strong>{event.event_type.replace(/_/g, " ")}</strong><span>{formatDate(event.created_at)}</span></div>
                <p>{event.summary}</p>
                <small>Actor: {event.actor}{event.from_status || event.to_status ? ` · ${event.from_status || "—"} → ${event.to_status || "—"}` : ""}</small>
                {event.evidence?.length > 0 && <ul>{event.evidence.map((item, index) => <li key={index}>{item}</li>)}</ul>}
              </article>)}
            </section>}
          </>
        )}
        {!loading && !error && !summary && <p>Ledger status has not been returned.</p>}
        <Link to="/management">Open Management Hub ↗</Link>
      </section>

      <footer className="qg-org-footer">
        <strong>Governance note</strong>
        <span>This page is an implementation inventory and read-only task view. It does not trigger tasks, trades, credential changes, external messages, merges or deployments.</span>
      </footer>
    </section>
  );
}
