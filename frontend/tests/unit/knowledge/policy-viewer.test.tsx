import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import AskDrawer from "@/components/knowledge/library/ask-drawer";
import { PolicyViewer } from "@/components/knowledge/viewer/policy-viewer";
import type { DocumentVersion } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

import {
  DOCUMENT_ID,
  DESK_POLICY,
  DRAFT_ID,
  VERSION_ID,
  chunkId,
  contentSource,
  deskChunks,
  documentSource,
  draftSummarySource,
  knowledgeViewer,
  versionSource,
  versionSummarySource,
} from "../../support/knowledge";
import { fakeApi, pageWrapper, problemResponse, testQueryClient, withClock, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
const address = vi.hoisted(() => ({ path: "/app/knowledge/0b7c4e2a-5f1d-4c3b-9a8e-1d2c3b4a5f60", search: "" }));
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "0b7c4e2a-5f1d-4c3b-9a8e-1d2c3b4a5f60" }),
  usePathname: () => address.path,
  useSearchParams: () => new URLSearchParams(address.search),
  useRouter: () => router,
}));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
// The conversation itself is tested with the ask page; here only where it opens matters.
vi.mock("@/components/knowledge/ask/ask-panel", () => ({
  AskPanel: ({ documentId }: { documentId?: string }) => <p data-testid="ask-panel">{documentId ?? "every policy"}</p>,
}));

const TODAY = "2026-10-26";
const CONTENT = contentSource(DESK_POLICY);
const PRIYA = knowledgeViewer("employee", "Priya Nair");
const MEERA = knowledgeViewer("hr", "Meera Iyer");

/** v2, a draft read to the end and waiting to be published on 1 November. */
const DRAFT_SUMMARY = draftSummarySource({ ingest_status: "indexed", embedded_count: 4 });
const DRAFT: DocumentVersion = versionSource({ ...DRAFT_SUMMARY, version: 4, published_by: null, change_note: "Desks can be booked three weeks ahead." });

let api: FakeApi;

beforeAll(() => {
  // jsdom lays nothing out, so it has no scrolling to do.
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  address.path = `/app/knowledge/${DOCUMENT_ID}`;
  address.search = "";
  router.replace.mockReset();
  api.on("GET", new RegExp(`^/knowledge/documents/${DOCUMENT_ID}$`), () => Response.json(documentSource()));
  api.on("GET", new RegExp(`^/knowledge/versions/${VERSION_ID}$`), () => Response.json(versionSource()));
  api.on("GET", /^\/knowledge\/versions\/[0-9a-f-]+\/content$/, () => Response.json(CONTENT));
  api.on("GET", /^\/knowledge\/versions\/[0-9a-f-]+\/chunks$/, () => Response.json(deskChunks(CONTENT.text)));
});

async function openPolicy(viewer: Viewer = PRIYA) {
  let view: Pick<ReturnType<typeof render>, "rerender"> | undefined;
  await act(async () => {
    view = render(<PolicyViewer />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), viewer) });
  });
  await screen.findByTestId("document-body");
  return view as Pick<ReturnType<typeof render>, "rerender">;
}

/** The span of `words` in the policy's text, as a link's `hl` names it (the text is ASCII, so characters and code points agree). */
function spanOf(words: string): string {
  const start = CONTENT.text.indexOf(words);
  return `${start}-${start + words.length}`;
}

function citedRegion(): HTMLElement {
  return screen.getByRole("region", { name: "Cited passage" });
}

