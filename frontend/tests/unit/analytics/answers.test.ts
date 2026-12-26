import { describe, expect, it } from "vitest";

import {
  ASK_STEPS,
  DRAWING_STEP,
  answerNotes,
  answerSpec,
  asSentence,
  askHref,
  canPin,
  exampleQuestions,
  pinHref,
  waitingStep,
} from "@/lib/analytics/answers";

import { CATALOGUE, QUESTION, analyticsAnswer } from "./support";

describe("exampleQuestions", () => {
  it("takes from each view in turn and leaves out repeats, whatever their case", () => {
    expect(exampleQuestions(CATALOGUE)).toEqual(["Headcount by department", QUESTION, "Joiners by month this year"]);
  });

  it("stops at the count asked for", () => {
    expect(exampleQuestions(CATALOGUE, 2)).toEqual(["Headcount by department", QUESTION]);
  });

  it("is empty for a catalogue without views", () => {
    expect(exampleQuestions({ views: [] })).toEqual([]);
  });
});

describe("the stepper's timing", () => {
  it("starts by writing the SQL, then checks and runs it, and never draws before the answer is back", () => {
    expect(waitingStep(0)).toBe(0);
    expect(waitingStep(1_399)).toBe(0);
    expect(waitingStep(1_400)).toBe(1);
    expect(waitingStep(2_400)).toBe(2);
    expect(waitingStep(60_000)).toBe(2);
    expect(ASK_STEPS[DRAWING_STEP]?.label).toBe("Drawing the chart");
  });
});

describe("answerSpec", () => {
  it("is the answer's own chart when it has one", () => {
    const answer = analyticsAnswer();
    expect(answerSpec(answer)).toBe(answer.chart);
  });

  it("shows the rows as a table, titled with the question, when the answer has no chart", () => {
    expect(answerSpec(analyticsAnswer({ chart: null }))).toMatchObject({ type: "table", title: QUESTION, y: [] });
  });

  it("is null when there is nothing to show", () => {
    expect(answerSpec(analyticsAnswer({ chart: null, columns: [], rows: [], row_count: 0 }))).toBeNull();
  });
});

describe("canPin", () => {
  it("allows an answered question with its SQL and chart", () => {
    expect(canPin(analyticsAnswer())).toBe(true);
  });

  it("refuses anything a pin could not run again", () => {
    expect(canPin(analyticsAnswer({ status: "degraded" }))).toBe(false);
    expect(canPin(analyticsAnswer({ sql: null }))).toBe(false);
    expect(canPin(analyticsAnswer({ chart: null }))).toBe(false);
  });
});

describe("answerNotes", () => {
  it("says nothing for a plain answer", () => {
    expect(answerNotes(analyticsAnswer())).toEqual([]);
  });

  it("explains a cut, pay figures and a question noted for review; the chart explains its own fallback", () => {
    const notes = answerNotes(analyticsAnswer({ flags: ["limit_clamped", "sensitive", "question_flagged", "chart_fallback"] }));
    expect(notes).toHaveLength(3);
    expect(notes[0]).toMatch(/cut to the limit/);
    expect(notes[1]).toMatch(/pay figures/);
    expect(notes[2]).toMatch(/noted for review/);
  });
});

describe("links and words", () => {
  it("opens a pin by its id", () => {
    expect(pinHref("a b")).toBe("/app/analytics?pin=a%20b");
  });

  it("opens the question box, with a question when there is one", () => {
    expect(askHref()).toBe("/app/analytics?ask=1");
    expect(askHref("Headcount by department")).toBe("/app/analytics?ask=1&q=Headcount+by+department");
    expect(new URL(askHref("x".repeat(600)), "http://localhost").searchParams.get("q")).toHaveLength(500);
  });

  it("writes a problem as a sentence of its own", () => {
    expect(asSentence("no longer available")).toBe("No longer available.");
    expect(asSentence("Timed out.")).toBe("Timed out.");
    expect(asSentence("  ")).toBe("");
  });
});
