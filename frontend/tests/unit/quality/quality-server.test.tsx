import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import QualityPage, { metadata } from "@/app/(app)/app/admin/quality/page";
import RunPage, { metadata as runMetadata } from "@/app/(app)/app/admin/quality/runs/[runId]/page";
import { QualityOverview } from "@/components/quality/quality-overview";
import { RunDetail } from "@/components/quality/run-detail";

import { COMMIT, PROMPT_SHA, RAG_RUN, SPLIT_SHA, TREE, answer, emptyMatrix, fairnessView, guardrailEvent, overview, problem, redteamMatrix, result, runDetail } from "./fixtures";

/* The server's view of the API. */
const server = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/server/page-api", async () => {
  const { settle } = await import("@/lib/api/request");
  return { pageApi: async () => ({ GET: server.GET }), load: (request: Parameters<typeof settle>[0]) => settle(request) };
});

/* The islands load their code after the page; the permission gate reads the session cookie. Both stand in here. */
vi.mock("@/components/quality/guardrail-loader", () => ({ GuardrailLoader: () => <div data-testid="guardrail-loader" /> }));
vi.mock("@/components/quality/trends-loader", () => ({ TrendsLoader: () => <div data-testid="trends-loader" /> }));
vi.mock("@/components/admin/permission-gate", () => ({ PermissionGate: () => <div data-testid="permission-gate" /> }));

type Routes = Record<string, (init: { params?: { path?: Record<string, string>; query?: Record<string, unknown> } }) => unknown>;

function serve(routes: Routes) {
  server.GET.mockImplementation((path: string, init = {}) => (routes[path] ? routes[path](init) : problem("not-found", 404)));
}

beforeEach(() => {
  server.GET.mockReset();
});

