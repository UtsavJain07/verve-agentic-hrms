import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DocumentBody } from "@/components/knowledge/viewer/document-body";
import { toChunkViews, toContentView } from "@/lib/knowledge/mappers";

import { contentSource, DESK_POLICY, deskChunks } from "../../support/knowledge";

const content = toContentView(contentSource(DESK_POLICY));
const chunks = toChunkViews(deskChunks(content.text), content.text);

describe("the document body", () => {
  it("lays out headings, a list and a table from the blocks, without the file's marks", () => {
    render(<DocumentBody content={content} chunks={null} highlight={null} />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Desk booking policy");
    expect(screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Booking a desk", "Desk zones"]);
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Book a desk up to 14 days ahead.",
      "Cancel a booking you no longer need by 10:00 on the day.",
    ]);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Zone", "Floor", "Desks"]);
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    const body = screen.getByTestId("document-body");
    expect(body.textContent).not.toContain("#");
    expect(body.textContent).not.toContain("---");
    expect(screen.queryAllByTestId("passage-tile")).toEqual([]);
  });

  it("tints each passage, numbers it where it starts, and hatches the sentence two passages share", () => {
    const { container } = render(<DocumentBody content={content} chunks={chunks} highlight={null} />);
    expect(screen.getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual(["Passage 1", "Passage 2", "Passage 3", "Passage 4"]);
    // The shared sentence is where the second passage starts, so its number sits at the front.
    const shared = container.querySelector<HTMLElement>('[data-chunks="0 1"]');
    expect(shared && within(shared).getByRole("button").getAttribute("aria-label")).toBe("Passage 2");
    expect(shared?.textContent).toBe("2It applies to everyone who works from an office.");
    const repeated = Array.from(container.querySelectorAll("[data-repeats]")).map((piece) => piece.textContent);
    expect(repeated).toEqual(["Zone", "Floor", "Desks"]);
    expect(screen.getByTestId("document-body").getAttribute("data-overlay")).toBe("true");
  });

  it("shows a passage's card when its number takes focus, and hides it on Escape", () => {
    render(<DocumentBody content={content} chunks={chunks} highlight={null} />);
    const second = screen.getByRole("button", { name: "Passage 2" });
    fireEvent.focus(second);
    const card = screen.getByRole("tooltip");
    expect(second.getAttribute("aria-describedby")).toBe(card.id);
    expect(card.textContent).toContain("Passage 2 of 4");
    expect(card.textContent).toContain("Desk booking policy (v1, effective 1 April 2026)");
    expect(card.textContent).toContain("120 tokens · page 1");
    expect(card.textContent).toContain("Starts with the last sentence of passage 1");
    fireEvent.keyDown(second, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("says when a passage repeats the table's header row, or has no vector yet", () => {
    const unembedded = chunks.map((chunk) => (chunk.ordinal === 3 ? { ...chunk, embedded: false } : chunk));
    render(<DocumentBody content={content} chunks={unembedded} highlight={null} />);
    fireEvent.focus(screen.getByRole("button", { name: "Passage 4" }));
    const card = screen.getByRole("tooltip");
    expect(card.textContent).toContain("header row again");
    expect(card.textContent).toContain("No vector yet");
  });

  it("shows the card for the passage under the pointer", () => {
    const { container } = render(<DocumentBody content={content} chunks={chunks} highlight={null} />);
    const piece = container.querySelector('[data-chunks="2"]');
    expect(piece).not.toBeNull();
    fireEvent.mouseOver(piece as Element);
    expect(screen.getByRole("tooltip").textContent).toContain("Passage 3 of 4");
    fireEvent.mouseLeave(screen.getByTestId("document-body"));
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("marks the cited span as the Cited passage region, with or without the passages", () => {
    const sentence = "Cancel a booking you no longer need by 10:00 on the day.";
    const start = content.text.indexOf(sentence);
    for (const shown of [null, chunks]) {
      const { unmount } = render(<DocumentBody content={content} chunks={shown} highlight={{ start, end: start + sentence.length }} citedId="cited" />);
      const region = screen.getByRole("region", { name: "Cited passage" });
      expect(region.id).toBe("cited");
      expect(region.getAttribute("tabindex")).toBe("-1");
      expect(region.textContent).toBe(sentence);
      unmount();
    }
  });
});
