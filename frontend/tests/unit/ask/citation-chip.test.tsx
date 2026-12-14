import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CitationChip, HOVER_CLOSE_MS, HOVER_OPEN_MS } from "@/components/knowledge/citations/citation-chip";

import { citationEvent, LEAVE_CHUNK, LEAVE_DOCUMENT, LEAVE_VERSION, resetSeq, sentenceCitation } from "../../support/ask";

resetSeq();
const SOURCE = citationEvent(1);
const CITATION = sentenceCitation(1);
const HREF = `/app/knowledge/${LEAVE_DOCUMENT}?version=${LEAVE_VERSION}&chunk=${LEAVE_CHUNK}&hl=120-168`;

function renderChips() {
  render(
    <p>
      Unused sick leave lapses
      <CitationChip n={1} source={SOURCE} citation={CITATION} snippet={SOURCE.snippet} />
      <CitationChip n={2} source={citationEvent(2)} citation={sentenceCitation(2)} />
    </p>,
  );
  const [first, second] = screen.getAllByTestId("citation-chip");
  if (!first || !second) {
    throw new Error("chips missing");
  }
  return { first, second };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("CitationChip", () => {
  it("is a button named after its source", () => {
    const { first } = renderChips();
    expect(first.tagName).toBe("BUTTON");
    expect(first.getAttribute("aria-label")).toBe("Source 1: Leave policy, version 2");
    expect(first.textContent).toBe("1");
  });

  it("shows its source when keyboard focus reaches it, leaving focus on the chip", async () => {
    const { first } = renderChips();
    act(() => first.focus());
    const popover = await screen.findByTestId("citation-popover");
    expect(popover.textContent).toContain("Leave policy");
    expect(popover.textContent).toContain("v2 · in force from 1 April 2026");
    expect(popover.textContent).toContain("Sick leave › Carry forward");
    expect(screen.getByTestId("citation-quote").textContent).toBe(CITATION.quote);
    expect(document.activeElement).toBe(first);
  });

  it("moves on to the next chip's source when focus moves on", async () => {
    const { first, second } = renderChips();
    act(() => first.focus());
    await screen.findByTestId("citation-popover");
    act(() => second.focus());
    const popover = await screen.findByTestId("citation-popover");
    expect(popover.getAttribute("data-source-n")).toBe("2");
    expect(screen.getAllByTestId("citation-popover")).toHaveLength(1);
  });

  it("takes focus to the passage link on Enter, and gives it back to the chip on Escape", async () => {
    const { first } = renderChips();
    act(() => first.focus());
    await screen.findByTestId("citation-popover");
    // Enter on a button is a click.
    fireEvent.click(first);
    const link = screen.getByRole("link", { name: "Open at passage" });
    expect(link.getAttribute("href")).toBe(HREF);
    expect(document.activeElement).toBe(link);
    fireEvent.keyDown(link, { key: "Escape" });
    expect(screen.queryByTestId("citation-popover")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(first));
  });

  it("opens for use on a click, with focus inside it", async () => {
    const { first } = renderChips();
    fireEvent.click(first);
    const link = await screen.findByRole("link", { name: "Open at passage" });
    await waitFor(() => expect(document.activeElement).toBe(link));
  });

  it("opens on a resting pointer only after a moment, and closes a moment after it leaves", () => {
    vi.useFakeTimers();
    const { first } = renderChips();
    fireEvent.pointerEnter(first, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(HOVER_OPEN_MS - 10));
    expect(screen.queryByTestId("citation-popover")).toBeNull();
    act(() => vi.advanceTimersByTime(10));
    expect(screen.getByTestId("citation-popover")).toBeTruthy();
    fireEvent.pointerLeave(first, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(HOVER_CLOSE_MS - 10));
    expect(screen.getByTestId("citation-popover")).toBeTruthy();
    act(() => vi.advanceTimersByTime(10));
    expect(screen.queryByTestId("citation-popover")).toBeNull();
  });

  it("does not open for a pointer that only passes over it", () => {
    vi.useFakeTimers();
    const { first } = renderChips();
    fireEvent.pointerEnter(first, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(HOVER_OPEN_MS / 2));
    fireEvent.pointerLeave(first, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(HOVER_OPEN_MS * 2));
    expect(screen.queryByTestId("citation-popover")).toBeNull();
  });

  it("shows the source's own start when the sentence quotes nothing", async () => {
    render(<CitationChip n={1} source={SOURCE} citation={undefined} snippet={SOURCE.snippet} />);
    fireEvent.click(screen.getByTestId("citation-chip"));
    expect((await screen.findByTestId("citation-quote")).textContent).toBe(SOURCE.snippet);
    expect(screen.getByRole("link", { name: "Open at passage" }).getAttribute("href")).toBe(`/app/knowledge/${LEAVE_DOCUMENT}?version=${LEAVE_VERSION}&chunk=${LEAVE_CHUNK}`);
  });
});
