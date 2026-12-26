import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AskBar } from "@/components/analytics/ask-bar";

import { CATALOGUE, QUESTION, analyticsAnswer, answer, problem } from "./support";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function renderBar({ initialQuestion = "", focusOnMount = false } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AskBar initialQuestion={initialQuestion} focusOnMount={focusOnMount} />
    </QueryClientProvider>,
  );
}

function questionBox(): HTMLInputElement {
  return screen.getByRole("textbox", { name: "Your question" }) as HTMLInputElement;
}

function ask(question: string) {
  fireEvent.change(questionBox(), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

/** The POSTs to `path`, by their bodies. */
function posted(path: string): unknown[] {
  return api.POST.mock.calls.filter(([called]) => called === path).map(([, init]) => init.body);
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  api.GET.mockImplementation(() => answer(CATALOGUE));
  api.POST.mockImplementation((path: string) => (path === "/analytics/pins" ? answer({ id: "pin-1" }, 201) : answer(analyticsAnswer())));
});

describe("Ask your data", () => {
  it("asks the question typed, shows the steps while it works, then the answer", async () => {
    let reply: (value: unknown) => void = () => undefined;
    api.POST.mockImplementation(() => new Promise((resolve) => (reply = resolve)));
    renderBar();

    ask(`  ${QUESTION}  `);
    await waitFor(() => expect(posted("/analytics/questions")).toEqual([{ question: QUESTION }]));
    const steps = await screen.findByRole("list", { name: "Progress of your question" });
    expect(within(steps).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Writing the SQL: in progress",
      "Checking it: to come",
      "Running it: to come",
      "Drawing the chart: to come",
    ]);
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => reply(await answer(analyticsAnswer())));
    const panel = await screen.findByTestId("analytics-answer");
    expect(within(panel).getByRole("heading", { level: 3, name: "Leavers by department" })).toBeTruthy();
    expect(panel.textContent).toContain("one in Engineering and one in Finance");
    expect(within(panel).getByTestId("answer-row-count").textContent).toBe("2 rows");
    expect(within(panel).getByText("Show SQL")).toBeTruthy();
    expect(within(panel).getByTestId("sql-text").textContent).toContain("analytics.attrition_monthly");
    expect(screen.queryByTestId("ask-stepper")).toBeNull();
    expect(screen.getByText("Answer ready: Leavers by department.")).toBeTruthy();
  });

  it("pins the answer once, then says it is pinned", async () => {
    renderBar();
    ask(QUESTION);
    const pin = await screen.findByRole("button", { name: "Pin to Command Center" });
    fireEvent.click(pin);

    await screen.findByRole("button", { name: "Pinned" });
    expect(posted("/analytics/pins")).toEqual([{ query_id: "q-0001" }]);
    expect(screen.getByText("Pinned to the Command Center.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the Command Center" }).getAttribute("href")).toBe("/app");

    fireEvent.click(screen.getByRole("button", { name: "Pinned" }));
    expect(posted("/analytics/pins")).toHaveLength(1);
  });

  it("says so when eight charts are pinned already", async () => {
    api.POST.mockImplementation((path: string) => (path === "/analytics/pins" ? problem("pin-limit", 409) : answer(analyticsAnswer())));
    renderBar();
    ask(QUESTION);
    fireEvent.click(await screen.findByRole("button", { name: "Pin to Command Center" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("You have pinned eight charts already.");
    expect(screen.getByRole("button", { name: "Pin to Command Center" })).toBeTruthy();
  });

  it("gives a rejected question's headline and the reason in plain words, and does not offer the same question again", async () => {
    const reason = "The query read a table outside the analytics views.";
    api.POST.mockImplementation(() => problem("sql-rejected", 422, reason));
    renderBar();
    ask("Show me everyone's salary and bank account");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(`That question could not be answered safely. ${reason}`);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByTestId("analytics-answer")).toBeNull();
  });

  it("offers to try again after a failure that may pass", async () => {
    api.POST.mockImplementationOnce(() => problem("service-unavailable", 503)).mockImplementation(() => answer(analyticsAnswer()));
    renderBar();
    ask(QUESTION);

    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByTestId("analytics-answer");
    expect(posted("/analytics/questions")).toEqual([{ question: QUESTION }, { question: QUESTION }]);
  });

  it("asks an example from the catalogue straight away", async () => {
    renderBar();
    const examples = await screen.findByRole("list", { name: "Or start with one of these" });
    expect(within(examples).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Headcount by department",
      QUESTION,
      "Joiners by month this year",
    ]);

    fireEvent.click(within(examples).getByRole("button", { name: "Headcount by department" }));
    await waitFor(() => expect(posted("/analytics/questions")).toEqual([{ question: "Headcount by department" }]));
    expect(questionBox().value).toBe("Headcount by department");
    expect(api.GET).toHaveBeenCalledWith("/analytics/catalogue");
  });

  it("starts from a question it is given, with the cursor in the box, and waits to be asked", () => {
    renderBar({ initialQuestion: QUESTION, focusOnMount: true });
    expect(questionBox().value).toBe(QUESTION);
    expect(document.activeElement).toBe(questionBox());
    expect(api.POST).not.toHaveBeenCalled();
  });

  it("shows an answer that came without SQL as its words alone, with nothing to pin", async () => {
    api.POST.mockImplementation(() =>
      answer(analyticsAnswer({ status: "degraded", sql: null, chart: null, columns: [], rows: [], row_count: 0, explanation: "Answers need the AI model, which is not available right now." })),
    );
    renderBar();
    ask(QUESTION);

    const panel = await screen.findByTestId("analytics-answer");
    expect(panel.getAttribute("data-status")).toBe("degraded");
    expect(panel.textContent).toContain("not available right now");
    expect(within(panel).queryByText("Show SQL")).toBeNull();
    expect(within(panel).queryByRole("button", { name: "Pin to Command Center" })).toBeNull();
    expect(within(panel).queryByRole("figure")).toBeNull();
  });

  it("notes pay figures in an answer", async () => {
    api.POST.mockImplementation(() => answer(analyticsAnswer({ flags: ["sensitive"] })));
    renderBar();
    ask("Payroll cost by month");
    const panel = await screen.findByTestId("analytics-answer");
    await waitFor(() => expect(panel.textContent).toContain("It includes pay figures"));
  });
});
