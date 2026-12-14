import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import UploadDrawer from "@/components/knowledge/upload/upload-drawer";
import { toDocumentView, toVersionView } from "@/lib/knowledge/mappers";
import { ProblemError } from "@/lib/problem";

import { DOCUMENT_ID, DRAFT_ID, documentSource, draftSummarySource, knowledgeViewer, versionSource, versionSummarySource } from "../../support/knowledge";
import { fakeApi, pageWrapper, testQueryClient, withClock, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
vi.mock("next/navigation", () => ({ usePathname: () => "/app/knowledge", useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }) }));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
// The drawer is tested for what it checks and hands over; the multipart body itself is tested in forms.test.ts.
const uploads = vi.hoisted(() => ({ create: vi.fn(), version: vi.fn() }));
vi.mock("@/lib/knowledge/mutations", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useCreateDocument: () => uploads.create,
  useUploadVersion: () => uploads.version,
}));

const TODAY = "2026-10-26";
const MEERA = knowledgeViewer("hr", "Meera Iyer");

/** The new policy's first version, as the API answers the upload: a draft waiting to be read. */
const QUEUED = draftSummarySource({ number: 1, effective_from: TODAY, ingest_status: "queued", chunk_count: 0, embedded_count: 0 });
const CREATED = documentSource({ current: null, listed: false, draft: QUEUED, versions: [QUEUED] });
/** The same version once read. */
const READ = versionSource({ ...QUEUED, ingest_status: "indexed", chunk_count: 4, embedded_count: 4, published_by: null, version: 3 });

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  api.on("GET", /^\/departments$/, () => Response.json([{ id: "dept-eng", name: "Engineering", hue: 210 }]));
  api.on("GET", /^\/locations$/, () => Response.json([{ id: "loc-pune", name: "Pune Office", city: "Pune" }]));
  uploads.create.mockReset().mockResolvedValue(toDocumentView(CREATED));
  uploads.version.mockReset();
});

function refusal(status: number, slug: string): ProblemError {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status, detail: "The API refused this in a test." });
}

function markdown(name: string, text = "# Desk booking policy\n\nBook a desk up to 14 days ahead.\n"): File {
  return new File([text], name, { type: "text/markdown" });
}

async function openDrawer(target: Parameters<typeof UploadDrawer>[0]["target"] = { kind: "document" }, onClose = vi.fn()) {
  await act(async () => {
    render(<UploadDrawer target={target} today={TODAY} onClose={onClose} />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), MEERA) });
  });
  return screen.getByRole("dialog");
}

function chooseFile(drawer: HTMLElement, file: File) {
  fireEvent.change(within(drawer).getByLabelText("File"), { target: { files: [file] } });
}

