import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  operationsStatus: vi.fn(),
  createSocket: vi.fn(),
  socket: {
    onopen: null as null | (() => void),
    onmessage: null as null | ((event: MessageEvent) => void),
    onerror: null as null | (() => void),
    onclose: null as null | (() => void),
    close: vi.fn(),
  },
}));

vi.mock("../api", () => ({ api: { operationsStatus: mocks.operationsStatus } }));
vi.mock("../roles", () => ({ hasAuthToken: () => true }));
vi.mock("../socket", () => ({ createSocket: mocks.createSocket }));

import { OperationsStatusProvider, useOperationsStatus } from "./OperationsStatusContext";

describe("OperationsStatusProvider", () => {
  beforeEach(() => {
    mocks.operationsStatus.mockReset();
    mocks.socket.close.mockReset();
    mocks.createSocket.mockReset().mockReturnValue(mocks.socket);
    mocks.socket.onopen = null;
    mocks.socket.onmessage = null;
    mocks.socket.onerror = null;
    mocks.socket.onclose = null;
  });

  afterEach(() => vi.useRealTimers());

  it("loads one shared status and accepts WebSocket updates", async () => {
    mocks.operationsStatus.mockResolvedValue({ updated_at: "initial", market_status: { state: "closed" } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <OperationsStatusProvider>{children}</OperationsStatusProvider>
    );
    const { result } = renderHook(() => useOperationsStatus(), { wrapper });

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(mocks.operationsStatus).toHaveBeenCalledTimes(1);
    expect(result.current.operations.updated_at).toBe("initial");

    act(() => mocks.socket.onmessage?.({
      data: JSON.stringify({ type: "dashboard_status", payload: { updated_at: "socket" } }),
    } as MessageEvent));
    expect(result.current.operations.updated_at).toBe("socket");
  });

  it("keeps HTTP polling available when WebSocket construction throws", async () => {
    vi.useFakeTimers();
    mocks.createSocket.mockImplementation(() => { throw new Error("WebSocket unavailable"); });
    mocks.operationsStatus.mockResolvedValue({ updated_at: "initial" });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <OperationsStatusProvider>{children}</OperationsStatusProvider>
    );
    const { result, unmount } = renderHook(() => useOperationsStatus(), { wrapper });
    await act(async () => {});
    expect(result.current.loading).toBe(false);
    expect(result.current.operations.updated_at).toBe("initial");
    expect(result.current.error).toBeNull();
    expect(result.current.socketStatus).toBe("polling");
    expect(mocks.operationsStatus).toHaveBeenCalledTimes(1);

    mocks.operationsStatus.mockResolvedValue({ updated_at: "polled" });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(result.current.operations.updated_at).toBe("polled");
    expect(mocks.operationsStatus).toHaveBeenCalledTimes(2);
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(mocks.operationsStatus).toHaveBeenCalledTimes(2);
  });

  it("falls back if closing an errored socket throws and ignores retired callbacks", async () => {
    mocks.operationsStatus.mockResolvedValue({ updated_at: "initial" });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <OperationsStatusProvider>{children}</OperationsStatusProvider>
    );
    const { result, unmount } = renderHook(() => useOperationsStatus(), { wrapper });
    await waitFor(() => expect(result.current.loading).toBe(false));
    mocks.socket.close.mockImplementation(() => { throw new Error("socket close failed"); });
    const retiredMessage = mocks.socket.onmessage;
    act(() => mocks.socket.onerror?.());
    expect(result.current.socketStatus).toBe("polling");
    expect(result.current.operations.updated_at).toBe("initial");
    unmount();
    expect(mocks.socket.onmessage).toBeNull();
    expect(() => retiredMessage?.({ data: JSON.stringify({ type: "dashboard_status", payload: { updated_at: "retired" } }) } as MessageEvent)).not.toThrow();
  });
});
