import { describe, expect, it } from "vitest";

import { toCandidateCard, toPipelineView } from "@/lib/recruiting/mappers";
import {
  cardDescription,
  cardsIn,
  closedCount,
  columnAtPoint,
  daysInStage,
  daysText,
  findCard,
  formatInterviewTime,
  moveOnPipeline,
  withCard,
} from "@/lib/recruiting/pipeline";

import { TODAY, cardSource, jobSource, movesFor, pipelineSource } from "../../support/recruiting";

const pipeline = toPipelineView(
  pipelineSource([
    cardSource("Neel Bhatt", "applied", { stage_entered_at: "2026-12-08T05:00:00Z" }),
    cardSource("Ira Kulkarni", "applied", { stage_entered_at: "2026-12-02T05:00:00Z" }),
    cardSource("Tara Joshi", "applied", { stage_entered_at: "2026-12-08T05:00:00Z" }),
    cardSource("Kiran Dutta", "screening"),
    cardSource("Rhea Fernandes", "rejected", { allowed_moves: movesFor("rejected", "hr", { closedFrom: "screening" }) }),
    cardSource("Omar Siddiqui", "withdrawn"),
  ]),
);

describe("the board's columns", () => {
  it("reads the API's columns and closed list as one set of cards", () => {
    expect(pipeline.job).toMatchObject({ id: "req-backend", title: "Senior Backend Engineer", hiringManager: { name: "Arjun Mehta" } });
    expect(pipeline.cards).toHaveLength(6);
    expect(findCard(pipeline, "app-kiran-dutta")).toMatchObject({ stage: "screening", candidateId: "cand-kiran-dutta", pending: false });
    expect(findCard(pipeline, "app-nobody")).toBeNull();
  });

  it("puts the longest waiting first, then orders by name", () => {
    expect(cardsIn(pipeline, "applied").map((card) => card.name)).toEqual(["Ira Kulkarni", "Neel Bhatt", "Tara Joshi"]);
    expect(cardsIn(pipeline, "offer")).toEqual([]);
  });

  it("counts the closed applications", () => {
    expect(closedCount(pipeline)).toBe(2);
  });
});

describe("dropping", () => {
  const boxes = [
    { stage: "applied", left: 0, top: 100, right: 200, bottom: 700 },
    { stage: "screening", left: 212, top: 100, right: 412, bottom: 700 },
  ] as const;

  it("finds the column under the pointer, edges included", () => {
    expect(columnAtPoint(boxes, { x: 300, y: 400 })).toBe("screening");
    expect(columnAtPoint(boxes, { x: 200, y: 700 })).toBe("applied");
  });

  it("finds none in the gutters, above or below", () => {
    expect(columnAtPoint(boxes, { x: 206, y: 400 })).toBeNull();
    expect(columnAtPoint(boxes, { x: 100, y: 50 })).toBeNull();
    expect(columnAtPoint(boxes, { x: 100, y: 701 })).toBeNull();
  });
});

describe("a move before the API answers", () => {
  it("moves the card at once and holds it until the answer comes", () => {
    const moved = moveOnPipeline(pipeline, "app-ira-kulkarni", "screening", "2026-12-10T06:00:00Z");
    expect(findCard(moved, "app-ira-kulkarni")).toMatchObject({ stage: "screening", stageEnteredAt: "2026-12-10T06:00:00Z", pending: true, allowedMoves: [] });
    expect(cardsIn(moved, "screening").map((card) => card.name)).toEqual(["Kiran Dutta", "Ira Kulkarni"]);
    expect(findCard(pipeline, "app-ira-kulkarni")?.stage).toBe("applied");
  });

  it("changes nothing for a move to the same stage, or for a card not on the board", () => {
    expect(moveOnPipeline(pipeline, "app-kiran-dutta", "screening", "2026-12-10T06:00:00Z")).toBe(pipeline);
    expect(moveOnPipeline(pipeline, "app-nobody", "offer", "2026-12-10T06:00:00Z")).toBe(pipeline);
  });

  it("takes the API's answer for the card: its new version and next moves", () => {
    const moved = moveOnPipeline(pipeline, "app-ira-kulkarni", "screening", "2026-12-10T06:00:00Z");
    const answered = toCandidateCard(cardSource("Ira Kulkarni", "screening", { version: 2, stage_entered_at: "2026-12-10T06:00:01Z" }));
    const settled = withCard(moved, answered);
    expect(findCard(settled, "app-ira-kulkarni")).toMatchObject({ version: 2, pending: false });
    expect(findCard(settled, "app-ira-kulkarni")?.allowedMoves.map((move) => move.stage)).toEqual(["applied", "interview", "rejected", "withdrawn"]);
  });
});

describe("time in the stage", () => {
  it("counts company days, so just after midnight in the office is already that day", () => {
    // 19:00 UTC on the 9th is 00:30 on the 10th in India.
    expect(daysInStage({ stageEnteredAt: "2026-12-09T19:00:00Z" }, TODAY)).toBe(0);
    expect(daysInStage({ stageEnteredAt: "2026-12-09T18:00:00Z" }, TODAY)).toBe(1);
    expect(daysInStage({ stageEnteredAt: "2026-11-30T05:00:00Z" }, TODAY)).toBe(10);
  });

  it("never counts a future time as negative", () => {
    expect(daysInStage({ stageEnteredAt: "2026-12-12T05:00:00Z" }, TODAY)).toBe(0);
  });

  it("says it in words", () => {
    expect([daysText(0), daysText(1), daysText(12)]).toEqual(["Today", "1 day", "12 days"]);
  });
});

describe("what a card tells a screen reader", () => {
  it("says everything the card shows, in one sentence", () => {
    const card = toCandidateCard(
      cardSource("Kiran Dutta", "interview", {
        source: "referral",
        next_interview_at: "2026-12-12T09:30:00Z",
        scorecards: 2,
        offer_status: "sent",
      }),
    );
    expect(cardDescription(card, TODAY)).toMatch(
      /^In Interview for 4 days\. Referral\. Resume read\. Next interview 12 Dec, 3:00\s?pm\. 2 scorecards\. Offer sent\.$/,
    );
  });

  it("says when there is no resume, when the card arrived today, and when a move is saving", () => {
    const card = { ...toCandidateCard(cardSource("Neel Bhatt", "applied", { resume_status: null, scorecards: 1, stage_entered_at: "2026-12-10T04:00:00Z" })), pending: true };
    expect(cardDescription(card, TODAY)).toBe("In Applied since today. Careers page. No resume. 1 scorecard. Saving the move.");
  });

  it("writes interview times in company time", () => {
    expect(formatInterviewTime("2026-12-12T09:30:00Z", "Asia/Kolkata")).toMatch(/^12 Dec, 3:00\s?pm$/);
  });
});

describe("the job above the board", () => {
  it("reads the job's office, department and counts", () => {
    const view = toPipelineView(pipelineSource([], jobSource("req-design", { title: "Product Designer", department: { id: "dept-design", name: "Design", hue: 30 } })));
    expect(view.job).toMatchObject({ title: "Product Designer", office: "Bengaluru office", department: "Design", departmentId: "dept-design", counts: { applied: 4, hired: 0 } });
    // The board counts the closed stages from its own cards; the job's counts are the five columns'.
    expect(Object.keys(view.job.counts)).toEqual(["applied", "screening", "interview", "offer", "hired"]);
  });
});
