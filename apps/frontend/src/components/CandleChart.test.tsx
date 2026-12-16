import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import CandleChart from "./CandleChart";

const candle = { timestamp: "2026-12-04T03:45:00Z", open: 100, high: 102, low: 99, close: 101 };

describe("CandleChart", () => {
  it("renders valid candles", () => {
    const { container } = render(<CandleChart candles={[candle]} />);
    expect(screen.getByRole("img", { name: "Candlestick chart" })).toBeTruthy();
    expect(container.querySelectorAll(".candle-body")).toHaveLength(1);
  });
  it("rejects invalid prices and timestamps", () => {
    render(<CandleChart candles={[{ ...candle, high: 90 }, { ...candle, close: NaN }, { ...candle, timestamp: "invalid" }]} />);
    expect(screen.getByText("No candles available yet.")).toBeTruthy();
  });
  it("retains valid candles alongside malformed rows", () => {
    const { container } = render(<CandleChart candles={[candle, { ...candle, low: Infinity }]} />);
    expect(container.querySelectorAll(".candle-body")).toHaveLength(1);
    expect(container.querySelector(".candle-column")?.getAttribute("title")).toContain("09:15");
  });
});