describe("uploading a policy", () => {
  it("checks the form before anything is sent", async () => {
    const drawer = await openDrawer();
    expect(within(drawer).getByRole("heading", { name: "Upload a policy" })).toBeTruthy();

    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    const file = within(drawer).getByLabelText("File");
    await waitFor(() => expect(file.getAttribute("aria-invalid")).toBe("true"));
    expect(drawer.textContent).toContain("Choose the file to upload.");
    expect(uploads.create).not.toHaveBeenCalled();

    chooseFile(drawer, markdown("desk.xlsx"));
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(drawer.textContent).toContain("Choose a PDF, a Word (.docx), a Markdown (.md) or a text (.txt) file."));
    expect(uploads.create).not.toHaveBeenCalled();
  });

  it("names the policy after its file, sends it once, plays the reading, and publishes without asking again", async () => {
    let published = false;
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () =>
      Response.json(published ? { ...READ, status: "published", in_force: true, version: 4 } : READ),
    );
    api.on("POST", new RegExp(`^/knowledge/versions/${DRAFT_ID}/publish$`), () => {
      published = true;
      return Response.json({ ...READ, status: "published", in_force: true, version: 4 });
    });
    const drawer = await openDrawer();

    chooseFile(drawer, markdown("desk-booking-policy.md"));
    expect((within(drawer).getByLabelText("Title") as HTMLInputElement).value).toBe("Desk booking policy");
    fireEvent.change(within(drawer).getByLabelText("Category"), { target: { value: "office" } });
    expect((within(drawer).getByLabelText("In force from") as HTMLInputElement).value).toBe(TODAY);
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    const pipeline = await within(drawer).findByTestId("pipeline");
    await waitFor(() => expect(pipeline.getAttribute("data-status")).toBe("indexed"));

    expect(uploads.create).toHaveBeenCalledTimes(1);
    const [fields, file] = uploads.create.mock.calls[0] as [Record<string, unknown>, File];
    expect(fields).toEqual({
      title: "Desk booking policy",
      category: "office",
      audience_roles: [],
      audience_department_ids: [],
      audience_location_ids: [],
      effective_from: TODAY,
      change_note: null,
      owner_id: null,
    });
    expect(file.name).toBe("desk-booking-policy.md");

    expect(within(drawer).getByRole("link", { name: "Open the document" }).getAttribute("href")).toBe(`/app/knowledge/${DOCUMENT_ID}?version=${DRAFT_ID}`);
    expect(drawer.textContent).toContain("Publishing puts it in force from 26 October 2026");
    fireEvent.click(within(drawer).getByRole("button", { name: "Publish" }));

    const note = await within(drawer).findByTestId("published-note");
    expect(note.textContent).toContain("In force");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(within(drawer).queryByRole("button", { name: "Publish" })).toBeNull();
    const [publish] = api.sent("POST", /\/publish$/);
    expect(publish?.headers.get("If-Match")).toBe('"3"');
  });

  it("puts the API's refusal of the file on the file field", async () => {
    uploads.create.mockRejectedValue(refusal(415, "unsupported-media-type"));
    const drawer = await openDrawer();

    chooseFile(drawer, markdown("desk-booking-policy.md"));
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    await waitFor(() => expect(within(drawer).getByLabelText("File").getAttribute("aria-invalid")).toBe("true"));
    expect(drawer.textContent).toContain("Choose a PDF, a Word (.docx), a Markdown (.md) or a text (.txt) file, without a password.");
    expect(within(drawer).queryByTestId("pipeline")).toBeNull();
  });

  it("offers to discard a file that could not be read", async () => {
    const failed = versionSource({ ...QUEUED, ingest_status: "failed", ingest_error: "The PDF has no text layer.", ingest_counts: {}, published_by: null });
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => Response.json(failed));
    api.on("DELETE", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => new Response(null, { status: 204 }));
    const drawer = await openDrawer();

    chooseFile(drawer, markdown("desk-booking-policy.md"));
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    const discard = await within(drawer).findByRole("button", { name: "Discard and choose another file" }, { timeout: 3000 });
    expect(within(drawer).queryByRole("button", { name: "Publish" })).toBeNull();
    fireEvent.click(discard);

    // Back to the form, for another file.
    expect(await within(drawer).findByLabelText("File")).toBeTruthy();
    expect(api.sent("DELETE", /\/versions\//)).toHaveLength(1);
  });
});

describe("uploading a new version", () => {
  const POLICY = toDocumentView(documentSource({ current: versionSummarySource({ effective_from: "2026-04-01" }) }));

  it("asks for a date on or after today, and says publishing schedules a later one", async () => {
    const next = versionSource({ ...draftSummarySource({ ingest_status: "indexed" }), published_by: null, version: 2 });
    uploads.version.mockResolvedValue(toVersionView(next));
    api.on("GET", new RegExp(`^/knowledge/versions/${DRAFT_ID}$`), () => Response.json(next));
    const drawer = await openDrawer({ kind: "version", document: POLICY });
    expect(within(drawer).getByRole("heading", { name: "Upload a new version" })).toBeTruthy();

    chooseFile(drawer, markdown("desk-booking-policy-v2.md"));
    fireEvent.change(within(drawer).getByLabelText("In force from"), { target: { value: "2026-10-01" } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(within(drawer).getByLabelText("In force from").getAttribute("aria-invalid")).toBe("true"));
    expect(uploads.version).not.toHaveBeenCalled();

    fireEvent.change(within(drawer).getByLabelText("In force from"), { target: { value: "2026-11-01" } });
    fireEvent.change(within(drawer).getByLabelText("What changed (optional)"), { target: { value: "Desks can be booked three weeks ahead." } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    await waitFor(() => expect(within(drawer).getByTestId("pipeline").getAttribute("data-status")).toBe("indexed"));
    const [fields] = uploads.version.mock.calls[0] as [Record<string, unknown>, File];
    expect(fields).toEqual({ effective_from: "2026-11-01", change_note: "Desks can be booked three weeks ahead.", title: null });
    expect(drawer.textContent).toContain("Publishing schedules it");
  });

  it("says when the file is the latest version already", async () => {
    uploads.version.mockRejectedValue(refusal(409, "version-unchanged"));
    const drawer = await openDrawer({ kind: "version", document: POLICY });

    chooseFile(drawer, markdown("desk-booking-policy.md"));
    fireEvent.click(within(drawer).getByRole("button", { name: "Upload" }));

    await waitFor(() => expect(drawer.textContent).toContain("This is the same file as the latest version. Choose the updated file."));
  });
});
