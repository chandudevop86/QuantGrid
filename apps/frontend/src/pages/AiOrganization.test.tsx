import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AiOrganization from "./AiOrganization";
import { api } from "../api";

vi.mock("../api", () => ({
  api: {
    aiOrganizationStatus: vi.fn(),
    aiOrganizationTasks: vi.fn(),
    aiOrganizationTaskEvents: vi.fn(),
  },
}));

const mockedApi = vi.mocked(api);

describe("AI Organization command centre", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.aiOrganizationStatus.mockResolvedValue({
      status: "available",
      source: "local_sqlite_agent_ledger",
      task_counts: { planned: 1, running: 0, blocked: 0, passed: 2, failed: 0, needs_owner_approval: 1 },
      returned_tasks: 4,
      note: "Agent execution health is not inferred from task records.",
    });
    mockedApi.aiOrganizationTasks.mockResolvedValue({
      items: [{ task_id: "TASK-1", title: "API integration", owner: "developer", status: "planned", updated_at: "2026-12-31T10:00:00Z" }],
      limit: 50,
      offset: 0,
    });
    mockedApi.aiOrganizationTaskEvents.mockResolvedValue({
      task_id: "TASK-1",
      events: [{
        event_id: 1, actor: "developer", event_type: "task_created",
        from_status: null, to_status: "planned", summary: "Task created",
        evidence: ["PR #310"], created_at: "2026-12-31T10:00:00Z",
      }],
    });
  });

  it("shows ten roles with accurate implementation states", async () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "AI Organization Command Centre" })).toBeInTheDocument();
    expect(screen.getByText("Departments").parentElement).toHaveTextContent("10");
    expect(screen.getByText("Existing agents").parentElement).toHaveTextContent("5");
    expect(screen.getByText("Partial coverage").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Proposed roles").parentElement).toHaveTextContent("4");
    expect(screen.getAllByText("Existing")).toHaveLength(5);
    expect(screen.getAllByText("Partial")).toHaveLength(1);
    expect(screen.getAllByText("Proposed")).toHaveLength(4);
    await screen.findByText("API integration");
  });

  it("renders real ledger counts and task rows from the API", async () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    await screen.findByText("API integration");
    const ledger = screen.getByRole("heading", { name: "Task ledger" }).closest(".qg-org-ledger");
    expect(ledger).toBeTruthy();
    // "planned" appears once in the count summary and once in the task row.
    expect(within(ledger as HTMLElement).getAllByText("planned")).toHaveLength(2);
    expect(within(ledger as HTMLElement).getByText("2")).toBeInTheDocument();
    expect(mockedApi.aiOrganizationStatus).toHaveBeenCalledOnce();
    expect(mockedApi.aiOrganizationTasks).toHaveBeenCalledWith(50, 0);
  });

  it("loads read-only event history for a selected task", async () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    await screen.findByText("API integration");
    fireEvent.click(screen.getByRole("button", { name: "View history" }));
    expect(await screen.findByText("Task history · TASK-1")).toBeInTheDocument();
    expect(await screen.findByText("Task created")).toBeInTheDocument();
    expect(screen.getByText("PR #310")).toBeInTheDocument();
    expect(mockedApi.aiOrganizationTaskEvents).toHaveBeenCalledWith("TASK-1");
    fireEvent.click(screen.getByRole("button", { name: "Hide history" }));
    expect(screen.queryByText("Task history · TASK-1")).not.toBeInTheDocument();
  });

  it("shows an authorization error rather than fabricated ledger data", async () => {
    mockedApi.aiOrganizationStatus.mockRejectedValue({ response: { status: 403 } });
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    expect(await screen.findByRole("alert")).toHaveTextContent(/does not have permission/i);
    expect(screen.queryByText("API integration")).not.toBeInTheDocument();
  });

  it("links to the implementation PR and management hub", () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    expect(screen.getByRole("link", { name: /Open implementation PR/i })).toHaveAttribute("href", "https://github.com/chandudevop86/QuantGrid/pull/310");
    expect(screen.getByRole("link", { name: /Open Management Hub/i })).toHaveAttribute("href", "/management");
  });
});
