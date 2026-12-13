import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ScorecardsPanel } from "@/components/recruiting/scorecards/scorecards-panel";
import type { ScorecardSummary } from "@/lib/api/types";

import { HR_PERMISSIONS, answer, clientWithClock, pageWrapper, problem, scorecardSummarySource, viewerWith } from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

let summary: ScorecardSummary;

beforeEach(() => {
  summary = scorecardSummarySource();
  api.GET.mockImplementation((path: string) => (path === "/recruiting/applications/{application_id}/scorecards" ? answer(summary) : answer(null, 404)));
});

function renderPanel() {
  render(<ScorecardsPanel applicationId="app-devika" />, { wrapper: pageWrapper(clientWithClock(), viewerWith(HR_PERMISSIONS, "Meera Iyer")) });
}

describe("the candidate drawer's scorecards", () => {
  it("shows the panel's ratings and every scorecard with its interview", async () => {
    renderPanel();
    const ratings = await screen.findByRole("region", { name: "The panel's ratings" });
    expect(within(ratings).getByTestId("recommendation-summary").textContent).toBe("1 strong yes and 1 yes");
    const cards = screen.getAllByTestId("scorecard");
    expect(cards).toHaveLength(2);
    expect(cards[0]!.textContent).toContain("Priya Nair");
    expect(cards[0]!.textContent).toContain("Technical interview");
    expect(api.GET).toHaveBeenCalledWith("/recruiting/applications/{application_id}/scorecards", {
      params: { path: { application_id: "app-devika" } },
      signal: expect.any(AbortSignal),
    });
  });

  it("keeps the others hidden while the viewer's own scorecard is still to write", async () => {
    summary = scorecardSummarySource({ scorecards: [], aggregate: null, hidden_until_submitted: true, awaiting: ["Meera Iyer"] });
    renderPanel();
    await screen.findByTestId("scorecards-hidden");
    expect(screen.queryByRole("region", { name: "The panel's ratings" })).toBeNull();
    screen.getByText("Waiting for Meera Iyer.");
  });

  it("shows a failure to load, with a way to try again", async () => {
    api.GET.mockImplementation(() => problem("server-error", 500));
    renderPanel();
    within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" });
  });
});
