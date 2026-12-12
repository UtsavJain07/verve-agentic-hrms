import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MyReview } from "@/components/performance/my-review";
import { RatingTiles } from "@/components/performance/rating-tiles";
import { ReviewForm } from "@/components/performance/review-form";
import { ReviewsToWrite, byUrgency } from "@/components/performance/reviews-to-write";
import { toCycleView, toReviewView } from "@/lib/performance/mappers";
import { ProblemError } from "@/lib/problem";

import { cycleSource, employee, reviewSource } from "../../support/talent";

const cycle = toCycleView(cycleSource("cycle-h2-2026"));
const closedCycle = toCycleView(cycleSource("cycle-h2-2026", { status: "closed" }));
const draftCycle = toCycleView(cycleSource("cycle-h1-2027", { name: "H1 2027", kind: "h1", year: 2027, status: "draft" }));

const SELF = {
  self_rating: 4,
  self_text: "Payroll questions halved, and the new runbook is in use.",
  self_submitted_at: "2026-12-12T09:00:00Z",
};
const MANAGER = {
  manager_rating: 3,
  manager_text: "Steady work on payroll; the runbook still needs reviewers.",
  manager_submitted_at: "2026-12-20T09:00:00Z",
};

const pending = toReviewView(reviewSource("r-self", { can_submit_self: true }));
const waiting = toReviewView(reviewSource("r-manager", { status: "manager_pending", ...SELF }));
const completed = toReviewView(reviewSource("r-done", { status: "completed", ...SELF, ...MANAGER }));

const LONG_ENOUGH = "Shipped the payroll runbook and halved the questions.";

function formProps(onSubmit = vi.fn().mockResolvedValue(undefined)) {
  return {
    ratingLegend: "How did this cycle go for you?",
    textLabel: "What went well",
    textHint: "Point to work your reviewer can check.",
    submitLabel: "Submit self review",
    confirm: { title: "Submit your self review?", description: "You cannot change it after this.", confirmLabel: "Submit" },
    onSubmit,
  };
}

describe("the rating tiles", () => {
  it("are five radio buttons named by their figure and words", () => {
    const onChange = vi.fn();
    render(<RatingTiles legend="How did this cycle go for you?" value={3} onChange={onChange} />);
    const group = screen.getByRole("group", { name: "How did this cycle go for you?" });
    const radios = within(group).getAllByRole("radio");
    expect(radios).toHaveLength(5);
    expect((screen.getByRole("radio", { name: "3 Meets expectations" }) as HTMLInputElement).checked).toBe(true);

    fireEvent.click(screen.getByRole("radio", { name: "5 Far exceeds expectations" }));
    expect(onChange).toHaveBeenCalledWith(5);
  });

  it("describe the group with the error once there is one", () => {
    render(<RatingTiles legend="Rating" value={null} onChange={() => {}} error="Choose a rating." />);
    const group = screen.getByRole("group", { name: "Rating" });
    const describedBy = group.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy ?? "")?.textContent).toBe("Choose a rating.");
  });
});

describe("a review form", () => {
  it("asks for a rating first, then for enough words, before it confirms", () => {
    const props = formProps();
    render(<ReviewForm {...props} />);

    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));
    expect(screen.getByText("Choose a rating.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getAllByRole("radio")[0]);
    expect(screen.queryByRole("alertdialog")).toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: "4 Exceeds expectations" }));
    fireEvent.change(screen.getByLabelText("What went well"), { target: { value: "Too short" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));
    expect(screen.getByText("Write at least 20 characters, so the rating has its reasons.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("What went well"));
    expect(props.onSubmit).not.toHaveBeenCalled();
  });

  it("counts the characters in the hint", () => {
    render(<ReviewForm {...formProps()} />);
    fireEvent.change(screen.getByLabelText("What went well"), { target: { value: "  Twelve chars  " } });
    expect(screen.getByText("Point to work your reviewer can check. 12 of 5,000 characters, at least 20.")).toBeTruthy();
  });

  it("sends nothing when the confirmation is turned down", () => {
    const props = formProps();
    render(<ReviewForm {...props} />);
    fireEvent.click(screen.getByRole("radio", { name: "4 Exceeds expectations" }));
    fireEvent.change(screen.getByLabelText("What went well"), { target: { value: LONG_ENOUGH } });
    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));

    const dialog = screen.getByRole("alertdialog", { name: "Submit your self review?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(props.onSubmit).not.toHaveBeenCalled();
  });

  it("sends the rating and the trimmed text once confirmed", async () => {
    const props = formProps();
    render(<ReviewForm {...props} />);
    fireEvent.click(screen.getByRole("radio", { name: "4 Exceeds expectations" }));
    fireEvent.change(screen.getByLabelText("What went well"), { target: { value: `  ${LONG_ENOUGH}\n` } });
    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Submit" }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(props.onSubmit).toHaveBeenCalledWith({ rating: 4, text: LONG_ENOUGH });
  });

  it("says why the API refused it and keeps what was written", async () => {
    const onSubmit = vi.fn().mockRejectedValue(
      new ProblemError({ type: "urn:verve:problem:review-state", title: "The review is not waiting for this", status: 409, detail: "The cycle has closed." }),
    );
    render(<ReviewForm {...formProps(onSubmit)} />);
    fireEvent.click(screen.getByRole("radio", { name: "2 Partly meets expectations" }));
    fireEvent.change(screen.getByLabelText("What went well"), { target: { value: LONG_ENOUGH } });
    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Submit" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The cycle has closed.");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect((screen.getByLabelText("What went well") as HTMLTextAreaElement).value).toBe(LONG_ENOUGH);
    expect((screen.getByRole("radio", { name: "2 Partly meets expectations" }) as HTMLInputElement).checked).toBe(true);
  });
});

