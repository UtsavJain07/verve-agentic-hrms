import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SearchPlaygroundPage, { metadata } from "@/app/(app)/app/knowledge/playground/page";
import PlaygroundView from "@/components/knowledge/playground/playground-view";
import type { SearchExplain } from "@/lib/knowledge/search";
import { getQueryClient } from "@/lib/query-client";
import type { Viewer } from "@/lib/session/viewer";

import { knowledgeViewer, problemAnswer, searchExplain } from "../../support/ask";
import { fakeApi, pageWrapper, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("@/components/knowledge/playground/playground-loader", () => ({ PlaygroundLoader: () => <div data-testid="playground-loader" /> }));

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  // The view reads through the tab's shared cache: each test starts it empty.
  getQueryClient().clear();
});

const KEEPER = knowledgeViewer("hr", ["directory.read", "knowledge.manage"]);

async function renderPlayground(viewer: Viewer = KEEPER) {
  await act(async () => {
    render(<PlaygroundView />, { wrapper: pageWrapper(testQueryClient(), viewer) });
  });
}

function answerSearch(explain: SearchExplain = searchExplain()) {
  api.on("GET", /^\/knowledge\/search\?/, () => Response.json(explain));
}

function search(question: string) {
  fireEvent.change(screen.getByRole("searchbox", { name: "Question to search for" }), { target: { value: question } });
  fireEvent.submit(screen.getByTestId("playground-form"));
}

describe("the search playground page", () => {
  it("prerenders its heading and title", () => {
    render(<SearchPlaygroundPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Search playground" })).toBeTruthy();
    expect(screen.getByTestId("playground-loader")).toBeTruthy();
    expect(metadata.title).toBe("Search playground");
  });

  it("is refused to people who do not keep the policies", async () => {
    await renderPlayground(knowledgeViewer("employee"));
    expect(screen.queryByTestId("playground-form")).toBeNull();
    expect(screen.getByText("The search playground is for the people who keep the policies.")).toBeTruthy();
  });
});

describe("searching", () => {
  it("searches for the question and shows every stage side by side", async () => {
    answerSearch();
    await renderPlayground();
    search("  Can I carry forward unused sick leave?  ");
    await screen.findByTestId("playground-final");
    const [request] = api.sent("GET", /^\/knowledge\/search/);
    expect(new URL(request?.url ?? "http://web.test").searchParams.get("q")).toBe("Can I carry forward unused sick leave?");

    const stages = screen.getAllByTestId("playground-stage");
    expect(stages.map((stage) => stage.getAttribute("data-stage"))).toEqual(["vector", "keyword", "fused", "reranked"]);
    expect(stages.map((stage) => within(stage).getAllByTestId("playground-hit").length)).toEqual([3, 2, 3, 7]);
    const reranked = stages[3] as HTMLElement;
    expect(within(reranked).getByRole("heading", { level: 3 }).textContent).toBe("Reranked7");
    expect(within(reranked).getAllByTestId("playground-hit").filter((hit) => hit.getAttribute("data-picked") === "true")).toHaveLength(5);
  });

  it("marks the passage the section cap passed over among the final five", async () => {
    answerSearch();
    await renderPlayground();
    search("Can I carry forward unused sick leave?");
    const final = await screen.findByTestId("playground-final");
    const rows = within(final).getAllByTestId("playground-final-row");
    expect(rows.map((row) => row.getAttribute("data-capped"))).toEqual([null, null, "true", null, null, null]);
    expect(rows[2]?.textContent).toContain("Passed over: two passages of its section were chosen already");
    expect(rows[0]?.textContent).toContain("[1]");
  });

  it("shows the abstention check, the models, what was worked around and the timings", async () => {
    answerSearch(
      searchExplain({
        mode: "hybrid_fused",
        degraded: ["reranker_unavailable"],
        reranker_model: null,
        abstention: { abstain: true, reason: "low_score", top_score: 0.012, threshold: 0.0325, source: "provisional" },
      }),
    );
    await renderPlayground();
    search("Calibration huddles?");
    const check = await screen.findByTestId("playground-abstention");
    expect(check.getAttribute("data-abstain")).toBe("true");
    expect(within(check).getByRole("heading", { level: 2 }).textContent).toBe("Would abstain: the best score is under τ");
    expect(check.textContent).toContain("Hybrid, fused without the reranker");
    expect(check.textContent).toContain("0.012");
    expect(check.textContent).toContain("0.0325");
    expect(check.textContent).toContain("provisional, not tuned yet");
    expect(check.textContent).toContain("not reranked");
    expect(screen.getByTestId("playground-degraded").textContent).toContain("Reranker unavailable: the fused order is kept");
    expect(screen.getByTestId("playground-timings").textContent).toContain("Rerank230 ms");
    await waitFor(() => expect(screen.getByTestId("playground-announcement").textContent).toBe("Search finished. Would abstain: the best score is under τ, with 5 passages picked."));
  });

  it("searches again for the same question on request", async () => {
    answerSearch();
    await renderPlayground();
    search("Sick leave?");
    await screen.findByTestId("playground-final");
    search("Sick leave?");
    await waitFor(() => expect(api.sent("GET", /^\/knowledge\/search/)).toHaveLength(2));
  });

  it("shows a refusal with a way to try again", async () => {
    api.on("GET", /^\/knowledge\/search\?/, () => problemAnswer(429, "rate-limited", "60"));
    await renderPlayground();
    search("Sick leave?");
    expect((await screen.findByRole("alert")).textContent).toContain("Too many requests");
    answerSearch();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("playground-final")).toBeTruthy();
  });
});