describe("a policy's page", () => {
  it("opens at the version in force, its title the page's heading, with what a reader may do", async () => {
    await openPolicy();

    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Desk booking policy");
    expect(within(screen.getByTestId("document-body")).getByRole("table")).toBeTruthy();
    const download = screen.getByRole("link", { name: "Download original" });
    expect(download.getAttribute("href")).toBe(`/api/proxy/knowledge/versions/${VERSION_ID}/file`);
    expect(download.getAttribute("download")).toBe("desk-booking-policy.md");
    expect(screen.getByRole("button", { name: "Ask about this document" })).toBeTruthy();
    for (const action of ["Upload a new version", "Publish", "Discard draft", "Archive"]) {
      expect(screen.queryByRole("button", { name: action })).toBeNull();
    }
    // Passages are only asked for when they are shown, or a link needs one.
    expect(api.sent("GET", /\/chunks$/)).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Cited passage" })).toBeNull();
  });

  it("marks, focuses and announces the sentence an answer's link cites", async () => {
    const sentence = "Cancel a booking you no longer need by 10:00 on the day.";
    address.search = `version=${VERSION_ID}&chunk=${chunkId(1)}&hl=${spanOf(sentence)}`;
    await openPolicy();

    await waitFor(() => expect(document.activeElement).toBe(citedRegion()));
    expect(citedRegion().textContent).toContain("Cancel a booking");
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    expect(screen.getByTestId("cited-announcement").textContent).toBe(`Cited passage: ${sentence}`);
    // The span is in the link, so no passage has to be looked up.
    expect(api.sent("GET", /\/chunks$/)).toHaveLength(0);
  });

  it("finds a passage named without a span among the version's passages", async () => {
    address.search = `version=${VERSION_ID}&chunk=${chunkId(2)}`;
    await openPolicy();

    await waitFor(() => expect(document.activeElement).toBe(citedRegion()));
    expect(api.sent("GET", /\/chunks$/)).toHaveLength(1);
    expect(screen.getByTestId("cited-announcement").textContent).toMatch(/^Cited passage: ## Desk zones/);
    // The overlay stays off: the passages were only needed to find the span.
    expect(screen.getByTestId("document-body").getAttribute("data-overlay")).toBe("false");
  });

  it("ignores a span that does not fit the text", async () => {
    address.search = `version=${VERSION_ID}&chunk=${chunkId(1)}&hl=90000-90010`;
    await openPolicy();

    expect(screen.queryByRole("region", { name: "Cited passage" })).toBeNull();
    expect(screen.getByTestId("cited-announcement").textContent).toBe("");
  });

  it("falls back to the version in force, with a note, when a link names a version the reader cannot see", async () => {
    address.search = `version=6a1f0c9e-2b3d-4e5f-8a7b-000000000000&chunk=${chunkId(1)}&hl=${spanOf("Cancel a booking")}`;
    await openPolicy();

    expect(screen.getByTestId("version-missing").textContent).toContain("shows version 1 instead");
    // The span was counted in another version's text, so nothing is marked.
    expect(screen.queryByRole("region", { name: "Cited passage" })).toBeNull();
  });

  it("lays the passages over the text on request", async () => {
    await openPolicy();

    const toggle = screen.getByRole("button", { name: "See it the way search sees it" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(screen.getAllByTestId("passage-tile")).toHaveLength(4));
    expect(screen.getByTestId("document-body").getAttribute("data-overlay")).toBe("true");
    expect(screen.getByTestId("overlay-key").textContent).toMatch(/^4 passages/);
  });

  it("shows a draft still being read as the pipeline, not as text", async () => {
    const reading = draftSummarySource();
    api.on("GET", new RegExp(`^/knowledge/documents/${DOCUMENT_ID}$`), () =>
      Response.json(documentSource({ current: null, listed: false, draft: reading, versions: [reading] })),
    );
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () =>
      Response.json(versionSource({ ...reading, ingest_counts: { blocks: 9, chunks: 4, embedded: 1 }, published_by: null })),
    );
    await act(async () => {
      render(<PolicyViewer />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), MEERA) });
    });

    const pipeline = await screen.findByTestId("pipeline");
    expect(pipeline.getAttribute("data-status")).toBe("embedding");
    expect(screen.getByRole("list", { name: "Reading version 2" })).toBeTruthy();
    expect(screen.queryByTestId("document-body")).toBeNull();
    // A draft still being read can be neither published nor discarded yet.
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Discard draft" })).toBeNull();
  });
});