describe("my review", () => {
  it("explains a cycle that has not started", () => {
    render(<MyReview cycle={draftCycle} review={null} onSubmitSelf={vi.fn()} />);
    expect(screen.getByRole("heading", { name: "My review · H1 2027" })).toBeTruthy();
    expect(screen.getByText("H1 2027 has not started yet. Your review opens when HR starts the cycle.")).toBeTruthy();
  });

  it("explains having no review in a running cycle", () => {
    render(<MyReview cycle={cycle} review={null} onSubmitSelf={vi.fn()} />);
    expect(screen.getByText(/You have no review in H2 2026/)).toBeTruthy();
  });

  it("offers the self review while it is due, and sends it for the right review", async () => {
    const onSubmitSelf = vi.fn().mockResolvedValue(undefined);
    render(<MyReview cycle={cycle} review={pending} onSubmitSelf={onSubmitSelf} />);
    expect(screen.getByText("Your self review is due 15 Dec 2026. Arjun Mehta reads it before writing their assessment.")).toBeTruthy();
    expect(screen.getByText("Self review due")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: "4 Exceeds expectations" }));
    fireEvent.change(screen.getByLabelText("What went well, and what you would do differently"), { target: { value: LONG_ENOUGH } });
    fireEvent.click(screen.getByRole("button", { name: "Submit self review" }));
    const dialog = screen.getByRole("alertdialog", { name: "Submit your self review?" });
    expect(within(dialog).getByText("Arjun Mehta is told and writes their assessment next. You cannot change your review after this.")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onSubmitSelf).toHaveBeenCalledWith(pending, { rating: 4, text: LONG_ENOUGH }));
  });

  it("says when the cycle closed before the self review was in", () => {
    // Once the cycle closes, the API no longer lets the review be submitted.
    render(<MyReview cycle={closedCycle} review={{ ...pending, canSubmitSelf: false }} onSubmitSelf={vi.fn()} />);
    expect(screen.getByText("H2 2026 closed before your self review was in.")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("shows the submitted self review read-only while the manager writes theirs, and moves focus to the heading", () => {
    const { rerender } = render(<MyReview cycle={cycle} review={pending} onSubmitSelf={vi.fn()} />);
    rerender(<MyReview cycle={cycle} review={waiting} onSubmitSelf={vi.fn()} />);

    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "My review · H2 2026" }));
    expect(screen.getByText("Waiting for Arjun Mehta's assessment, due 31 Dec 2026.")).toBeTruthy();
    const written = screen.getAllByTestId("written-review");
    expect(written).toHaveLength(1);
    expect(within(written[0] as HTMLElement).getByRole("heading", { name: "Your self review" })).toBeTruthy();
    expect(written[0]?.textContent).toContain("4 of 5");
    expect(written[0]?.textContent).toContain("Exceeds expectations");
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("names HR when nobody is the reviewer", () => {
    const toHr = toReviewView(reviewSource("r-top", { status: "manager_pending", reviewer: null, ...SELF }));
    render(<MyReview cycle={cycle} review={toHr} onSubmitSelf={vi.fn()} />);
    expect(screen.getByText("HR writes your assessment, due 31 Dec 2026.")).toBeTruthy();
  });

  it("shows both reviews once complete, the manager's first", () => {
    render(<MyReview cycle={closedCycle} review={completed} onSubmitSelf={vi.fn()} />);
    const headings = screen.getAllByTestId("written-review").map((section) => within(section).getByRole("heading").textContent);
    expect(headings).toEqual(["Arjun Mehta's assessment", "Your self review"]);
    expect(screen.getByText(MANAGER.manager_text)).toBeTruthy();
    expect(screen.getByText("Completed")).toBeTruthy();
  });
});