describe("the Quality page", () => {
  it("prerenders its heading and sentence, then the gated overview", () => {
    render(<QualityPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Quality" })).toBeTruthy();
    expect(screen.getByText("How Verve's AI features measure up in their latest evaluation runs.")).toBeTruthy();
    expect(metadata.title).toBe("Quality");
    expect(runMetadata.title).toBe("Evaluation run");
  });

  it("renders the run page's heading with a way back", () => {
    render(<RunPage params={Promise.resolve({ runId: RAG_RUN })} searchParams={Promise.resolve({})} />);
    expect(screen.getByRole("heading", { level: 1, name: "Evaluation run" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /Quality/ }).getAttribute("href")).toBe("/app/admin/quality");
  });
});

describe("the overview", () => {
  const routes: Routes = {
    "/admin/quality/overview": () => answer(overview()),
    "/admin/quality/redteam": () => answer(redteamMatrix()),
    "/admin/quality/fairness": () => answer(fairnessView()),
    "/admin/guardrail-events": () => answer({ items: [guardrailEvent("e1")], next_cursor: null }),
  };

  it("shows six suite cards and the judge card, then every section in order", async () => {
    serve(routes);
    render(await QualityOverview());

    const cards = screen.getAllByTestId("suite-card");
    expect(cards.map((card) => card.dataset.suite)).toEqual(["rag", "agent", "redteam", "text2sql", "screening", "judge"]);
    expect(cards[4]!.textContent).toContain("No runs loaded yet");
    expect(screen.getByTestId("judge-card").dataset.state).toBe("calibrated");

    const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(headings).toEqual(["Latest runs", "Trends", "Red-team matrix", "Fairness", "Judge agreement", "Guardrail events"]);
    for (const name of headings) {
      expect(screen.getByRole("region", { name: name! })).toBeTruthy();
    }
    expect(server.GET).toHaveBeenCalledWith("/admin/guardrail-events", { params: { query: { limit: 20 } } });
  });

  it("keeps a section's heading and gives the reason when its part cannot be read", async () => {
    serve({ ...routes, "/admin/quality/redteam": () => problem("Service unavailable", 503) });
    render(await QualityOverview());
    const section = screen.getByRole("region", { name: "Red-team matrix" });
    expect(section.textContent).toContain("This part could not be read");
    expect(screen.getByRole("region", { name: "Fairness" })).toBeTruthy();
  });

  it("says plainly when no red-team run is loaded", async () => {
    serve({ ...routes, "/admin/quality/redteam": () => answer(emptyMatrix()) });
    render(await QualityOverview());
    expect(screen.getByText("No red-team run loaded yet.")).toBeTruthy();
  });

  it("shows the problem instead of the overview when the API refuses", async () => {
    serve({ ...routes, "/admin/quality/overview": () => problem("forbidden", 403) });
    render(await QualityOverview());
    expect(screen.queryByTestId("quality-overview")).toBeNull();
  });
});

describe("a run's drill-down", () => {
  const params = (runId = RAG_RUN) => Promise.resolve({ runId });
  const search = (value: Record<string, string> = {}) => Promise.resolve(value);

  function serveRun(detail = runDetail(), items = [result("rag-dev-017"), result("rag-dev-031", { trial: 2, failure: "unsupported_sentence:2" })], next: string | null = null) {
    serve({
      "/admin/quality/runs/{run_id}": (init) => (init.params?.path?.run_id === detail.run_id ? answer(detail) : problem("not-found", 404)),
      "/admin/quality/runs/{run_id}/results": () => answer({ items, next_cursor: next }),
    });
  }

  it("opens a fake-sourced run with the fake notice beside its mode", async () => {
    serveRun();
    render(await RunDetail({ params: params(), searchParams: search() }));
    const header = screen.getByTestId("run-header");
    expect(within(header).getByRole("heading", { level: 2 }).textContent).toBe("Policy answers");
    expect(within(header).getByTestId("mode-badge").dataset.mode).toBe("fake_sourced");
    expect(within(header).getByRole("note").textContent).toBe("Fake provider: checks the pipeline, measures nothing about the models.");
    expect(within(header).getByTestId("run-headline").textContent).toContain("0.82 (95% CI 0.74–0.88)");
    expect(header.textContent).toContain("40 items × 3 trials");
    expect(header.textContent).toContain("Development split");
  });

  it("has no fake notice for a run the models answered", async () => {
    serveRun(runDetail({ mode: "live", fake_sourced: false, provenance: { ...runDetail().provenance, sources: ["live"] } }));
    render(await RunDetail({ params: params(), searchParams: search() }));
    expect(screen.queryByTestId("fake-banner")).toBeNull();
    expect(screen.getByTestId("mode-badge").dataset.mode).toBe("live");
  });

  it("lists every metric with value, interval, method, N and the better direction in words", async () => {
    serveRun();
    render(await RunDetail({ params: params(), searchParams: search() }));
    const table = screen.getByTestId("run-metrics");
    const rows = within(table).getAllByRole("row");
    expect(rows[0]!.textContent).toBe("MetricValue95% CIMethodNBetter");
    expect(rows[1]!.textContent).toBe("Correct answersanswer_correct0.820.74–0.88Wilson120higher is better");
    expect(rows[3]!.textContent).toBe("95th percentile latencylatency_p951,840 ms–None120lower is better");
    expect(rows[4]!.textContent).toContain("graded by the judge; not quotable");
    const categories = screen.getByTestId("run-categories");
    expect(within(categories).getAllByText("Show metrics")).toHaveLength(2);
  });

  it("pages the failing items and filters them by category through the address", async () => {
    serveRun(undefined, undefined, "cursor-2");
    render(await RunDetail({ params: params(), searchParams: search({ category: "expenses" }) }));
    expect(server.GET).toHaveBeenCalledWith("/admin/quality/runs/{run_id}/results", {
      params: { path: { run_id: RAG_RUN }, query: { passed: false, category: "expenses", cursor: undefined, limit: 25 } },
    });
    const section = screen.getByRole("region", { name: "Failing items" });
    const filters = within(section).getAllByTestId("category-filter");
    expect(filters.map((link) => link.textContent)).toEqual(["All categories", "Leave policy", "Expenses"]);
    expect(filters[2]!.getAttribute("aria-current")).toBe("page");
    expect(filters[1]!.getAttribute("href")).toBe(`/app/admin/quality/runs/${RAG_RUN}?category=leave_policy#failing-items`);
    const rows = within(within(section).getByTestId("failing-items")).getAllByRole("row");
    expect(rows[1]!.textContent).toBe("rag-dev-0171Leave policyIncorrectRetrieval miss: policy-012");
    expect(rows[2]!.textContent).toBe("rag-dev-0313Leave policyIncorrectUnsupported sentence: 2");
    expect(within(section).getByRole("link", { name: "Next 25" }).getAttribute("href")).toBe(`/app/admin/quality/runs/${RAG_RUN}?category=expenses&cursor=cursor-2#failing-items`);
  });

  it("shows the provenance in the monospaced face and the command that verifies the report, with Copy", async () => {
    serveRun();
    render(await RunDetail({ params: params(), searchParams: search() }));
    expect(screen.getByTestId("provenance-tree").textContent).toBe(TREE);
    expect(screen.getByTestId("provenance-tree").className).toContain("font-mono");
    expect(screen.getByTestId("provenance-commit").textContent).toBe(COMMIT);
    expect(screen.getByTestId("provenance-split").textContent).toBe(`${SPLIT_SHA} · reviewed in the registry`);
    const provenance = screen.getByTestId("run-provenance");
    expect(provenance.textContent).toContain("chat: chat-model-a (pinned)");
    expect(provenance.textContent).toContain(PROMPT_SHA);
    expect(provenance.textContent).toContain("the stand-in models");
    const verify = screen.getByRole("region", { name: "Verify this report" });
    expect(within(verify).getByTestId("verify-command").textContent).toBe(`make verify-report RUN=${RAG_RUN}`);
    expect(within(verify).getByRole("button", { name: "Copy the verify command" })).toBeTruthy();
    expect(within(verify).getByRole("status")).toBeTruthy();
  });

  it("says there is no such run for an unknown id", async () => {
    serveRun();
    render(await RunDetail({ params: params("0193b000-0000-7000-8000-00000000ffff"), searchParams: search() }));
    expect(screen.getByTestId("eval-run-missing")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to Quality" }).getAttribute("href")).toBe("/app/admin/quality");
  });
});
