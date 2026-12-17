import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { expect, it, vi } from "vitest";
import WorkspaceCommandPalette from "./WorkspaceCommandPalette";

vi.mock("../roles", () => ({
  hasAuthToken: () => true,
  getCurrentRole: () => "viewer",
  canAccessRoute: (_role: string, path: string) => path !== "/operations",
}));
vi.mock("../context/SubscriptionContext", () => ({
  useSubscription: () => ({ canAccess: (key: string) => key !== "risk.advanced" }),
}));

function Location() {
  return <output>{useLocation().pathname}</output>;
}

function openPalette() {
  render(<MemoryRouter><WorkspaceCommandPalette onClose={vi.fn()} /><Location /></MemoryRouter>);
  return screen.getByRole("searchbox");
}

it("scrolls the highlighted result into view and opens it", () => {
  const input = openPalette();
  const last = screen.getByRole("button", { name: /Security/ });
  last.scrollIntoView = vi.fn();
  for (let i = 0; i < 15; i++) fireEvent.keyDown(input, { key: "ArrowDown" });
  expect(last.scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByText("/security")).toBeInTheDocument();
});

it("jumps between allowed endpoints and respects both access filters", () => {
  const input = openPalette();
  expect(screen.queryByText("Operations")).toBeNull();
  expect(screen.queryByText("Risk dashboard")).toBeNull();
  fireEvent.keyDown(input, { key: "End", ctrlKey: true });
  expect(screen.getByRole("button", { name: /Security/ })).toHaveClass("is-selected");
  fireEvent.keyDown(input, { key: "Home", ctrlKey: true });
  expect(screen.getByRole("button", { name: /Dashboard/ })).toHaveClass("is-selected");
});

it("recovers from no matches and searches group, label and path in any order", () => {
  const input = openPalette();
  fireEvent.change(input, { target: { value: "xyz" } });
  fireEvent.keyDown(input, { key: "ArrowDown" });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByText("/")).toBeInTheDocument();
  fireEvent.change(input, { target: { value: " HISTORY   tools backtesting " } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(screen.getByText("/history")).toBeInTheDocument();
});
