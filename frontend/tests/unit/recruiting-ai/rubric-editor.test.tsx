import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RubricEditor } from "@/components/recruiting/rubric/rubric-editor";
import { ProblemError } from "@/lib/problem";
import { emptyRubricForm, rubricFormFor, type Rubric, type RubricCriterionIn, type RubricFormValues } from "@/lib/recruiting/rubric";

import { CRITERIA, rubric } from "./fixtures";

/** What the API answers to a save: the criteria with ids, one version on. */
function savedAs(current: Rubric | null, body: { criteria: RubricCriterionIn[] }): Rubric {
  return rubric({
    id: current?.id ?? "rubric-new",
    drafted_by_ai: current?.drafted_by_ai ?? false,
    version: (current?.version ?? 0) + 1,
    criteria: body.criteria.map((criterion, index) => ({ ...criterion, id: criterion.id ?? `c-new-${index}` })),
  });
}

interface Setup {
  record?: Rubric | null;
  initial?: RubricFormValues;
  save?: (current: Rubric | null, body: { criteria: RubricCriterionIn[] }) => Promise<Rubric>;
  discard?: boolean;
}

function renderEditor({ record = rubric(), initial = rubricFormFor(CRITERIA), save = (current, body) => Promise.resolve(savedAs(current, body)), discard = false }: Setup = {}) {
  const requests = {
    save: vi.fn(save),
    submit: vi.fn((current: Rubric) => Promise.resolve({ ...current, status: "pending_approval" as const, version: current.version + 1 })),
  };
  const handlers = { onSaved: vi.fn(), onSubmitted: vi.fn(), onStale: vi.fn(), onDiscard: discard ? vi.fn() : undefined };
  render(<RubricEditor rubric={record} initial={initial} requests={requests} {...handlers} />);
  return { requests, ...handlers };
}

function rows(): HTMLElement[] {
  return screen.getAllByTestId("criterion-row");
}

/** The weights in the number boxes, top to bottom. */
function weights(): number[] {
  return screen.getAllByTestId<HTMLInputElement>("weight-input").map((input) => Number(input.value));
}

/** The names in the rows, top to bottom. */
function names(): string[] {
  return rows().map((row) => within(row).getByLabelText<HTMLInputElement>("Name").value);
}

function total(): string {
  return screen.getByTestId("weight-total").textContent;
}

