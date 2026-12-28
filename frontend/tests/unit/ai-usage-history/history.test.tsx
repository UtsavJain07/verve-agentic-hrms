import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import HistoryView from "@/components/admin/ai-usage/history-chart";
import {
  dayTitle,
  emptyPoint,
  historyDays,
  historySummary,
  limitInView,
  limitNote,
  orderModels,
  pointsOn,
  type AiUsageHistory,
  type ModelHistory,
  type UsagePoint,
} from "@/lib/ai/usage";
import { getQueryClient } from "@/lib/query-client";
import type { Viewer } from "@/lib/session/viewer";

import { knowledgeViewer } from "../../support/ask";
import { fakeApi, pageWrapper, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

/*
 * The AI usage page's last 14 days: model ids are made up, numbers are
 * small, and the days end on 26 Oct 2026.
 */

const CHAT = "chat-model-a";
const SMALL = "chat-model-b";
const EMBED = "embed-model-a";

function point(day: string, overrides: Partial<UsagePoint> = {}): UsagePoint {
  return { ...emptyPoint(day), ...overrides };
}

function model(name: string, points: UsagePoint[], overrides: Partial<ModelHistory> = {}): ModelHistory {
  return { model: name, provider: "provider-a", rpd: null, tpd: null, points, ...overrides };
}

function history(models: ModelHistory[], days = 14): AiUsageHistory {
  return { days, models };
}

const BUSY = model(
  CHAT,
  [
    point("2026-10-20", { requests: 300, input_tokens: 90_000, output_tokens: 12_000, rate_limited: 2, failovers: 1 }),
    point("2026-10-24", { requests: 120, replayed: 30, input_tokens: 40_000, output_tokens: 5_000 }),
    point("2026-10-26", { requests: 80, input_tokens: 25_000, output_tokens: 3_000, errors: 1 }),
  ],
  { rpd: 1000, tpd: 200_000 },
);
const FAR_BELOW = model(SMALL, [point("2026-10-25", { requests: 12, input_tokens: 3_000, output_tokens: 400 })], { rpd: 14_400 });
const QUIET = model(EMBED, []);

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  getQueryClient().clear();
});

const WATCHER = knowledgeViewer("admin", ["directory.read", "ai.quality.read"]);

async function renderHistory(answer: AiUsageHistory | Response, viewer: Viewer = WATCHER) {
  api.on("GET", /^\/admin\/ai-usage\/history\?days=14$/, () => (answer instanceof Response ? answer : Response.json(answer)));
  await act(async () => {
    render(<HistoryView />, { wrapper: pageWrapper(testQueryClient(), viewer) });
  });
}

describe("the history's days", () => {
  it("covers the days shown, ending on the latest day with calls, quiet days as zeros", () => {
    const days = historyDays([BUSY, FAR_BELOW], 14);
    expect(days).toHaveLength(14);
    expect(days[0]).toBe("2026-10-13");
    expect(days.at(-1)).toBe("2026-10-26");
    const points = pointsOn(BUSY, days);
    expect(points.find((entry) => entry.day === "2026-10-21")).toEqual(emptyPoint("2026-10-21"));
    expect(points.find((entry) => entry.day === "2026-10-24")?.replayed).toBe(30);
    expect(historyDays([QUIET])).toEqual([]);
  });

  it("puts the models with a daily limit first", () => {
    expect(orderModels([QUIET, FAR_BELOW, BUSY]).map((entry) => entry.model)).toEqual([CHAT, SMALL, EMBED]);
  });

  it("draws the daily limit only while the busiest day reaches a quarter of it, and always says it in words", () => {
    expect(limitInView(1000, 300)).toBe(true);
    expect(limitInView(14_400, 12)).toBe(false);
    expect(limitInView(null, 300)).toBe(false);
    expect(limitInView(1000, 0)).toBe(false);
    expect(limitNote(1000, 300)).toBe("Daily limit 1,000 requests: the busiest day used 30%.");
    expect(limitNote(14_400, 12)).toBe("Daily limit 14,400 requests: the busiest day used <1%.");
    expect(limitNote(1000, 0)).toBe("Daily limit 1,000 requests: no call counted against it in these days.");
    expect(limitNote(null, 5)).toBe("No daily request limit.");
  });

  it("reads a day and a model's chart out in words", () => {
    expect(dayTitle(BUSY.points[0]!)).toBe("20 Oct 2026: 300 requests counted, 0 replayed, 3 rate limited or moved, no errors");
    expect(dayTitle(point("2026-10-26", { requests: 1, errors: 1 }))).toBe("26 Oct 2026: 1 request counted, 0 replayed, 0 rate limited or moved, 1 error");
    const days = historyDays([BUSY], 14);
    expect(historySummary(BUSY, pointsOn(BUSY, days))).toBe(
      "chat-model-a, 14 days: 500 requests counted against its limits, 30 replayed, 3 rate limited or moved to another model. The busiest day was 20 Oct 2026, with 300 requests. Daily limit 1,000 requests: the busiest day used 30%.",
    );
  });
});

