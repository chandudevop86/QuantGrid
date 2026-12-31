import { Link } from "react-router-dom";

type AgentStatus = "Existing" | "Partial" | "Proposed";
type Agent = {
  id: string;
  title: string;
  department: string;
  status: AgentStatus;
  responsibility: string;
  boundary: string;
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

function Status({ status }: { status: AgentStatus }) {
  return <span className={`qg-org-status qg-org-status-${status.toLowerCase()}`}>{status}</span>;
}

export default function AiOrganization() {
  const established = agents.filter((agent) => agent.status === "Existing").length;
  const partial = agents.filter((agent) => agent.status === "Partial").length;
  const proposed = agents.filter((agent) => agent.status === "Proposed").length;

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
              <h3>{agent.title}</h3>
              <p>{agent.responsibility}</p>
              <div className="qg-org-boundary"><strong>Authority boundary</strong><span>{agent.boundary}</span></div>
            </article>
          ))}
        </div>
      </section>

      <section className="qg-org-section qg-org-ledger">
        <div className="qg-org-section-heading"><div><span className="page-eyebrow">Delivery control</span><h2>Task ledger integration</h2></div><Status status="Partial" /></div>
        <p>The local SQLite ledger primitive is present on the feature branch. It is not yet connected to an authenticated backend API or this dashboard, so task counts, agent activity, PR checks and approval requests are intentionally shown as unavailable rather than simulated.</p>
        <div className="qg-org-ledger-grid">
          <div><span>Live task counts</span><strong>Not connected</strong></div>
          <div><span>Agent run history</span><strong>Not connected</strong></div>
          <div><span>CI / review evidence</span><strong>Check GitHub PR</strong></div>
          <div><span>Owner approval queue</span><strong>Not connected</strong></div>
        </div>
        <Link to="/management">Open Management Hub ↗</Link>
      </section>

      <footer className="qg-org-footer">
        <strong>Governance note</strong>
        <span>This page is an implementation inventory, not proof that all agents are running. It does not trigger tasks, trades, credential changes, external messages, merges or deployments.</span>
      </footer>
    </section>
  );
}
