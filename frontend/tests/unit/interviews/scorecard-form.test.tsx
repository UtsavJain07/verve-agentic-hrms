import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ScorecardForm } from "@/components/recruiting/scorecards/scorecard-form";
import { ProblemError } from "@/lib/problem";
import { COMPETENCIES, type ScorecardBody } from "@/lib/recruiting/scorecards";

function renderForm(onSubmit = vi.fn<(body: ScorecardBody) => Promise<unknown>>(() => Promise.resolve())) {
  render(<ScorecardForm candidateName="Devika Rao" onSubmit={onSubmit} />);
  const form = screen.getByTestId("scorecard-form");
  const group = (name: string) => within(form).getByRole("group", { name });
  const rate = (competency: string, score: string) => fireEvent.click(within(group(competency)).getByRole("radio", { name: score }));
  const recommend = (label: string) => fireEvent.click(within(group("Your recommendation")).getByRole("radio", { name: label }));
  const notes = () => within(form).getByLabelText<HTMLTextAreaElement>("Notes");
  const submit = () => fireEvent.click(within(form).getByRole("button", { name: "Submit scorecard" }));
  return { form, group, rate, recommend, notes, submit, onSubmit };
}

describe("the scorecard form", () => {
  it("rates on a named 4-point scale, with what each competency means", () => {
    const { group } = renderForm();
    for (const { label, description } of COMPETENCIES) {
      const scale = group(label);
      expect(within(scale).getAllByRole("radio").map((radio) => radio.closest("label")?.textContent)).toEqual([
        "1 Below the bar",
        "2 Close to the bar",
        "3 Meets the bar",
        "4 Above the bar",
      ]);
      within(scale).getByRole("radio", { name: "3 Meets the bar" });
      expect(scale.getAttribute("aria-describedby")).toBeTruthy();
      expect(document.getElementById(scale.getAttribute("aria-describedby")!)?.textContent).toBe(description);
    }
    expect(within(group("Your recommendation")).getAllByRole("radio").map((radio) => radio.getAttribute("aria-label"))).toEqual([
      "Strong no",
      "No",
      "Yes",
      "Strong yes",
    ]);
  });

  it("asks before sending, since a submitted scorecard is final, then sends it", async () => {
    const { rate, recommend, notes, submit, onSubmit } = renderForm();
    for (const { label } of COMPETENCIES) {
      rate(label, label === "Ownership" ? "2 Close to the bar" : "3 Meets the bar");
    }
    rate("Role skills", "4 Above the bar");
    recommend("Strong yes");
    fireEvent.change(notes(), { target: { value: "  Clear about the trade-offs of each design.  " } });
    submit();

    const confirm = screen.getByRole("alertdialog", { name: "Submit your scorecard for Devika Rao?" });
    expect(confirm.textContent).toContain("A submitted scorecard is final: you cannot change it afterwards.");
    expect(onSubmit).not.toHaveBeenCalled();

    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Submit scorecard" })));
    expect(onSubmit).toHaveBeenCalledWith({
      ratings: { role_skills: 4, problem_solving: 3, communication: 3, collaboration: 3, ownership: 2 },
      recommendation: "strong_yes",
      notes: "Clear about the trade-offs of each design.",
    });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("checks every part first, and takes focus to the first one left out", () => {
    const { form, group, rate, recommend, notes, submit, onSubmit } = renderForm();
    submit();
    for (const { label } of COMPETENCIES) {
      within(form).getByText(`Rate ${label.toLowerCase()} from 1 to 4.`);
    }
    within(form).getByText("Choose your recommendation.");
    within(form).getByText("Write what you saw, so the ratings have their reasons.");
    expect(document.activeElement).toBe(within(group("Role skills")).getAllByRole("radio")[0]);
    expect(screen.queryByRole("alertdialog")).toBeNull();

    for (const { label } of COMPETENCIES) {
      rate(label, "3 Meets the bar");
    }
    submit();
    expect(within(form).queryByText("Rate role skills from 1 to 4.")).toBeNull();
    expect(document.activeElement).toBe(within(group("Your recommendation")).getAllByRole("radio")[0]);

    recommend("No");
    submit();
    expect(document.activeElement).toBe(notes());
    expect(notes().getAttribute("aria-invalid")).toBe("true");
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("counts the notes' characters", () => {
    const { notes } = renderForm();
    const hint = () => document.getElementById(notes().getAttribute("aria-describedby")!.split(" ")[0]!)?.textContent;
    expect(hint()).toBe("What you saw that supports your ratings. 0 of 4,000 characters.");
    fireEvent.change(notes(), { target: { value: " Asked good questions. " } });
    expect(hint()).toBe("What you saw that supports your ratings. 21 of 4,000 characters.");
    expect(notes().maxLength).toBe(4000);
  });

  it("keeps the scorecard as it is when the person goes back to it", () => {
    const { rate, recommend, notes, submit, onSubmit } = renderForm();
    for (const { label } of COMPETENCIES) {
      rate(label, "3 Meets the bar");
    }
    recommend("Yes");
    fireEvent.change(notes(), { target: { value: "Solid." } });
    submit();
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(notes().value).toBe("Solid.");
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("says why the API refused it", async () => {
    const onSubmit = vi.fn(() =>
      Promise.reject(new ProblemError({ type: "urn:verve:problem:scorecard-exists", title: "Conflict", status: 409, detail: null })),
    );
    const { form, rate, recommend, notes, submit } = renderForm(onSubmit);
    for (const { label } of COMPETENCIES) {
      rate(label, "3 Meets the bar");
    }
    recommend("Yes");
    fireEvent.change(notes(), { target: { value: "Solid." } });
    submit();
    await act(async () => fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Submit scorecard" })));

    const alert = await within(form).findByRole("alert");
    expect(alert.textContent).toBe("Your scorecard is already in. A submitted scorecard is final. To correct it, send HR a note.");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
});
