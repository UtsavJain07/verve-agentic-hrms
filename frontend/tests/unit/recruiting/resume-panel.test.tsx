import { QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ResumePanel } from "@/components/recruiting/candidate/resume-panel";
import { versionFromEtag } from "@/lib/recruiting/queries";

import { fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

const RESUME_PATH = /^\/recruiting\/applications\/app-ira-kulkarni\/resume$/;

/** The API's resume, as GET and PUT answer it; its version is only in the ETag. */
function resume(overrides: Record<string, unknown> = {}, version = 3): Response {
  const body = {
    application_id: "app-ira-kulkarni",
    content_type: "application/pdf",
    filename: "ira-kulkarni.pdf",
    pages: 2,
    parse_status: "parsed",
    parsed_at: "2026-12-06T05:31:00Z",
    size_bytes: 188_416,
    text: "Ira Kulkarni\nBackend engineer, payments.\nPune",
    text_truncated: false,
    uploaded_by: { id: "user-meera-iyer", name: "Meera Iyer" },
    ...overrides,
  };
  return Response.json(body, { headers: { ETag: `"${version}"` } });
}

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
});

afterEach(() => {
  vi.useRealTimers();
});

function openPanel(canReplace = false) {
  render(
    <QueryClientProvider client={testQueryClient()}>
      <ResumePanel applicationId="app-ira-kulkarni" canReplace={canReplace} />
    </QueryClientProvider>,
  );
}

describe("the resume tab", () => {
  it("shows the text read out of the resume, wrapped, with a note when it was cut short, and the file to download", async () => {
    api.on("GET", RESUME_PATH, () => resume({ text_truncated: true }));
    openPanel();

    expect((await screen.findByTestId("resume-text")).textContent).toBe("Ira Kulkarni\nBackend engineer, payments.\nPune");
    expect(screen.getByText("The text stops here; the rest is in the file.")).toBeTruthy();
    expect(screen.getByText(/^ira-kulkarni\.pdf · 2 pages · 184 KB, uploaded by Meera Iyer$/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download ira-kulkarni.pdf" }).getAttribute("href")).toBe("/api/proxy/recruiting/applications/app-ira-kulkarni/resume/file");
    expect(screen.queryByText("Replace the resume")).toBeNull();
  });

  it("says why there is no text, in the contract's words", async () => {
    const cases: [string, string][] = [
      ["empty", "No text found: the file may be a scan."],
      ["encrypted", "The file is password-protected."],
      ["unreadable", "The text could not be read."],
      ["timed_out", "The text could not be read."],
    ];
    for (const [status, words] of cases) {
      api.on("GET", RESUME_PATH, () => resume({ parse_status: status, text: null }));
      const { unmount } = render(
        <QueryClientProvider client={testQueryClient()}>
          <ResumePanel applicationId="app-ira-kulkarni" canReplace={false} />
        </QueryClientProvider>,
      );
      expect(await screen.findByText(words)).toBeTruthy();
      expect(screen.getByRole("link", { name: "Download ira-kulkarni.pdf" })).toBeTruthy();
      unmount();
    }
  });

  it("says when there is no resume, and lets HR upload one", async () => {
    api.on("GET", RESUME_PATH, () => problemResponse(404, "not-found"));
    openPanel(true);

    expect(await screen.findByText("No resume yet.")).toBeTruthy();
    expect(screen.getByLabelText("Upload a resume")).toBeTruthy();
  });

  it("asks again every 2 seconds while the text is read, and shows it when it is there", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let reads = 0;
    api.on("GET", RESUME_PATH, () => {
      reads += 1;
      return reads < 3 ? resume({ parse_status: "pending", text: null, parsed_at: null }) : resume();
    });
    openPanel();

    expect(await screen.findByText("Reading the resume…")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });

    expect(await screen.findByTestId("resume-text")).toBeTruthy();
    expect(reads).toBe(3);
  });

  it("stops asking after 30 seconds, and offers to check again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.on("GET", RESUME_PATH, () => resume({ parse_status: "pending", text: null, parsed_at: null }));
    openPanel();
    expect(await screen.findByText("Reading the resume…")).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(await screen.findByText("Reading the resume is taking longer than usual.")).toBeTruthy();
    const asked = api.sent("GET", RESUME_PATH).length;
    expect(asked).toBeGreaterThan(10);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(api.sent("GET", RESUME_PATH)).toHaveLength(asked);

    api.on("GET", RESUME_PATH, () => resume());
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByTestId("resume-text")).toBeTruthy();
  });

  it("replaces the resume against the version it replaces, then reads the new one", async () => {
    api.on("GET", RESUME_PATH, () => resume());
    api.on("PUT", RESUME_PATH, () => resume({ parse_status: "pending", text: null, filename: "ira-kulkarni-2026.pdf" }, 4));
    openPanel(true);
    await screen.findByTestId("resume-text");

    fireEvent.change(screen.getByLabelText("Replace the resume"), { target: { files: [new File(["%PDF-1.7"], "ira-kulkarni-2026.pdf", { type: "application/pdf" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));

    expect(await screen.findByText("Reading the resume…")).toBeTruthy();
    const [request] = api.sent("PUT", RESUME_PATH);
    expect(request?.headers.get("If-Match")).toBe('"3"');
    expect(screen.getByRole("link", { name: "Download ira-kulkarni-2026.pdf" })).toBeTruthy();
  });

  it("checks the file before sending it, and says why the API refused one", async () => {
    api.on("GET", RESUME_PATH, () => resume());
    api.on("PUT", RESUME_PATH, () => problemResponse(413, "file-too-large"));
    openPanel(true);
    await screen.findByTestId("resume-text");
    const input = screen.getByLabelText("Replace the resume");

    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    expect(screen.getByText("Choose a file first.")).toBeTruthy();
    fireEvent.change(input, { target: { files: [new File(["notes"], "notes.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    expect(screen.getByText("Choose a PDF or a Word (.docx) file.")).toBeTruthy();
    expect(api.sent("PUT", RESUME_PATH)).toHaveLength(0);

    fireEvent.change(input, { target: { files: [new File(["%PDF-1.7"], "cv.pdf", { type: "application/pdf" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    expect(await screen.findByText("The file is larger than 5 MB. Choose a smaller one.")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(input));
  });

  it("reads the version from the ETag", () => {
    expect([versionFromEtag('"3"'), versionFromEtag('W/"12"'), versionFromEtag(null), versionFromEtag("abc")]).toEqual([3, 12, null, null]);
  });
});