describe("the last 14 days", () => {
  it("asks for 14 days and draws each model that had calls, its limit as a line when in view", async () => {
    await renderHistory(history([QUIET, FAR_BELOW, BUSY]));
    const section = await screen.findByRole("region", { name: "Last 14 days" });
    expect(api.sent("GET", /^\/admin\/ai-usage\/history\?days=14$/)).toHaveLength(1);

    const cards = within(section).getAllByTestId("history-model");
    expect(cards.map((card) => card.dataset.model)).toEqual([CHAT, SMALL]);
    const busy = cards[0]!;
    expect(within(busy).getByRole("heading", { level: 3, name: CHAT })).toBeTruthy();
    expect(busy.textContent).toContain("Requests500");
    expect(busy.textContent).toContain("429s and failovers3");
    expect(within(busy).getByTestId("history-limit-line").textContent).toBe("Daily limit 1,000");
    expect(within(busy).getByTestId("history-trouble-line")).toBeTruthy();
    expect(within(busy).getByRole("img").querySelectorAll("rect title")).toHaveLength(14);

    const small = cards[1]!;
    expect(within(small).queryByTestId("history-limit-line")).toBeNull();
    expect(within(small).queryByTestId("history-trouble-line")).toBeNull();
    expect(within(small).getByTestId("history-limit").textContent).toBe("Daily limit 14,400 requests: the busiest day used <1%.");

    expect(within(section).getByTestId("history-quiet").textContent).toBe(`No calls in these days: ${EMBED}.`);
    expect(within(section).getByRole("list", { name: "Legend" }).textContent).toContain("Rate limited (429) or moved to another model");
  });

  it("keeps every number, tokens included, in a table behind each chart", async () => {
    await renderHistory(history([BUSY]));
    const card = await screen.findByTestId("history-model");
    fireEvent.click(within(card).getByText("Show as table"));
    const table = within(card).getByTestId("history-table");
    const rows = within(table).getAllByRole("row");
    expect(rows[0]!.textContent).toBe("DayRequestsReplayedRate limited (429)FailoversErrorsInput tokensOutput tokens");
    expect(rows).toHaveLength(15);
    expect(rows[8]!.textContent).toBe("20 Oct 2026300021090,00012,000");
    expect(rows[12]!.textContent).toBe("24 Oct 20261203000040,0005,000");
    expect(rows[13]!.textContent).toBe("25 Oct 20260000000");
  });

  it("says so when no model made a call", async () => {
    await renderHistory(history([QUIET]));
    expect((await screen.findByTestId("history-empty")).textContent).toBe("No model calls in the last 14 days.");
  });

  it("says what went wrong, with a way to try again, when the history cannot be read", async () => {
    await renderHistory(problemResponse(503, "service-unavailable"));
    const section = await screen.findByRole("region", { name: "Last 14 days" });
    expect(within(section).getByRole("alert")).toBeTruthy();
    expect(within(section).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("shows nothing, and asks nothing, for people who do not look after the AI features", async () => {
    await renderHistory(history([BUSY]), knowledgeViewer("employee"));
    expect(screen.queryByRole("region", { name: "Last 14 days" })).toBeNull();
    expect(api.requests).toHaveLength(0);
  });
});
