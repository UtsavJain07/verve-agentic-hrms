import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Library } from "@/components/knowledge/library/library";
import type { DocumentCard } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

import { documentCardSource, draftSummarySource, knowledgeViewer } from "../../support/knowledge";
import { fakeApi, pageWrapper, testQueryClient, withClock, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
vi.mock("next/navigation", () => ({ usePathname: () => "/app/knowledge", useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("@/components/knowledge/ask/ask-panel", () => ({
  AskPanel: ({ documentId }: { documentId?: string }) => <p data-testid="ask-panel">{documentId ?? "every policy"}</p>,
}));

const TODAY = "2026-10-26";
const PRIYA = knowledgeViewer("employee", "Priya Nair");
const MEERA = knowledgeViewer("hr", "Meera Iyer");

const DESK = documentCardSource();
const LEAVE = documentCardSource({ id: "1b7c4e2a-5f1d-4c3b-9a8e-1d2c3b4a5f61", doc_key: "leave-policy", title: "Leave policy", category: "leave" });

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  api.on("GET", /^\/knowledge\/documents(\?.*)?$/, () => Response.json(page([DESK, LEAVE])));
  api.on("GET", /^\/departments$/, () => Response.json([]));
  api.on("GET", /^\/locations$/, () => Response.json([]));
});

function page(items: DocumentCard[], next: string | null = null) {
  return { items, next_cursor: next };
}

/** The query of each request for the library, in order. */
function listQueries(): URLSearchParams[] {
  return api.sent("GET", /^\/knowledge\/documents(\?.*)?$/).map((request) => new URL(request.url).searchParams);
}

async function openLibrary(viewer: Viewer) {
  await act(async () => {
    render(<Library />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), viewer) });
  });
  return screen.findByRole("list", { name: "Policies" });
}

describe("the policy library", () => {
  it("lists the policies a reader may read, with nothing to upload", async () => {
    const list = await openLibrary(PRIYA);

    expect(within(list).getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual(["Desk booking policy", "Leave policy"]);
    expect(screen.queryByRole("button", { name: "Upload policy" })).toBeNull();
    expect(screen.queryByLabelText("Show")).toBeNull();
    const [query] = listQueries();
    expect(query?.getAll("include")).toEqual([]);
    expect(query?.get("limit")).toBe("100");
  });

  it("starts managers with the drafts listed, so an upload waiting to be published shows", async () => {
    const waiting = documentCardSource({ current: null, listed: false, draft: draftSummarySource({ ingest_status: "indexed" }) });
    api.on("GET", /^\/knowledge\/documents(\?.*)?$/, () => Response.json(page([waiting])));
    await openLibrary(MEERA);

    expect(listQueries()[0]?.getAll("include")).toEqual(["drafts"]);
    expect(screen.getByTestId("draft-badge").textContent).toBe("Draft v2: Ready to publish");
    expect((screen.getByLabelText("Show") as HTMLSelectElement).value).toBe("drafts");
  });

  it("reads every page of a long library", async () => {
    api.on("GET", /^\/knowledge\/documents(\?.*)?$/, (request) =>
      Response.json(new URL(request.url).searchParams.get("cursor") === "page-2" ? page([LEAVE]) : page([DESK], "page-2")),
    );
    const list = await openLibrary(PRIYA);

    await waitFor(() => expect(within(list).getAllByTestId("policy-tile")).toHaveLength(2));
    expect(listQueries().map((query) => query.get("cursor"))).toEqual([null, "page-2"]);
  });

  it("asks again once typing in the title box rests, and by category at once", async () => {
    await openLibrary(PRIYA);

    fireEvent.change(screen.getByLabelText("Find a policy"), { target: { value: "des" } });
    fireEvent.change(screen.getByLabelText("Find a policy"), { target: { value: "desk" } });
    expect(listQueries()).toHaveLength(1);
    await waitFor(() => expect(listQueries().at(-1)?.get("q")).toBe("desk"));
    expect(listQueries().filter((query) => query.get("q") === "des")).toHaveLength(0);

    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "leave" } });
    await waitFor(() => expect(listQueries().at(-1)?.get("category")).toBe("leave"));
  });

  it("says when no policy matches, and when none is shared yet", async () => {
    api.on("GET", /^\/knowledge\/documents(\?.*)?$/, () => Response.json(page([])));
    await act(async () => {
      render(<Library />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), PRIYA) });
    });

    expect((await screen.findByTestId("library-empty")).textContent).toContain("No policies are shared with you yet");
    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "leave" } });
    await waitFor(() => expect(screen.getByTestId("library-empty").textContent).toBe("No policies match these filters."));
  });

  it("opens the upload drawer for managers, and gives focus back to the button when it closes", async () => {
    await openLibrary(MEERA);

    const upload = screen.getByRole("button", { name: "Upload policy" });
    expect(upload.getAttribute("aria-haspopup")).toBe("dialog");
    upload.focus();
    fireEvent.click(upload);
    const drawer = await screen.findByRole("dialog", { name: "Upload a policy" });
    expect(within(drawer).getByLabelText("File")).toBeTruthy();
    expect(within(drawer).getByLabelText("Title")).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(upload));
  });

  it("asks about every policy from the library", async () => {
    await openLibrary(PRIYA);

    fireEvent.click(screen.getByRole("button", { name: "Ask policies" }));
    const drawer = await screen.findByRole("dialog", { name: "Ask policies" });
    expect(within(drawer).getByTestId("ask-panel").textContent).toBe("every policy");
  });
});
