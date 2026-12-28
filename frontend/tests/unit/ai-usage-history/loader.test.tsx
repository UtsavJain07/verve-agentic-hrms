import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { HistoryLoader } from "@/components/admin/ai-usage/history-loader";
import { UsageLoader } from "@/components/admin/ai-usage/usage-loader";

/* The lazy parts stand in as markers: what is tested here is where and when they load. */
vi.mock("@/components/admin/ai-usage/history-chart", () => ({ default: () => <section data-testid="history-view" /> }));
vi.mock("@/components/admin/ai-usage/usage-view", () => ({ default: () => <div data-testid="usage-view" /> }));

describe("the history's loader", () => {
  it("shows an outline until its code has arrived after the page, then the history", async () => {
    render(<HistoryLoader />);
    expect(screen.getByRole("status").textContent).toBe("Loading the last 14 days of AI usage");
    expect(await screen.findByTestId("history-view")).toBeTruthy();
    expect(screen.queryByTestId("ai-usage-history-loading")).toBeNull();
  });

  it("sits under today's cards on the AI usage page", async () => {
    render(<UsageLoader />);
    const today = await screen.findByTestId("usage-view");
    const history = await screen.findByTestId("history-view");
    expect(today.compareDocumentPosition(history) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