describe("a policy's page for the people who manage policies", () => {
  beforeEach(() => {
    api.on("GET", new RegExp(`^/knowledge/documents/${DOCUMENT_ID}$`), () =>
      Response.json(documentSource({ draft: DRAFT_SUMMARY, versions: [versionSummarySource(), DRAFT_SUMMARY] })),
    );
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => Response.json(DRAFT));
  });

  it("publishes a draft after asking, naming the version it publishes", async () => {
    let published = false;
    api.on("POST", new RegExp(`^/knowledge/versions/${DRAFT_ID}/publish$`), () => {
      published = true;
      return Response.json({ ...DRAFT, status: "published", scheduled: true, version: 5 });
    });
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => Response.json(published ? { ...DRAFT, status: "published", scheduled: true, version: 5 } : DRAFT));
    address.search = `version=${DRAFT_ID}`;
    await openPolicy(MEERA);

    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Desk booking policy");
    expect(screen.getByText("Desks can be booked three weeks ahead.")).toBeTruthy();
    // A draft waits on a policy, so no second one can be started.
    expect(screen.queryByRole("button", { name: "Upload a new version" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    const confirm = screen.getByRole("alertdialog", { name: "Publish version 2 of Desk booking policy?" });
    expect(confirm.textContent).toContain("takes effect on 1 November 2026");
    expect(api.sent("POST", /\/publish$/)).toHaveLength(0);
    fireEvent.click(within(confirm).getByRole("button", { name: "Publish" }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    const [request] = api.sent("POST", /\/publish$/);
    expect(request?.headers.get("If-Match")).toBe('"4"');
    await waitFor(() => expect(screen.queryByRole("button", { name: "Publish" })).toBeNull());
    expect(screen.getByTestId("viewer-header").querySelector('[data-role="scheduled"]')).toBeTruthy();
  });

  it("discards a draft after asking, and goes back to the version in force", async () => {
    api.on("DELETE", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => new Response(null, { status: 204 }));
    address.search = `version=${DRAFT_ID}`;
    await openPolicy(MEERA);

    fireEvent.click(screen.getByRole("button", { name: "Discard draft" }));
    const confirm = screen.getByRole("alertdialog", { name: "Discard the draft of Desk booking policy?" });
    expect(confirm.textContent).toContain("The versions already published stay as they are.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Discard draft" }));

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith(`/app/knowledge/${DOCUMENT_ID}`));
    expect(api.sent("DELETE", /\/versions\//)).toHaveLength(1);
  });

  it("explains why a policy with a waiting draft cannot be archived yet", async () => {
    api.on("POST", new RegExp(`^/knowledge/documents/${DOCUMENT_ID}/archive$`), () => problemResponse(409, "draft-exists"));
    await openPolicy(MEERA);

    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    const confirm = screen.getByRole("alertdialog", { name: "Archive Desk booking policy?" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Archive" }));

    await waitFor(() => expect(within(confirm).getByRole("alert").textContent).toContain("A draft is already waiting"));
    const [request] = api.sent("POST", /\/archive$/);
    expect(request?.headers.get("If-Match")).toBe('"3"');
    // The question stays open, so the person can keep the policy as it is.
    expect(within(confirm).getByRole("button", { name: "Keep it" })).toBeTruthy();
  });
});

describe("asking about a policy", () => {
  it("opens beside the policy, and closes when a source's link opens a passage, leaving focus on it", async () => {
    const view = await openPolicy();

    const ask = screen.getByRole("button", { name: "Ask about this document" });
    ask.focus();
    fireEvent.click(ask);
    const drawer = await screen.findByRole("dialog", { name: "Ask about this policy" });
    expect(within(drawer).getByTestId("ask-panel").textContent).toBe(DOCUMENT_ID);

    // A source's link in the answer leads to a passage of this same policy.
    address.search = `version=${VERSION_ID}&chunk=${chunkId(1)}&hl=${spanOf("Cancel a booking you no longer need")}`;
    view.rerender(<PolicyViewer />);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(citedRegion()));
  });

  it("gives focus back to its button when it closes any other way", async () => {
    await openPolicy();

    const ask = screen.getByRole("button", { name: "Ask about this document" });
    ask.focus();
    fireEvent.click(ask);
    const drawer = await screen.findByRole("dialog", { name: "Ask about this policy" });
    fireEvent.click(within(drawer).getAllByRole("button", { name: "Close" })[0] as HTMLElement);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(ask));
  });

  it("closes when the address changes, and only then", async () => {
    const onClose = vi.fn();
    const view = render(<AskDrawer onClose={onClose} />);
    expect(screen.getByRole("dialog", { name: "Ask policies" })).toBeTruthy();
    expect(screen.getByTestId("ask-panel").textContent).toBe("every policy");

    view.rerender(<AskDrawer onClose={onClose} />);
    expect(onClose).not.toHaveBeenCalled();

    address.path = `/app/knowledge/${DOCUMENT_ID}`;
    address.search = `version=${VERSION_ID}`;
    view.rerender(<AskDrawer onClose={onClose} />);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