describe("reviews to write", () => {
  const kabir = toReviewView(reviewSource("r-kabir", { employee: employee("Kabir Shah"), status: "manager_pending", ...SELF, can_submit_manager: true }));
  const rohan = toReviewView(reviewSource("r-rohan", { employee: employee("Rohan Das") }));
  const amara = toReviewView(reviewSource("r-amara", { employee: employee("Amara Okafor"), status: "completed", ...SELF, ...MANAGER }));
  const asha = toReviewView(reviewSource("r-asha", { employee: employee("Asha Rao"), status: "manager_pending", ...SELF, can_submit_manager: true }));

  it("puts the reviews waiting for the viewer first, then by name", () => {
    expect(byUrgency([amara, rohan, kabir, asha]).map((review) => review.employee.name)).toEqual(["Asha Rao", "Kabir Shah", "Rohan Das", "Amara Okafor"]);
  });

  it("counts what waits and explains the reviews still with their owner", () => {
    render(<ReviewsToWrite cycle={cycle} reviews={[rohan, kabir, amara]} onSubmitManager={vi.fn()} />);
    expect(screen.getByRole("heading", { name: "To write · H2 2026" })).toBeTruthy();
    expect(screen.getByText("1 review waits for your assessment, due 31 Dec 2026.")).toBeTruthy();

    const rows = screen.getAllByTestId("review-to-write");
    expect(rows.map((row) => row.getAttribute("data-review-id"))).toEqual(["r-kabir", "r-rohan", "r-amara"]);
    const rohanRow = screen.getByRole("article", { name: "Rohan Das" });
    expect(within(rohanRow).getByText("Waiting for Rohan's self review, due 15 Dec 2026. You write yours after.")).toBeTruthy();
    expect(within(rohanRow).queryByRole("button")).toBeNull();
  });

  it("says when there is nothing to write", () => {
    render(<ReviewsToWrite cycle={cycle} reviews={[]} onSubmitManager={vi.fn()} />);
    expect(screen.getByText("You write no reviews in this cycle.")).toBeTruthy();
  });

  it("opens the self review and the assessment form, sends it, then closes and gives focus back", async () => {
    const onSubmitManager = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(<ReviewsToWrite cycle={cycle} reviews={[kabir]} onSubmitManager={onSubmitManager} />);

    const toggle = screen.getByRole("button", { name: "Write assessment for Kabir Shah" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "Hide the review of Kabir Shah" })).toBe(toggle);
    expect(screen.getByRole("heading", { name: "Kabir's self review" })).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: "3 Meets expectations" }));
    fireEvent.change(screen.getByLabelText("Your assessment"), { target: { value: LONG_ENOUGH } });
    fireEvent.click(screen.getByRole("button", { name: "Submit assessment" }));
    fireEvent.click(within(screen.getByRole("alertdialog", { name: "Submit your assessment of Kabir Shah?" })).getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(onSubmitManager).toHaveBeenCalledWith(kabir, { rating: 3, text: LONG_ENOUGH }));

    const done = toReviewView(reviewSource("r-kabir", { employee: employee("Kabir Shah"), status: "completed", ...SELF, ...MANAGER, version: 3 }));
    rerender(<ReviewsToWrite cycle={cycle} reviews={[done]} onSubmitManager={onSubmitManager} />);
    const readToggle = screen.getByRole("button", { name: "Read the review of Kabir Shah" });
    expect(readToggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(readToggle);
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("shows both reviews of a completed one, read-only", () => {
    render(<ReviewsToWrite cycle={cycle} reviews={[amara]} onSubmitManager={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Read the review of Amara Okafor" }));
    expect(screen.getByRole("heading", { name: "Amara's self review" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Your assessment" })).toBeTruthy();
    expect(screen.getByText("This review is complete.")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("takes no assessment once the cycle has closed", () => {
    // Once the cycle closes, the API no longer lets the assessment be submitted.
    render(<ReviewsToWrite cycle={closedCycle} reviews={[{ ...kabir, canSubmitManager: false }]} onSubmitManager={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Read the review of Kabir Shah" }));
    expect(screen.getByText("H2 2026 is closed, so no more assessments can be submitted.")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("shows a review someone else writes without the form", () => {
    render(<ReviewsToWrite cycle={cycle} reviews={[{ ...kabir, canSubmitManager: false }]} onSubmitManager={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Read the review of Kabir Shah" }));
    expect(screen.getByText("Waiting for Arjun Mehta to write the assessment.")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
  });
});
