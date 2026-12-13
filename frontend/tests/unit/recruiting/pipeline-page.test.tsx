import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { JobPipeline } from "@/components/recruiting/pipeline/job-pipeline";
import type { Viewer } from "@/lib/session/viewer";

import { applicationSource, cardSource, jobSource, movesFor, pipelineSource } from "../../support/recruiting";
import { fakeApi, pageWrapper, problemResponse, testQueryClient, viewerAs, withClock, type FakeApi } from "../../support/talent";

vi.mock("motion/react", async () => (await import("../../support/recruiting")).motionMock);
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const address = vi.hoisted(() => ({ search: "" }));
vi.mock("next/navigation", () => ({ useParams: () => ({ id: "req-backend" }), useSearchParams: () => new URLSearchParams(address.search) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const MEERA: Viewer = { ...viewerAs("hr", "Meera Iyer"), permissions: ["recruiting.read", "recruiting.write", "recruiting.manage", "compensation.write"] };

const BOARD = pipelineSource([
  cardSource("Ira Kulkarni", "applied"),
  cardSource("Tara Joshi", "interview"),
  cardSource("Kiran Dutta", "offer", { offer_status: "accepted", allowed_moves: movesFor("offer", "hr", { offerAccepted: true }) }),
]);

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  address.search = "";
  api.on("GET", /^\/recruiting\/requisitions\/req-backend\/pipeline$/, () => Response.json(BOARD));
});

/** The page as the app shows it; the viewer is a promise the first render waits for. */
async function openPage(viewer: Viewer = MEERA) {
  await act(async () => {
    render(<JobPipeline />, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

/** The stage the named candidate's card is in now. */
function stageOf(name: string): string | undefined {
  return screen.getByRole("button", { name }).closest<HTMLElement>("[data-testid='pipeline-card']")?.dataset.stage;
}

async function moveWithKeyboard(name: string, stage: string) {
  fireEvent.click(await screen.findByRole("button", { name: `Move ${name}` }));
  fireEvent.click(within(screen.getByRole("dialog", { name: `Move ${name}` })).getByRole("button", { name: stage }));
}

describe("the pipeline page", () => {
  it("shows the job above its board", async () => {
    await openPage();

    const job = await screen.findByTestId("pipeline-job");
    expect(within(job).getByText("Senior Backend Engineer")).toBeTruthy();
    expect(within(job).getByTestId("requisition-status").textContent).toBe("Open");
    expect(within(job).getByText(/0 of 2 hired · Open 20 days/)).toBeTruthy();
    expect(within(job).getByRole("button", { name: "Add candidate" })).toBeTruthy();
  });

  it("moves a card at once, sends the version it was moved from, and keeps the API's answer", async () => {
    let answer: (response: Response) => void = () => undefined;
    api.on("POST", /^\/recruiting\/applications\/app-ira-kulkarni\/move$/, () => new Promise<Response>((resolve) => (answer = resolve)));
    await openPage();

    await moveWithKeyboard("Ira Kulkarni", "Screening");

    // On the board before the API has answered, waiting there.
    await waitFor(() => expect(stageOf("Ira Kulkarni")).toBe("screening"));
    expect(screen.getByRole("button", { name: "Ira Kulkarni" }).closest("[data-testid='pipeline-card']")?.getAttribute("aria-busy")).toBe("true");
    await waitFor(() => expect(api.sent("POST", /move$/)).toHaveLength(1));
    answer(Response.json(cardSource("Ira Kulkarni", "screening", { version: 2 })));
    const [request] = api.sent("POST", /move$/);
    expect(request?.headers.get("If-Match")).toBe('"1"');
    expect(await request?.json()).toEqual({ to_stage: "screening", reason: null, note: null });
    // The API's card: no longer saving, with the moves allowed from Screening.
    expect(await screen.findByRole("button", { name: "Move Ira Kulkarni" })).toBeTruthy();
    expect(stageOf("Ira Kulkarni")).toBe("screening");
  });

  it("puts the card back when someone else changed the candidate first, says so, and reads the board again", async () => {
    api.on("POST", /^\/recruiting\/applications\/app-ira-kulkarni\/move$/, () => problemResponse(412, "precondition-failed"));
    await openPage();

    await moveWithKeyboard("Ira Kulkarni", "Screening");

    await waitFor(() => expect(stageOf("Ira Kulkarni")).toBe("applied"));
    expect(vi.mocked(toast.error)).toHaveBeenCalledWith("Ira Kulkarni was not moved", {
      description: "Someone changed this candidate a moment ago. The board now shows the latest.",
    });
    await waitFor(() => expect(api.sent("GET", /pipeline$/)).toHaveLength(2));
  });

  it("gives the API's own reason when a move no longer fits the application", async () => {
    api.on("POST", /^\/recruiting\/applications\/app-ira-kulkarni\/move$/, () => problemResponse(409, "application-stage", "Ira Kulkarni moved to Screening a moment ago."));
    await openPage();

    await moveWithKeyboard("Ira Kulkarni", "Screening");

    await waitFor(() => expect(vi.mocked(toast.error)).toHaveBeenCalledWith("Ira Kulkarni was not moved", { description: "Ira Kulkarni moved to Screening a moment ago." }));
    expect(stageOf("Ira Kulkarni")).toBe("applied");
    await waitFor(() => expect(api.sent("GET", /pipeline$/)).toHaveLength(2));
  });

  it("opens the candidate named in the address, and a card's candidate when it is pressed", async () => {
    address.search = "?application=app-ira-kulkarni";
    api.on("GET", /^\/recruiting\/applications\/app-ira-kulkarni$/, () => Response.json(applicationSource({ stage: "applied", allowed_moves: movesFor("applied") })));
    const tara = { id: "cand-tara-joshi", first_name: "Tara", last_name: "Joshi", email: "tara.joshi@mail.example.com", location: null, version: 1 };
    api.on("GET", /^\/recruiting\/applications\/app-tara-joshi$/, () => Response.json(applicationSource({ id: "app-tara-joshi", candidate: tara })));
    await openPage();

    const drawer = await screen.findByRole("dialog", { name: "Ira Kulkarni" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Tara Joshi" }));
    expect(await screen.findByRole("dialog", { name: "Tara Joshi" })).toBeTruthy();
  });

  it("offers Add candidate only when the job takes candidates", async () => {
    api.on("GET", /^\/recruiting\/requisitions\/req-backend\/pipeline$/, () =>
      Response.json(pipelineSource([cardSource("Ira Kulkarni", "applied")], jobSource("req-backend", { status: "on_hold", allowed_actions: ["reopen", "close"] }))),
    );
    await openPage();

    const job = await screen.findByTestId("pipeline-job");
    expect(within(job).getByTestId("requisition-status").textContent).toBe("On hold");
    expect(within(job).queryByRole("button", { name: "Add candidate" })).toBeNull();
  });
});
