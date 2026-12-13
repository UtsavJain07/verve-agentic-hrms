import { useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PipelineBoard } from "@/components/recruiting/pipeline/pipeline-board";
import { toPipelineView } from "@/lib/recruiting/mappers";
import { moveOnPipeline } from "@/lib/recruiting/pipeline";
import type { CandidateCard, MoveChoice, PipelineView, Stage } from "@/lib/recruiting/types";

import { setMediaQuery } from "../../support/media";
import { TODAY, cardSource, movesFor, pipelineSource } from "../../support/recruiting";
import { dragTo } from "../../support/talent";

vi.mock("motion/react", async () => (await import("../../support/recruiting")).motionMock);

const WIDE = "(min-width: 768px)";

const board = toPipelineView(
  pipelineSource([
    cardSource("Ira Kulkarni", "applied", { stage_entered_at: "2026-12-08T05:30:00Z" }),
    cardSource("Neel Bhatt", "applied", { stage_entered_at: "2026-12-04T05:30:00Z", source: "referral" }),
    cardSource("Tara Joshi", "interview", { next_interview_at: "2026-12-12T09:30:00Z", scorecards: 2 }),
    cardSource("Kiran Dutta", "offer", { offer_status: "accepted", allowed_moves: movesFor("offer", "hr", { offerAccepted: true }) }),
    cardSource("Rhea Fernandes", "rejected", { allowed_moves: movesFor("rejected", "hr", { closedFrom: "screening" }) }),
    cardSource("Omar Siddiqui", "withdrawn", { allowed_moves: movesFor("withdrawn", "hr", { closedFrom: "applied" }) }),
  ]),
);

/** The same board as the job's hiring manager sees it: they may not move anyone into or out of Offer. */
const managersBoard = toPipelineView(
  pipelineSource([
    cardSource("Tara Joshi", "interview", { allowed_moves: movesFor("interview", "manager") }),
    cardSource("Kiran Dutta", "offer", { allowed_moves: movesFor("offer", "manager") }),
  ]),
);

interface PageProps {
  initial?: PipelineView;
  viewerIsHr?: boolean;
  onMove?: (card: CandidateCard, choice: MoveChoice) => void;
  onHire?: (card: CandidateCard) => void;
  onOpen?: (card: CandidateCard) => void;
}

/** The board as its page holds it: a move changes it at once. */
function Page({ initial = board, viewerIsHr = true, onMove = vi.fn(), onHire = vi.fn(), onOpen = vi.fn() }: PageProps) {
  const [current, setCurrent] = useState(initial);
  return (
    <PipelineBoard
      pipeline={current}
      day={TODAY}
      viewerIsHr={viewerIsHr}
      onMove={(card, choice) => {
        onMove(card, choice);
        setCurrent((previous) => moveOnPipeline(previous, card.id, choice.to, "2026-12-10T06:30:00Z"));
      }}
      onHire={onHire}
      onOpen={onOpen}
    />
  );
}

function column(stage: Stage): HTMLElement {
  const found = screen.getAllByTestId("pipeline-column").find((section) => section.dataset.stage === stage);
  if (!found) {
    throw new Error(`No ${stage} column`);
  }
  return found;
}

const NAMES = new Map([...board.cards, ...managersBoard.cards].map((found) => [found.id, found.name]));

/** Who is on a column's cards, top to bottom. */
function namesIn(stage: Stage): string[] {
  return within(column(stage))
    .queryAllByTestId("pipeline-card")
    .map((found) => NAMES.get(found.dataset.applicationId ?? "") ?? "");
}

/** The card itself (what is dragged), found by its button. */
function card(name: string): HTMLElement {
  const found = screen.getByRole("button", { name }).closest<HTMLElement>("[data-testid='pipeline-card']");
  if (!found) {
    throw new Error(`No card for ${name}`);
  }
  return found;
}

function announcement(): string {
  return screen.getByTestId("pipeline-announcement").textContent ?? "";
}

/** Gives the columns boxes side by side, 220 wide and 600 tall (jsdom lays nothing out). */
function layOutColumns() {
  screen.getAllByTestId("pipeline-column").forEach((section, index) => {
    const left = index * 240;
    section.getBoundingClientRect = () => ({ left, top: 0, right: left + 220, bottom: 600, width: 220, height: 600, x: left, y: 0, toJSON: () => ({}) });
  });
}

