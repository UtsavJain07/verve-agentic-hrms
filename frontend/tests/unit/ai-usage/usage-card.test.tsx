import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AiUsagePage, { metadata } from "@/app/(app)/app/admin/ai-usage/page";
import UsageView from "@/components/admin/ai-usage/usage-view";
import type { AiUsage } from "@/lib/ai/usage";
import { getQueryClient } from "@/lib/query-client";
import type { Viewer } from "@/lib/session/viewer";

import { aiUsage, knowledgeViewer, modelUsage, problemAnswer } from "../../support/ask";
import { fakeApi, pageWrapper, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("@/components/admin/ai-usage/usage-loader", () => ({ UsageLoader: () => <div data-testid="usage-loader" /> }));

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  // The view reads through the tab's shared cache: each test starts it empty.
  getQueryClient().clear();
});

afterEach(() => {
  vi.useRealTimers();
});

const WATCHER = knowledgeViewer("admin", ["directory.read", "ai.quality.read"]);

function answerUsage(usage: AiUsage = aiUsage()) {
  api.on("GET", /^\/admin\/ai-usage$/, () => Response.json(usage));
}

async function renderCard(viewer: Viewer = WATCHER) {
  await act(async () => {
    render(<UsageView />, { wrapper: pageWrapper(testQueryClient(), viewer) });
  });
}

describe("the AI usage page", () => {
  it("prerenders its heading and title", () => {
    render(<AiUsagePage />);
    expect(screen.getByRole("heading", { level: 1, name: "AI usage" })).toBeTruthy();
    expect(screen.getByTestId("usage-loader")).toBeTruthy();
    expect(metadata.title).toBe("AI usage");
  });

  it("is refused to people who do not look after the AI features", async () => {
    await renderCard(knowledgeViewer("employee"));
    expect(screen.queryByTestId("ai-usage")).toBeNull();
    expect(screen.getByText("AI usage is for the people who look after the AI features.")).toBeTruthy();
    expect(api.requests).toHaveLength(0);
  });
});

describe("the AI usage card", () => {
  it("shows each chat model's requests and tokens against its daily limits, with the reserve marked", async () => {
    answerUsage();
    await renderCard();
    const models = await screen.findAllByRole("article");
    const chat = models.filter((model) => model.getAttribute("data-testid") === "ai-usage-model");
    expect(chat.map((model) => model.getAttribute("data-model"))).toEqual(["openai/gpt-oss-120b", "qwen/qwen3.8-27b"]);
    const first = chat[0] as HTMLElement;
    const rings = within(first).getAllByTestId("ai-usage-ring");
    expect(rings.map((ring) => ring.getAttribute("data-label"))).toEqual(["Requests today", "Tokens today"]);
    expect(rings[0]?.textContent).toContain("31%");
    expect(rings[0]?.textContent).toContain("312 of 1,000 requests");
    expect(rings[1]?.textContent).toContain("50,000 of 2,00,000 tokens");
    expect(rings[0]?.querySelectorAll("line")).toHaveLength(2);
    expect(first.textContent).toContain("Interactive300");
    expect(first.textContent).toContain("28 requests · 7,400 tokens");
    expect(first.textContent).toContain("820 ms");
    expect(within(first).getByTestId("ai-usage-breaker").getAttribute("data-state")).toBe("closed");
    expect(within(chat[1] as HTMLElement).getByTestId("ai-usage-breaker").textContent).toContain("Half open");
  });

  it("shows the account's neurons against the daily allowance", async () => {
    answerUsage();
    await renderCard();
    const neurons = await screen.findByTestId("ai-usage-neurons");
    expect(neurons.textContent).toContain("6,500 of 10,000 neurons");
    expect(neurons.textContent).toContain("65%");
  });

  it("lists the models without daily limits in a table", async () => {
    answerUsage();
    await renderCard();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByTestId("ai-usage-model");
    expect(rows.map((row) => row.getAttribute("data-model"))).toEqual(["@cf/baai/bge-small-en-v1.5"]);
  });

  it("counts replayed calls apart, model by model, and names the mode", async () => {
    answerUsage(
      aiUsage({
        mode: "replay",
        models: [modelUsage("openai/gpt-oss-120b", { requests: 0, tokens_in: 0, tokens_out: 0, by_class: {}, replayed: 4, p50_ms: null, p95_ms: null })],
      }),
    );
    await renderCard();
    const overview = await screen.findByTestId("ai-usage-overview");
    expect(overview.getAttribute("data-mode")).toBe("replay");
    expect(within(overview).getByTestId("ai-usage-mode").textContent).toBe("Replay");
    expect(screen.getByTestId("ai-usage-replayed-total").textContent).toBe("4");
    const model = screen.getByTestId("ai-usage-model");
    expect(model.getAttribute("data-replayed")).toBe("4");
    expect(within(model).getByTestId("ai-usage-replayed").textContent).toContain("4 replayed");
  });

  it("asks again every 30 seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answerUsage();
    await renderCard();
    await screen.findByTestId("ai-usage");
    expect(api.sent("GET", /^\/admin\/ai-usage$/)).toHaveLength(1);
    answerUsage(aiUsage({ models: [modelUsage("openai/gpt-oss-120b", { requests: 500 })] }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    await waitFor(() => expect(api.sent("GET", /^\/admin\/ai-usage$/)).toHaveLength(2));
    await waitFor(() => expect(screen.getAllByTestId("ai-usage-ring")[0]?.textContent).toContain("500 of 1,000 requests"));
  });

  it("shows a failure with a way to try again", async () => {
    api.on("GET", /^\/admin\/ai-usage$/, () => problemAnswer(403, "forbidden"));
    await renderCard();
    expect(await screen.findByRole("alert")).toBeTruthy();
    answerUsage();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("ai-usage")).toBeTruthy();
  });
});
