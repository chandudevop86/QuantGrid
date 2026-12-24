import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import DhanLogin from "./DhanLogin";

vi.mock("../api", () => ({ api: { brokerStatus: vi.fn(), dhanLogin: vi.fn() } }));
vi.mock("../hooks/useUiMode", () => ({ useUiMode: () => "standard" }));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.resetAllMocks();
});

it("discovers a replacement without populating the form or polling hidden tabs", async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  vi.mocked(api.brokerStatus)
    .mockResolvedValueOnce({ shared_credentials: true, error: "token_expired" })
    .mockResolvedValue({ shared_credentials: true, connected: true, client_id: "123...890" });
  const view = render(<DhanLogin />);
  await act(async () => {});
  expect(screen.getAllByText("Token expired")).toHaveLength(2);
  expect(screen.getByRole("checkbox")).toBeDisabled();
  hidden.mockReturnValue(true);
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(api.brokerStatus).toHaveBeenCalledTimes(1);
  hidden.mockReturnValue(false);
  await act(async () => { fireEvent(document, new Event("visibilitychange")); });
  expect(screen.getByText("Client 123...890")).toBeInTheDocument();
  expect(screen.getByPlaceholderText("Dhan access token")).toHaveValue("");
  expect(screen.getByPlaceholderText("Dhan client ID")).toHaveValue("");
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(api.brokerStatus).toHaveBeenCalledTimes(3);
  view.unmount();
  await act(() => vi.advanceTimersByTimeAsync(30000));
  expect(api.brokerStatus).toHaveBeenCalledTimes(3);
  expect(api.dhanLogin).not.toHaveBeenCalled();
});

it("does not poll when only process credentials are configured", async () => {
  vi.useFakeTimers();
  vi.mocked(api.brokerStatus).mockResolvedValue({ shared_credentials: false });
  render(<DhanLogin />);
  await act(() => vi.advanceTimersByTimeAsync(60000));
  expect(api.brokerStatus).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("checkbox")).toBeEnabled();
});
