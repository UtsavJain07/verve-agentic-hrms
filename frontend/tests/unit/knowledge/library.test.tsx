import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DocumentTile } from "@/components/knowledge/library/document-tile";
import { LibraryEmpty } from "@/components/knowledge/library/library-empty";
import { LibraryFilters, NO_LIBRARY_FILTERS, isFiltered, startingFilters } from "@/components/knowledge/library/library-filters";
import { VersionChips } from "@/components/knowledge/viewer/version-chips";
import { toDocumentCardView, toVersionSummaryView } from "@/lib/knowledge/mappers";

import { DOCUMENT_ID, documentCardSource, draftSummarySource, versionSummarySource } from "../../support/knowledge";

const TODAY = "2026-10-26";

const current = versionSummarySource({ id: "v2", number: 2, effective_from: "2026-04-01", chunk_count: 14 });
const next = versionSummarySource({ id: "v3", number: 3, effective_from: "2026-11-01", in_force: false, scheduled: true });
const reading = draftSummarySource({ id: "v4", number: 4, effective_from: "2027-01-01" });

describe("a policy's tile", () => {
  it("names the version in force, its passages, and the one scheduled to follow", () => {
    const policy = toDocumentCardView(documentCardSource({ current, scheduled: next }));
    render(<DocumentTile document={policy} today={TODAY} />);
    const tile = screen.getByTestId("policy-tile");
    expect(within(tile).getByRole("heading", { level: 2 }).textContent).toBe("Desk booking policy");
    expect(within(tile).getByRole("link").getAttribute("href")).toBe(`/app/knowledge/${DOCUMENT_ID}`);
    expect(screen.getByTestId("policy-in-force").textContent).toBe("v2 · in force since 1 April 2026");
    expect(within(tile).getByText("14 passages")).toBeTruthy();
    expect(screen.getByTestId("scheduled-badge").textContent).toBe("Scheduled: v3 from 1 November");
    expect(within(tile).queryByRole("list", { name: "Who may read it" })).toBeNull();
  });

  it("carries a locked badge per limit on who may read it", () => {
    const policy = toDocumentCardView(
      documentCardSource({ audience: { roles: ["manager"], departments: [{ id: "dept-eng", name: "Engineering" }], locations: [{ id: "loc-pune", name: "Pune Office" }] } }),
    );
    render(<DocumentTile document={policy} today={TODAY} />);
    const badges = screen.getByRole("list", { name: "Who may read it" });
    expect(within(badges).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["Managers only", "Engineering", "Pune Office"]);
  });

  it("shows managers where a draft's reading stands", () => {
    render(<DocumentTile document={toDocumentCardView(documentCardSource({ draft: reading }))} today={TODAY} />);
    expect(screen.getByTestId("draft-badge").textContent).toBe("Draft v4: Reading…");
  });

  it("says a policy with only a draft is not published yet, and an archived one is no longer in force", () => {
    const onlyDraft = documentCardSource({ current: null, listed: false, draft: { ...reading, ingest_status: "indexed" } });
    const { unmount } = render(<DocumentTile document={toDocumentCardView(onlyDraft)} today={TODAY} />);
    expect(screen.getByTestId("policy-in-force").textContent).toBe("Not published yet");
    expect(screen.getByTestId("draft-badge").textContent).toBe("Draft v4: Ready to publish");
    unmount();
    const archived = documentCardSource({ current: null, listed: false, archived_at: "2026-10-01T00:00:00Z" });
    render(<DocumentTile document={toDocumentCardView(archived)} today={TODAY} />);
    expect(screen.getByTestId("policy-in-force").textContent).toBe("No longer in force");
    expect(screen.getByText("Archived")).toBeTruthy();
  });
});

describe("the library's filters", () => {
  it("narrow by title and category, and let managers list drafts or archived policies", () => {
    const onChange = vi.fn();
    const { rerender } = render(<LibraryFilters value={NO_LIBRARY_FILTERS} onChange={onChange} manages={false} />);
    expect(screen.queryByLabelText("Show")).toBeNull();
    fireEvent.change(screen.getByLabelText("Find a policy"), { target: { value: "desk" } });
    expect(onChange).toHaveBeenLastCalledWith({ ...NO_LIBRARY_FILTERS, q: "desk" });
    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "office" } });
    expect(onChange).toHaveBeenLastCalledWith({ ...NO_LIBRARY_FILTERS, category: "office" });

    rerender(<LibraryFilters value={startingFilters(true)} onChange={onChange} manages />);
    expect((screen.getByLabelText("Show") as HTMLSelectElement).value).toBe("drafts");
    fireEvent.change(screen.getByLabelText("Show"), { target: { value: "archived" } });
    expect(onChange).toHaveBeenLastCalledWith({ ...NO_LIBRARY_FILTERS, include: "archived" });
  });

  it("count as filtering only when they narrow the list", () => {
    expect(isFiltered(startingFilters(true))).toBe(false);
    expect(isFiltered({ ...NO_LIBRARY_FILTERS, q: "  " })).toBe(false);
    expect(isFiltered({ ...NO_LIBRARY_FILTERS, category: "leave" })).toBe(true);
  });
});

describe("the empty library", () => {
  it("tells readers nothing is shared yet, and offers managers the first upload", () => {
    const { unmount } = render(<LibraryEmpty filtered={false} />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("No policies are shared with you yet");
    expect(screen.queryByRole("button")).toBeNull();
    unmount();

    const onUpload = vi.fn();
    render(<LibraryEmpty filtered={false} onUpload={onUpload} />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Upload the first policy");
    fireEvent.click(screen.getByRole("button", { name: "Upload a policy" }));
    expect(onUpload).toHaveBeenCalledOnce();
  });

  it("blames the filters when they match nothing", () => {
    render(<LibraryEmpty filtered onUpload={vi.fn()} />);
    expect(screen.getByTestId("library-empty").textContent).toBe("No policies match these filters.");
  });
});

describe("the version chips", () => {
  const replaced = versionSummarySource({ id: "v1", number: 1, status: "superseded", effective_from: "2025-04-01", in_force: false });
  const versions = [replaced, current, next, reading].map(toVersionSummaryView);

  it("let readers switch between the version in force and the one scheduled", () => {
    render(<VersionChips documentId={DOCUMENT_ID} versions={versions} shownId="v2" manages={false} />);
    const links = within(screen.getByRole("navigation", { name: "Versions" })).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["v3 · Scheduled· 1 November 2026", "v2 · In force· 1 April 2026"]);
    expect(links[1]?.getAttribute("aria-current")).toBe("page");
    expect(links[0]?.getAttribute("href")).toBe(`/app/knowledge/${DOCUMENT_ID}?version=v3`);
  });

  it("show managers the draft and the replaced versions too", () => {
    render(<VersionChips documentId={DOCUMENT_ID} versions={versions} shownId="v4" manages />);
    const links = within(screen.getByRole("navigation", { name: "Versions" })).getAllByRole("link");
    expect(links.map((link) => link.querySelector("[data-role]")?.getAttribute("data-role"))).toEqual(["draft", "scheduled", "in-force", "superseded"]);
  });
});