describe("the rubric editor", () => {
  it("shows each criterion with its controls and the weights' total", () => {
    renderEditor();
    expect(names()).toEqual(["Python", "Postgres", "Distributed systems", "Testing", "Communication"]);
    expect(weights()).toEqual([20, 20, 20, 20, 20]);
    expect(total()).toBe("Total 100 of 100");
    const [first] = rows();
    if (!first) {
      throw new Error("no rows");
    }
    expect(within(first).getByRole<HTMLInputElement>("checkbox", { name: "Must-have" }).checked).toBe(true);
    expect(within(first).getByLabelText<HTMLTextAreaElement>("What evidence of it looks like").value).toBe("Evidence of Python in recent work.");
    expect(within(first).getByRole("slider", { name: "Weight of Python" }).getAttribute("aria-valuenow")).toBe("20");
  });

  it("moves a weight by 5 with the arrow keys and shares the difference among the others", () => {
    renderEditor();
    const slider = screen.getByRole("slider", { name: "Weight of Python" });
    act(() => {
      slider.focus();
    });
    fireEvent.keyDown(slider, { key: "ArrowRight" });
    expect(weights()).toEqual([25, 19, 19, 19, 18]);
    expect(total()).toBe("Total 100 of 100");
    fireEvent.keyDown(slider, { key: "ArrowLeft" });
    fireEvent.keyDown(slider, { key: "ArrowLeft" });
    expect(weights()[0]).toBe(15);
    expect(total()).toBe("Total 100 of 100");
  });

  it("takes an exact weight from the box when it is left, not while typing", () => {
    renderEditor();
    const box = screen.getByLabelText("Weight of Postgres, in percent");
    fireEvent.change(box, { target: { value: "4" } });
    expect(weights()).toEqual([20, 4, 20, 20, 20]);
    fireEvent.change(box, { target: { value: "40" } });
    fireEvent.blur(box);
    expect(weights()).toEqual([15, 40, 15, 15, 15]);
    expect(total()).toBe("Total 100 of 100");
  });

  it("takes a weight from the box on Enter without saving, and keeps every other criterion above 0", () => {
    const { requests } = renderEditor();
    const box = screen.getByLabelText("Weight of Testing, in percent");
    fireEvent.change(box, { target: { value: "100" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(weights()).toEqual([1, 1, 1, 96, 1]);
    expect(requests.save).not.toHaveBeenCalled();
  });

  it("adds criteria up to eight, sharing the weights again and moving to the new name", async () => {
    renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Add a criterion" }));
    expect(rows()).toHaveLength(6);
    expect(weights().reduce((sum, weight) => sum + weight, 0)).toBe(100);
    expect(weights().at(-1)).toBe(17);
    expect(screen.getByRole("status", { name: "" }).textContent).toBe("Added criterion 6. The weights were shared again.");
    await waitFor(() => expect(document.activeElement).toBe(within(rows()[5] as HTMLElement).getByLabelText("Name")));
    fireEvent.click(screen.getByRole("button", { name: "Add a criterion" }));
    fireEvent.click(screen.getByRole("button", { name: "Add a criterion" }));
    expect(rows()).toHaveLength(8);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Add a criterion" }).disabled).toBe(true);
    expect(total()).toBe("Total 100 of 100");
  });

  it("removes a criterion, giving its weight to the others, and keeps at least four", async () => {
    renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Remove Testing" }));
    expect(names()).toEqual(["Python", "Postgres", "Distributed systems", "Communication"]);
    expect(weights()).toEqual([25, 25, 25, 25]);
    expect(screen.getByRole("status", { name: "" }).textContent).toBe("Removed Testing. Its weight went to the others.");
    await waitFor(() => expect(document.activeElement).toBe(within(rows()[3] as HTMLElement).getByLabelText("Name")));
    for (const name of names()) {
      expect(screen.getByRole<HTMLButtonElement>("button", { name: `Remove ${name}` }).disabled).toBe(true);
    }
  });

  it("reorders with buttons, says where the criterion went, and keeps the focus on it", async () => {
    renderEditor();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Move Python up" }).disabled).toBe(true);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Move Communication down" }).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Move Postgres up" }));
    expect(names()).toEqual(["Postgres", "Python", "Distributed systems", "Testing", "Communication"]);
    expect(screen.getByRole("status", { name: "" }).textContent).toBe("Moved Postgres to position 1 of 5.");
    // At the top it cannot go further up, so its "down" button takes the focus.
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move Postgres down" })));
    fireEvent.click(screen.getByRole("button", { name: "Move Python down" }));
    expect(names()).toEqual(["Postgres", "Distributed systems", "Python", "Testing", "Communication"]);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move Python down" })));
  });

  it("saves the criteria in order with their ids, and keeps the saved draft", async () => {
    const { requests, onSaved } = renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Move Postgres up" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    const [current, body] = requests.save.mock.calls[0] ?? [];
    expect(current?.id).toBe("rubric-1");
    expect(body?.criteria.map((criterion) => criterion.id)).toEqual(["c2", "c1", "c3", "c4", "c5"]);
    expect(body?.criteria[1]).toEqual({ id: "c1", name: "Python", description: "Evidence of Python in recent work.", weight: 20, must_have: true });
    expect(requests.submit).not.toHaveBeenCalled();
  });

  it("sends a saved, unchanged draft for approval without saving it again", async () => {
    const { requests, onSubmitted } = renderEditor();
    fireEvent.click(screen.getByRole("button", { name: "Send for approval" }));
    await waitFor(() => expect(onSubmitted).toHaveBeenCalledTimes(1));
    expect(requests.save).not.toHaveBeenCalled();
    expect(requests.submit.mock.calls[0]?.[0].id).toBe("rubric-1");
  });

  it("saves a changed draft before sending it, and sends the version the save returned", async () => {
    const { requests, onSubmitted } = renderEditor();
    fireEvent.keyDown(screen.getByRole("slider", { name: "Weight of Python" }), { key: "ArrowRight" });
    fireEvent.click(screen.getByRole("button", { name: "Send for approval" }));
    await waitFor(() => expect(onSubmitted).toHaveBeenCalledTimes(1));
    expect(requests.save).toHaveBeenCalledTimes(1);
    expect(requests.save.mock.calls[0]?.[1].criteria.map((criterion) => criterion.weight)).toEqual([25, 19, 19, 19, 18]);
    expect(requests.submit.mock.calls[0]?.[0].version).toBe(2);
  });

  it("creates a rubric written by hand on its first save, then replaces it on the next", async () => {
    const { requests, onDiscard } = renderEditor({
      record: null,
      initial: { criteria: rubricFormFor(CRITERIA).criteria.map((row) => ({ ...row, id: null })) },
      discard: true,
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(requests.save).toHaveBeenCalledTimes(1));
    expect(requests.save.mock.calls[0]?.[0]).toBeNull();
    expect(requests.save.mock.calls[0]?.[1].criteria.every((criterion) => !("id" in criterion))).toBe(true);
    await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(requests.save).toHaveBeenCalledTimes(2));
    expect(requests.save.mock.calls[1]?.[0]?.id).toBe("rubric-new");
    expect(requests.save.mock.calls[1]?.[1].criteria.map((criterion) => criterion.id)).toEqual(["c-new-0", "c-new-1", "c-new-2", "c-new-3", "c-new-4"]);
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(onDiscard).toHaveBeenCalledTimes(1);
  });

  it("says what is missing before saving an empty rubric", async () => {
    const { requests } = renderEditor({ record: null, initial: emptyRubricForm() });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const firstName = within(rows()[0] as HTMLElement).getByLabelText("Name");
    await waitFor(() => expect(firstName.getAttribute("aria-invalid")).toBe("true"));
    expect(screen.getAllByText("Give the criterion a name of at least 2 characters.")).toHaveLength(5);
    expect(screen.getAllByText("Say what evidence of it looks like, in at least 10 characters.")).toHaveLength(5);
    expect(requests.save).not.toHaveBeenCalled();
  });

  it("refuses two criteria with the same name", async () => {
    const { requests } = renderEditor();
    fireEvent.change(within(rows()[1] as HTMLElement).getByLabelText("Name"), { target: { value: "python" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Another criterion has this name.")).toBeTruthy();
    expect(requests.save).not.toHaveBeenCalled();
  });

  it("puts the API's field problems next to their fields", async () => {
    const problem = new ProblemError({
      type: "urn:verve:problem:rubric-invalid",
      title: "rubric-invalid",
      status: 422,
      detail: "The rubric is not valid.",
      errors: [
        { pointer: "/body/criteria/1/name", detail: "This name reads as a protected trait." },
        { pointer: "/body/criteria", detail: "A rubric needs at least one must-have." },
      ],
    });
    const { onStale } = renderEditor({ save: () => Promise.reject(problem) });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("This name reads as a protected trait.")).toBeTruthy();
    expect(within(rows()[1] as HTMLElement).getByLabelText("Name").getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("alert").textContent).toContain("A rubric needs at least one must-have.");
    expect(onStale).not.toHaveBeenCalled();
  });

  it("reloads the draft when someone else changed it first", async () => {
    const stale = new ProblemError({ type: "urn:verve:problem:precondition-failed", title: "precondition-failed", status: 412, detail: "Stale." });
    const { onStale, onSaved } = renderEditor({ save: () => Promise.reject(stale) });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Someone else saved first.")).toBeTruthy();
    expect(onStale).toHaveBeenCalledTimes(1);
    expect(onSaved).not.toHaveBeenCalled();
  });
});
