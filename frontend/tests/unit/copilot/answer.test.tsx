import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Announcer, FINISHED_ANNOUNCEMENT, hear } from "@/components/copilot/announcer";
import { StreamingMarkdown } from "@/components/copilot/streaming-markdown";
import { ToolChips } from "@/components/copilot/tool-chip";
import type { AnswerSentence } from "@/lib/copilot/events";
import { foldEvents } from "@/lib/copilot/reducer";

import { POLICY_CHUNK, POLICY_DOCUMENT, POLICY_VERSION, delta, leaveProposalLog, onCallLog, resetSeq } from "../../support/copilot";

describe("the answer as it streams", () => {
  it("renders the released sentences as Markdown with a chip per citation, and the caret while it streams", () => {
    const turn = foldEvents(onCallLog());
    const { rerender } = render(<StreamingMarkdown sentences={turn.sentences} sources={turn.sources} streaming />);
    const answer = screen.getByTestId("vera-answer");
    expect(answer.textContent).toContain("Two people are out next week: Arjun Mehta and Kabir Rao");
    expect(within(answer).getAllByTestId("citation-chip").map((chip) => chip.getAttribute("aria-label"))).toEqual([
      "Source 2: Who is out next week",
      "Source 1: On-call policy",
    ]);
    expect(screen.getByTestId("vera-caret")).toBeTruthy();

    rerender(<StreamingMarkdown sentences={turn.sentences} sources={turn.sources} streaming={false} />);
    expect(screen.queryByTestId("vera-caret")).toBeNull();
  });

  it("shows nothing before the first sentence", () => {
    const { container } = render(<StreamingMarkdown sentences={[]} sources={[]} streaming />);
    expect(container.innerHTML).toBe("");
  });

  it("opens a passage's hovercard on a press: its quote and a link to the passage", async () => {
    const turn = foldEvents(onCallLog());
    render(<StreamingMarkdown sentences={turn.sentences} sources={turn.sources} streaming={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Source 1: On-call policy" }));
    const card = await screen.findByTestId("citation-popover");
    expect(card.dataset.sourceKind).toBe("passage");
    expect(within(card).getByTestId("citation-quote").textContent).toContain("at least five people");
    const link = within(card).getByRole("link", { name: /Open at passage/ });
    expect(link.getAttribute("href")).toContain(POLICY_DOCUMENT);
    expect(link.getAttribute("href")).toContain(POLICY_VERSION);
    expect(link.getAttribute("href")).toContain(POLICY_CHUNK);
  });

  it("says which tool a fact came from, without a passage link", async () => {
    const turn = foldEvents(onCallLog());
    render(<StreamingMarkdown sentences={turn.sentences} sources={turn.sources} streaming={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Source 2: Who is out next week" }));
    const card = await screen.findByTestId("citation-popover");
    expect(card.dataset.sourceKind).toBe("tool");
    expect(card.textContent).toContain("Source 2 · Checked who is out");
    expect(within(card).queryByRole("link")).toBeNull();
  });
});

describe("the tools Vera used", () => {
  it("shows a chip per call, settled to done or failed, with its state in words", () => {
    resetSeq();
    const turn = foldEvents(leaveProposalLog().slice(0, 6));
    render(<ToolChips calls={turn.tools} />);
    const list = screen.getByRole("list", { name: "What Vera looked up" });
    const chips = within(list).getAllByTestId("tool-chip");
    expect(chips.map((chip) => [chip.dataset.tool, chip.dataset.callState])).toEqual([
      ["get_leave_balances", "ok"],
      ["request_leave", "running"],
    ]);
    expect(chips[0]?.textContent).toContain("Checked leave balances");
    expect(chips[0]?.textContent).toContain("done");
    expect(chips[1]?.textContent).toContain("working");
  });
});

describe("what a screen reader hears", () => {
  function sentences(...texts: string[]): AnswerSentence[] {
    resetSeq();
    return texts.map((text, index) => delta(index, text));
  }

  it("says each new sentence once, without its markers, then that Vera finished", () => {
    let heard = hear(null, [], "pending", true);
    expect(heard).toBeNull();
    heard = hear(heard, sentences("First [1]."), "running", true);
    expect(heard?.text).toBe("First.");
    const same = hear(heard, sentences("First [1]."), "running", true);
    expect(same).toBe(heard);
    heard = hear(heard, sentences("First [1].", "Second.", "Third."), "running", true);
    expect(heard?.text).toBe("Second. Third.");
    heard = hear(heard, sentences("First [1].", "Second.", "Third."), "completed", true);
    expect(heard?.text).toBe(FINISHED_ANNOUNCEMENT);
    expect(hear(heard, sentences("First [1].", "Second.", "Third."), "completed", true)).toBe(heard);
  });

  it("does not read out a finished turn read back after a reload", () => {
    const heard = hear(null, sentences("Old news."), "completed", false);
    expect(heard?.text).toBe("");
  });

  it("reads on from where a turn read back mid-answer had got to", () => {
    let heard = hear(null, sentences("Already there."), "waiting_approval", false);
    expect(heard?.text).toBe("");
    heard = hear(heard, sentences("Already there.", "Done: LV-0042."), "running", false);
    expect(heard?.text).toBe("Done: LV-0042.");
    heard = hear(heard, sentences("Already there.", "Done: LV-0042."), "completed", false);
    expect(heard?.text).toBe(FINISHED_ANNOUNCEMENT);
  });

  it("is a polite live region", () => {
    const { rerender } = render(<Announcer sentences={[]} status="pending" fresh />);
    const region = screen.getByRole("status");
    expect(region.getAttribute("aria-live")).toBe("polite");
    act(() => rerender(<Announcer sentences={sentences("Hello.")} status="running" fresh />));
    expect(region.textContent).toBe("Hello.");
    act(() => rerender(<Announcer sentences={sentences("Hello.")} status="completed" fresh />));
    expect(region.textContent).toBe(FINISHED_ANNOUNCEMENT);
  });
});
