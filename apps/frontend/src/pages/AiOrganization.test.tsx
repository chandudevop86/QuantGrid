import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import AiOrganization from "./AiOrganization";

describe("AI Organization command centre", () => {
  it("shows ten roles with accurate implementation states", () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "AI Organization Command Centre" })).toBeInTheDocument();
    expect(screen.getByText("Departments").parentElement).toHaveTextContent("10");
    expect(screen.getByText("Existing agents").parentElement).toHaveTextContent("5");
    expect(screen.getByText("Partial coverage").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Proposed roles").parentElement).toHaveTextContent("4");
    expect(screen.getAllByText("Existing")).toHaveLength(5);
    expect(screen.getAllByText("Partial")).toHaveLength(2);
    expect(screen.getAllByText("Proposed")).toHaveLength(4);
  });

  it("does not present the disconnected ledger as live data", () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    const ledger = screen.getByRole("heading", { name: "Task ledger integration" }).parentElement?.parentElement;
    expect(ledger).toBeTruthy();
    expect(within(ledger as HTMLElement).getByText(/not yet connected to an authenticated backend API/i)).toBeInTheDocument();
    expect(within(ledger as HTMLElement).getAllByText("Not connected").length).toBeGreaterThan(0);
  });

  it("links to the implementation PR and management hub", () => {
    render(<MemoryRouter><AiOrganization /></MemoryRouter>);
    expect(screen.getByRole("link", { name: /Open implementation PR/i })).toHaveAttribute("href", "https://github.com/chandudevop86/QuantGrid/pull/310");
    expect(screen.getByRole("link", { name: /Open Management Hub/i })).toHaveAttribute("href", "/management");
  });
});
