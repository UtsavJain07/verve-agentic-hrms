import { describe, expect, it } from "vitest";

import { toCandidateCard } from "@/lib/recruiting/mappers";
import {
  BOARD_STAGES,
  CLOSED_STAGES,
  legalStages,
  moveAnnouncement,
  reasonLabel,
  reasonProblems,
  reasonsFor,
  refusalAnnouncement,
  refusalReason,
  type RefusalContext,
} from "@/lib/recruiting/stages";
import type { Stage } from "@/lib/recruiting/types";

import { cardSource, movesFor } from "../../support/recruiting";

const ALL_STAGES: readonly Stage[] = [...BOARD_STAGES, ...CLOSED_STAGES];
const HR: RefusalContext = { jobStatus: "open", hr: true };
const MANAGER: RefusalContext = { jobStatus: "open", hr: false };

function card(stage: Stage, moves = movesFor(stage)) {
  return toCandidateCard(cardSource("Ira Kulkarni", stage, { allowed_moves: moves }));
}

describe("legal targets", () => {
  it("lists the card's targets in the board's order, closed stages last", () => {
    const shuffled = card("screening", [...movesFor("screening")].reverse());
    expect(legalStages(shuffled)).toEqual(["applied", "interview", "rejected", "withdrawn"]);
    expect(legalStages(card("hired"))).toEqual([]);
  });

  it("explains a refusal for exactly the stages a card may not go to, on every cell of the table", () => {
    for (const from of ALL_STAGES) {
      const subject = card(from, movesFor(from, "hr", { closedFrom: "screening" }));
      for (const to of ALL_STAGES) {
        const allowed = to === from || subject.allowedMoves.some((move) => move.stage === to);
        expect(refusalReason(subject, to, HR) === null, `${from} to ${to}`).toBe(allowed);
      }
    }
  });
});

describe("why a drop is refused, in the API's words", () => {
  it("keeps moves to one stage at a time", () => {
    expect(refusalReason(card("applied"), "interview", HR)).toBe("Move one stage at a time.");
    expect(refusalReason(card("applied"), "offer", HR)).toBe("Move one stage at a time.");
    expect(refusalReason(card("offer"), "screening", HR)).toBe("Move one stage at a time.");
  });

  it("reaches Hired only through a hire, by HR, while the job is open", () => {
    expect(refusalReason(card("interview"), "hired", HR)).toBe("Hire from an accepted offer.");
    expect(refusalReason(card("offer", []), "hired", MANAGER)).toBe("Only HR hires a candidate.");
    expect(refusalReason(card("offer", []), "hired", { jobStatus: "on_hold", hr: true })).toBe("The job is on hold. Reopen it to hire.");
  });

  it("never moves anyone out of Hired", () => {
    expect(refusalReason(card("hired"), "offer", HR)).toBe("Hired is final.");
    expect(refusalReason(card("hired"), "rejected", HR)).toBe("Hired is final.");
  });

  it("reopens a closed application only to where it was closed", () => {
    const rejected = card("rejected", movesFor("rejected", "hr", { closedFrom: "screening" }));
    expect(refusalReason(rejected, "interview", HR)).toBe("Reopen it to Screening, where it was closed.");
    expect(refusalReason(rejected, "withdrawn", HR)).toBe("Reopen it first.");
    const closedAtOffer = card("withdrawn", movesFor("withdrawn", "manager", { closedFrom: "offer" }));
    expect(refusalReason(closedAtOffer, "applied", MANAGER)).toBe("It can only go back to the stage it was closed from.");
  });

  it("leaves Offer to HR, and asks HR to withdraw a live offer first", () => {
    expect(refusalReason(card("interview", movesFor("interview", "manager")), "offer", MANAGER)).toBe("Only HR moves a candidate to Offer.");
    expect(refusalReason(card("offer", []), "interview", MANAGER)).toBe("Only HR moves a candidate on from Offer.");
    expect(refusalReason(card("offer", []), "rejected", HR)).toBe("Withdraw the offer first.");
  });

  it("only closes the applications of a closed job", () => {
    const closedJob: RefusalContext = { jobStatus: "closed", hr: true };
    expect(refusalReason(card("applied", movesFor("applied").filter((move) => move.needs_reason)), "screening", closedJob)).toBe(
      "The job is closed, so its candidates can only be rejected or withdrawn.",
    );
  });

  it("refuses nothing that is allowed, or where the card already is", () => {
    expect(refusalReason(card("applied"), "screening", HR)).toBeNull();
    expect(refusalReason(card("applied"), "applied", HR)).toBeNull();
  });
});

describe("the live region", () => {
  it("says where someone went, and why someone stayed", () => {
    expect(moveAnnouncement("Ira Kulkarni", "screening")).toBe("Moved Ira Kulkarni to Screening.");
    expect(refusalAnnouncement("Ira Kulkarni", "applied", "Move one stage at a time.")).toBe("Ira Kulkarni stays in Applied. Move one stage at a time.");
  });
});

describe("closing reasons", () => {
  it("keeps each closed stage's own list", () => {
    expect(reasonsFor("rejected").map((reason) => reason.value)).toContain("no_show");
    expect(reasonsFor("withdrawn").map((reason) => reason.value)).not.toContain("no_show");
    expect(reasonLabel("rejected", "compensation_mismatch")).toBe("Pay expectations do not match");
    expect(reasonLabel("withdrawn", "compensation")).toBe("Pay");
  });

  it("asks for a reason of the right list, and a note for Other", () => {
    expect(reasonProblems("rejected", null, "")).toEqual({ reason: "Choose why the candidate is rejected." });
    expect(reasonProblems("withdrawn", "no_show", "")).toEqual({ reason: "Choose why the candidate withdrew." });
    expect(reasonProblems("rejected", "other", "  ")).toEqual({ note: "Other needs a note: say what happened." });
    expect(reasonProblems("rejected", "other", "Asked to be considered for a later opening.")).toEqual({});
    expect(reasonProblems("withdrawn", "personal", "x".repeat(501))).toEqual({ note: "Keep the note to 500 characters or fewer." });
  });
});
