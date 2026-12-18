import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const status = vi.hoisted(() => ({ operations: null as any, loading: false, error: null, refresh: vi.fn() }));
vi.mock("../roles", () => ({ hasAuthToken: () => true }));
vi.mock("../context/OperationsStatusContext", () => ({ useOperationsStatus: () => status }));
vi.mock("../context/MarketSelectionContext", () => ({ useMarketSelection: () => ({ label: "NIFTY 50" }) }));
vi.mock("../context/SubscriptionContext", () => ({
  useCanAccess: () => true,
  useFeatureLimit: () => 5,
  useSubscription: () => ({ canAccess: () => true, isLoading: false }),
}));
vi.mock("../components/MarketChart", () => ({ default: () => null }));
vi.mock("../components/RecentSignals", () => ({ default: () => null }));

import Dashboard from "./Dashboard";

describe("authenticated dashboard startup", () => {
  beforeEach(() => {
    status.operations = { decision: { trade_recommendation: "Buy CE", confidence: 75 } };
    status.refresh.mockReset();
  });

  it.each([
    { supporting_factors: "unexpected" },
    { warnings: { reason: "unexpected" } },
    { opposing_factors: 123 },
    { factor_snapshot: { final_decision: { block_reasons: "unexpected" } } },
  ])("shows a retryable unavailable state for invalid reason lists (%j)", (invalid) => {
    Object.assign(status.operations.decision, invalid);
    render(<MemoryRouter><Dashboard /></MemoryRouter>);
    expect(screen.getByRole("alert")).toHaveTextContent("Invalid market decision received");
    expect(screen.queryByRole("heading", { name: "BUY" })).not.toBeInTheDocument();
    expect(screen.queryByText("BUY setup")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(status.refresh).toHaveBeenCalledTimes(1);
  });

  it("renders valid and role-filtered reason arrays", () => {
    status.operations.decision.supporting_factors = ["Trend confirmed"];
    const { rerender } = render(<MemoryRouter><Dashboard /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "BUY" })).toBeVisible();
    expect(screen.getByText("Trend confirmed")).toBeVisible();
    delete status.operations.decision.supporting_factors;
    rerender(<MemoryRouter><Dashboard /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "BUY" })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
