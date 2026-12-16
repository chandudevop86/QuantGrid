import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, cleanup, act } from "@testing-library/react";
import TradingSafetyPanel, { evidenceLabel, premiumLabel } from "./TradingSafetyPanel";
import { api } from "../api";
import { getCurrentRole } from "../roles";

vi.mock("../roles", () => ({ getCurrentRole: vi.fn(() => "admin") }));
vi.mock("../api", () => ({ api: {
  brokerStatus: vi.fn(), tradingSafetyReadiness: vi.fn(), optionSafetyReadiness: vi.fn(),
} }));

describe("trading safety", () => {
  it("does not coerce missing or malformed evidence", () => {
    expect(evidenceLabel(undefined)).toBe("Unavailable");
    expect(evidenceLabel("true")).toBe("Unavailable");
    expect(evidenceLabel(false)).toBe("Blocked");
    expect(premiumLabel(null)).toBe("Unavailable");
    expect(premiumLabel(-1)).toBe("Unavailable");
    expect(premiumLabel(0)).not.toBe("Unavailable");
  });

  it("shows broker expiry and never enables live controls", async () => {
    vi.mocked(api.brokerStatus).mockResolvedValue({ connected: false, error: "token_expired" });
    vi.mocked(api.tradingSafetyReadiness).mockResolvedValue({ live: { real_money_enabled: true } });
    vi.mocked(api.optionSafetyReadiness).mockResolvedValue({ cap: 5000, remaining: null });
    try {
      render(<TradingSafetyPanel />);
      await waitFor(() => expect(screen.getByText("token_expired")).toBeTruthy());
      expect((screen.getByRole("button", { name: "Live trading unavailable" }) as HTMLButtonElement).disabled).toBe(true);
    } finally { cleanup(); }
  });

  it("fails closed on endpoint outages", async () => {
    vi.mocked(api.brokerStatus).mockRejectedValue(new Error("offline"));
    vi.mocked(api.tradingSafetyReadiness).mockRejectedValue(new Error("offline"));
    vi.mocked(api.optionSafetyReadiness).mockRejectedValue(new Error("offline"));
    try {
      render(<TradingSafetyPanel />);
      await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("unavailable"));
      expect((screen.getByRole("button", { name: "Live trading unavailable" }) as HTMLButtonElement).disabled).toBe(true);
    } finally { cleanup(); }
  });
});


it("removes privileged evidence after role downgrade", async () => {
  vi.mocked(getCurrentRole).mockReturnValue("admin");
  vi.mocked(api.brokerStatus).mockResolvedValue({ connected: true });
  vi.mocked(api.tradingSafetyReadiness).mockResolvedValue({});
  vi.mocked(api.optionSafetyReadiness).mockResolvedValue({ cap: 5000, master: { reason: "private-evidence" } });
  try {
    render(<TradingSafetyPanel />);
    await waitFor(() => expect(screen.getByText("private-evidence")).toBeTruthy());
    vi.mocked(api.optionSafetyReadiness).mockClear();
    act(() => {
      vi.mocked(getCurrentRole).mockReturnValue("viewer");
      window.dispatchEvent(new CustomEvent("quantgrid-role-change"));
    });
    await waitFor(() => expect(screen.queryByText("private-evidence")).toBeNull());
    expect(api.optionSafetyReadiness).not.toHaveBeenCalled();
  } finally {
    cleanup();
    vi.mocked(getCurrentRole).mockReturnValue("admin");
  }
});
