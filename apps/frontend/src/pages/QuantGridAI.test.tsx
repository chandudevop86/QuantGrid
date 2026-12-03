// @vitest-environment jsdom
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import QuantGridAI from "./QuantGridAI";
import API from "../api/client";
vi.mock("../api/client", () => ({default:{post:vi.fn(),get:vi.fn()}}));
afterEach(() => {cleanup();vi.resetAllMocks();});
test("submits research and renders evidence as text", async () => {
  vi.mocked(API.post).mockResolvedValue({data:{answer:"Research result",limitations:[],sources:[{source:"docs/architecture.md",start_line:1,end_line:2}],market:null,order_authorized:false}});
  render(<QuantGridAI/>);
  const button = screen.getByRole("button",{name:"Ask AI"}) as HTMLButtonElement;
  expect(button.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Your question"),{target:{value:"NIFTY"}});
  fireEvent.click(button);
  expect(await screen.findByText("Research result")).toBeTruthy();
  expect(screen.getByText("docs/architecture.md:1–2")).toBeTruthy();
  expect(API.post).toHaveBeenCalledWith("/ai/research/chat",{question:"NIFTY",language:"en"},{timeout:70000});
});
test("denied research does not show a fabricated answer", async () => {
  vi.mocked(API.post).mockRejectedValue(new Error("denied"));
  render(<QuantGridAI/>);
  fireEvent.change(screen.getByLabelText("Your question"),{target:{value:"NIFTY"}});
  fireEvent.click(screen.getByRole("button",{name:"Ask AI"}));
  expect(await screen.findByText("Research unavailable or access denied.")).toBeTruthy();
});