/** The middle of a column, in the boxes above. */
function centreOf(stage: Stage): { x: number; y: number } {
  const index = screen.getAllByTestId("pipeline-column").findIndex((section) => section.dataset.stage === stage);
  if (index < 0) {
    throw new Error(`No ${stage} column`);
  }
  return { x: index * 240 + 110, y: 300 };
}

function drag(element: HTMLElement, type: "motion-dragstart" | "motion-drag" | "motion-dragend", point: { x: number; y: number }) {
  act(() => {
    element.dispatchEvent(new CustomEvent(type, { detail: { point } }));
  });
}

describe("the pipeline board", () => {
  it("draws a column per stage with its count, longest waiting first, and keeps the closed ones behind a switch", () => {
    render(<Page />);

    expect(screen.getAllByTestId("pipeline-column").map((section) => section.dataset.stage)).toEqual(["applied", "screening", "interview", "offer", "hired"]);
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual(["Applied", "Screening", "Interview", "Offer", "Hired"]);
    expect(within(column("applied")).getByText("candidates").parentElement?.textContent).toBe("2 candidates");
    expect(namesIn("applied")).toEqual(["Neel Bhatt", "Ira Kulkarni"]);
    expect(within(column("screening")).getByText("No one in screening.")).toBeTruthy();
    expect(within(column("hired")).getByText("No one hired yet.")).toBeTruthy();

    const closed = screen.getByTestId("show-closed");
    expect(closed.getAttribute("aria-pressed")).toBe("false");
    expect(closed.textContent).toBe("Show closed(2)");
    expect(screen.queryByText("Rhea Fernandes")).toBeNull();

    fireEvent.click(closed);

    expect(closed.getAttribute("aria-pressed")).toBe("true");
    expect(namesIn("rejected")).toEqual(["Rhea Fernandes"]);
    expect(namesIn("withdrawn")).toEqual(["Omar Siddiqui"]);
  });

  it("describes each card in words, everything it shows", () => {
    render(<Page />);

    const tara = screen.getByRole("button", { name: "Tara Joshi" });
    const description = document.getElementById(tara.getAttribute("aria-describedby") ?? "")?.textContent;
    expect(description).toMatch(/^In Interview for 4 days\. Careers page\. Resume read\. Next interview 12 Dec, 3:00\s?pm\. 2 scorecards\. Press Enter to open\.$/);
  });

  it("opens the candidate's drawer from the card", () => {
    const onOpen = vi.fn();
    render(<Page onOpen={onOpen} />);

    fireEvent.click(screen.getByRole("button", { name: "Tara Joshi" }));

    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "app-tara-joshi" }));
  });

  it("moves a card with the keyboard through its Move list, says so, and gives focus back to the card", async () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);

    fireEvent.click(screen.getByRole("button", { name: "Move Ira Kulkarni" }));
    const dialog = screen.getByRole("dialog", { name: "Move Ira Kulkarni" });
    const list = within(dialog).getByRole("list", { name: "Stages" });
    expect(within(list).getAllByRole("button").map((button) => button.dataset.stage)).toEqual(["screening", "rejected", "withdrawn"]);
    expect(within(list).getByRole("button", { name: "Rejected, Asks for a reason" })).toBeTruthy();
    const screening = within(list).getByRole("button", { name: "Screening" });
    expect(document.activeElement).toBe(screening);

    fireEvent.click(screening);

    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "app-ira-kulkarni" }), { to: "screening", reason: null, note: null });
    expect(announcement()).toBe("Moved Ira Kulkarni to Screening.");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(namesIn("screening")).toEqual(["Ira Kulkarni"]);
    await waitFor(() => expect(document.activeElement).toBe(within(column("screening")).getByRole("button", { name: "Ira Kulkarni" })));
  });

  it("keeps a card that is saving its move still: no Move button, and it says it is saving", () => {
    render(<Page />);

    fireEvent.click(screen.getByRole("button", { name: "Move Ira Kulkarni" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Screening" }));

    const ira = card("Ira Kulkarni");
    expect(ira.getAttribute("aria-busy")).toBe("true");
    expect(screen.queryByRole("button", { name: "Move Ira Kulkarni" })).toBeNull();
    const description = document.getElementById(screen.getByRole("button", { name: "Ira Kulkarni" }).getAttribute("aria-describedby") ?? "")?.textContent;
    expect(description).toMatch(/Saving the move\. Press Enter to open\.$/);
  });

  it("asks why before rejecting, and wants a note for Other", async () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);

    fireEvent.click(screen.getByRole("button", { name: "Move Neel Bhatt" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /^Rejected/ }));

    const dialog = screen.getByRole("dialog", { name: "Reject Neel Bhatt" });
    const reason = within(dialog).getByRole("combobox", { name: "Reason" });
    expect(document.activeElement).toBe(reason);
    expect(within(dialog).getByRole("button", { name: "Other stages" })).toBeTruthy();

    fireEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(within(dialog).getByText("Choose why the candidate is rejected.")).toBeTruthy();
    expect(reason.getAttribute("aria-invalid")).toBe("true");

    fireEvent.change(reason, { target: { value: "other" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    const note = within(dialog).getByRole("textbox", { name: "Note" });
    expect(within(dialog).getByText("Other needs a note: say what happened.")).toBeTruthy();
    expect(document.activeElement).toBe(note);
    expect(onMove).not.toHaveBeenCalled();

    fireEvent.change(note, { target: { value: "  Took a role closer to home.  " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Reject" }));

    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "app-neel-bhatt" }), { to: "rejected", reason: "other", note: "Took a role closer to home." });
    expect(announcement()).toBe("Moved Neel Bhatt to Rejected.");
    // Closed applications are hidden, so focus goes to the switch that shows them.
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("show-closed")));
  });

  it("reopens a closed application to the stage it was closed from", async () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    fireEvent.click(screen.getByTestId("show-closed"));

    fireEvent.click(screen.getByRole("button", { name: "Move Rhea Fernandes" }));
    const list = within(screen.getByRole("dialog", { name: "Move Rhea Fernandes" })).getByRole("list", { name: "Stages" });
    expect(within(list).getAllByRole("button").map((button) => button.dataset.stage)).toEqual(["screening"]);
    fireEvent.click(within(list).getByRole("button", { name: "Screening, Reopens the application" }));

    expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "app-rhea-fernandes" }), { to: "screening", reason: null, note: null });
    expect(namesIn("screening")).toEqual(["Rhea Fernandes"]);
    await waitFor(() => expect(document.activeElement).toBe(within(column("screening")).getByRole("button", { name: "Rhea Fernandes" })));
  });

  it("moves nobody when the list is closed", async () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);

    fireEvent.click(screen.getByRole("button", { name: "Move Neel Bhatt" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onMove).not.toHaveBeenCalled();
    expect(announcement()).toBe("");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Neel Bhatt" })));
  });

  it("opens the hire dialog from the Move list once focus is back on the card", async () => {
    let focused: Element | null = null;
    const onHire = vi.fn(() => {
      focused = document.activeElement;
    });
    render(<Page onHire={onHire} />);

    fireEvent.click(screen.getByRole("button", { name: "Move Kiran Dutta" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Move Kiran Dutta" })).getByRole("button", { name: "Hired, Opens the hire dialog" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(onHire).toHaveBeenCalledWith(expect.objectContaining({ id: "app-kiran-dutta" })));
    expect(focused).toBe(screen.getByRole("button", { name: "Kiran Dutta" }));
    expect(announcement()).toBe("");
  });

  it("does not drag below 768 px: the Move button does the moving", () => {
    const onMove = vi.fn();
    render(<Page onMove={onMove} />);
    layOutColumns();

    expect(screen.getByText("Use a card's Move button to move it to another stage.")).toBeTruthy();
    act(() => dragTo(card("Ira Kulkarni"), centreOf("screening")));

    expect(onMove).not.toHaveBeenCalled();
    expect(namesIn("applied")).toContain("Ira Kulkarni");
  });

  describe("on a wide screen", () => {
    it("lights the column under the drag only where the card may go, dims the rest, and moves it on a legal drop", () => {
      setMediaQuery(WIDE, true);
      const onMove = vi.fn();
      const onOpen = vi.fn();
      render(<Page onMove={onMove} onOpen={onOpen} />);
      expect(screen.getByText("Drag a card to another stage, or use its Move button.")).toBeTruthy();
      layOutColumns();
      const ira = card("Ira Kulkarni");

      drag(ira, "motion-dragstart", centreOf("applied"));
      expect(["applied", "screening", "interview", "offer", "hired"].map((stage) => column(stage as Stage).dataset.refuses ?? "")).toEqual(["", "", "true", "true", "true"]);

      drag(ira, "motion-drag", centreOf("interview"));
      expect(column("interview").dataset.over).toBeUndefined();
      drag(ira, "motion-drag", centreOf("screening"));
      expect(column("screening").dataset.over).toBe("true");

      drag(ira, "motion-dragend", centreOf("screening"));

      expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "app-ira-kulkarni" }), { to: "screening", reason: null, note: null });
      expect(announcement()).toBe("Moved Ira Kulkarni to Screening.");
      expect(screen.getAllByTestId("pipeline-column").filter((section) => section.dataset.over || section.dataset.refuses)).toEqual([]);
      expect(namesIn("screening")).toEqual(["Ira Kulkarni"]);
    });

    it("springs a card back from a stage it may not reach, and says why", () => {
      setMediaQuery(WIDE, true);
      const onMove = vi.fn();
      render(<Page onMove={onMove} />);
      layOutColumns();

      act(() => dragTo(card("Ira Kulkarni"), centreOf("interview")));

      expect(onMove).not.toHaveBeenCalled();
      expect(announcement()).toBe("Ira Kulkarni stays in Applied. Move one stage at a time.");
      expect(namesIn("applied")).toContain("Ira Kulkarni");
      expect(screen.getAllByTestId("pipeline-column").filter((section) => section.dataset.refuses)).toEqual([]);
    });

    it("tells a hiring manager that Offer is for HR", () => {
      setMediaQuery(WIDE, true);
      render(<Page initial={managersBoard} viewerIsHr={false} />);
      layOutColumns();

      act(() => dragTo(card("Tara Joshi"), centreOf("offer")));

      expect(announcement()).toBe("Tara Joshi stays in Interview. Only HR moves a candidate to Offer.");
      // A card in Offer has nowhere the manager may take it: no Move button, and no drag.
      expect(screen.queryByRole("button", { name: "Move Kiran Dutta" })).toBeNull();
    });

    it("leaves a card where it was when dropped outside the columns or on its own", () => {
      setMediaQuery(WIDE, true);
      const onMove = vi.fn();
      render(<Page onMove={onMove} />);
      layOutColumns();

      act(() => dragTo(card("Ira Kulkarni"), { x: 2000, y: 2000 }));
      act(() => dragTo(card("Ira Kulkarni"), centreOf("applied")));

      expect(onMove).not.toHaveBeenCalled();
      expect(announcement()).toBe("");
    });

    it("opens the hire dialog for a drop on Hired", () => {
      setMediaQuery(WIDE, true);
      const onHire = vi.fn();
      const onMove = vi.fn();
      render(<Page onHire={onHire} onMove={onMove} />);
      layOutColumns();

      act(() => dragTo(card("Kiran Dutta"), centreOf("hired")));

      expect(onHire).toHaveBeenCalledWith(expect.objectContaining({ id: "app-kiran-dutta" }));
      expect(onMove).not.toHaveBeenCalled();
    });

    it("asks the reason for a drop on Rejected, and leaves the card in place when that is cancelled", async () => {
      setMediaQuery(WIDE, true);
      const onMove = vi.fn();
      render(<Page onMove={onMove} />);
      fireEvent.click(screen.getByTestId("show-closed"));
      layOutColumns();

      act(() => dragTo(card("Neel Bhatt"), centreOf("rejected")));

      const dialog = screen.getByRole("dialog", { name: "Reject Neel Bhatt" });
      expect(within(dialog).queryByRole("button", { name: "Other stages" })).toBeNull();
      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

      expect(screen.queryByRole("dialog")).toBeNull();
      expect(onMove).not.toHaveBeenCalled();
      expect(namesIn("applied")).toContain("Neel Bhatt");
      await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Neel Bhatt" })));
    });

    it("does not open the drawer for the click that ends a drag", () => {
      setMediaQuery(WIDE, true);
      const onOpen = vi.fn();
      render(<Page onOpen={onOpen} />);
      layOutColumns();
      const button = screen.getByRole("button", { name: "Tara Joshi" });

      act(() => dragTo(card("Tara Joshi"), { x: 2000, y: 2000 }));
      fireEvent.click(button);
      expect(onOpen).not.toHaveBeenCalled();

      fireEvent.click(button);
      expect(onOpen).toHaveBeenCalledTimes(1);
    });
  });

  it("lets the keyboard scroll the row of columns when there is no card to focus", () => {
    render(<Page initial={toPipelineView(pipelineSource([]))} />);

    const row = screen.getByRole("group", { name: "Stages" });
    expect(row.tabIndex).toBe(0);
    expect(screen.getByTestId("show-closed").textContent).toBe("Show closed(0)");
  });
});
