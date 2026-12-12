import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import GoalDrawer, { type GoalRequests } from "@/components/performance/goal-drawer";
import { GoalCard } from "@/components/performance/goal-card";
import { GoalsByPerson, groupByOwner } from "@/components/performance/goal-list";
import { toCycleView, toGoalView, toPersonView } from "@/lib/performance/mappers";
import { ProblemError } from "@/lib/problem";

import { cycleSource, employee, goalSource, keyResultSource } from "../../support/talent";

const cycle = toCycleView(cycleSource("cycle-h2-2026"));
const goal = toGoalView(
  goalSource("g1", {
    key_results: [keyResultSource("kr-1", { title: "Questions answered within a day", start_value: "0", target_value: "10", current_value: "5", progress: "50" })],
    progress: "50",
  }),
  new Map([["cycle-h2-2026", "H2 2026"]]),
);

describe("a goal card", () => {
  it("shows the goal, its status in words and its progress", () => {
    render(<GoalCard goal={goal} />);
    const card = screen.getByRole("article", { name: "Make payroll questions rare" });
    expect(within(card).getByText("Active")).toBeTruthy();
    expect(within(card).getByText("H2 2026")).toBeTruthy();
    expect(within(card).getByTestId("goal-progress").textContent).toBe("50%");
    expect(within(card).getByRole("list", { name: /Key results of/ }).textContent).toContain("5 questions of 10 questions");
    expect(within(card).queryByRole("button")).toBeNull();
  });

  it("points out an active goal past its due date", () => {
    render(<GoalCard goal={goal} today="2027-01-02" />);
    expect(screen.getByText("(overdue)")).toBeTruthy();
  });

  it("checks in a key result: checks the value, sends it, then gives focus back", async () => {
    const onCheckIn = vi.fn().mockResolvedValue(undefined);
    render(<GoalCard goal={goal} onCheckIn={onCheckIn} />);

    fireEvent.click(screen.getByRole("button", { name: "Check in on Questions answered within a day" }));
    const input = screen.getByLabelText("Where “Questions answered within a day” stands now");
    expect(document.activeElement).toBe(input);
    expect((input as HTMLInputElement).value).toBe("5");

    fireEvent.change(input, { target: { value: "seven" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("Enter a number with at most two decimals, such as 12.5.")).toBeTruthy();
    expect(onCheckIn).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: "7.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText(/stands now/)).toBeNull());
    expect(onCheckIn).toHaveBeenCalledWith(goal, goal.keyResults[0], 7.5);
    // Focus goes back once the row has closed its editor (an effect after that render).
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Check in on Questions answered within a day" })));
  });

  it("says why a check-in failed and keeps the editor open", async () => {
    const onCheckIn = vi.fn().mockRejectedValue(new ProblemError({ type: "urn:verve:problem:precondition-failed", title: "Stale", status: 412 }));
    render(<GoalCard goal={goal} onCheckIn={onCheckIn} />);
    fireEvent.click(screen.getByRole("button", { name: /Check in on/ }));
    fireEvent.change(screen.getByLabelText(/stands now/), { target: { value: "6" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/This changed while you were looking/)).toBeTruthy();
    expect(screen.getByLabelText(/stands now/)).toBeTruthy();
  });

  it("takes no check-ins once done, and offers editing to those who may", () => {
    const onEdit = vi.fn();
    render(<GoalCard goal={{ ...goal, status: "done" }} onEdit={onEdit} onCheckIn={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Check in/ })).toBeNull();
    const edit = screen.getByRole("button", { name: "Edit goal “Make payroll questions rare”" });
    fireEvent.click(edit);
    expect(onEdit).toHaveBeenCalledWith(expect.objectContaining({ id: "g1" }), edit);
  });
});

describe("a team's goals", () => {
  const arjun = toGoalView(goalSource("g2", { employee: employee("Arjun Mehta"), title: "Hire two engineers" }));
  const priyaAgain = toGoalView(goalSource("g3", { title: "Write the onboarding guide" }));

  it("groups goals by person, people by name", () => {
    expect(groupByOwner([goal, arjun, priyaAgain]).map((group) => [group.person.name, group.goals.map((item) => item.id)])).toEqual([
      ["Arjun Mehta", ["g2"]],
      ["Priya Nair", ["g1", "g3"]],
    ]);
  });

  it("heads each person's section, with their goals one level below", () => {
    render(<GoalsByPerson goals={[goal, arjun]} empty="No goals yet." />);
    expect(screen.getByRole("heading", { level: 2, name: "Arjun Mehta" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Hire two engineers" })).toBeTruthy();
  });

  it("says so when there is nothing to show", () => {
    render(<GoalsByPerson goals={[]} empty="Your team has no goals in this cycle yet." />);
    expect(screen.getByText("Your team has no goals in this cycle yet.")).toBeTruthy();
  });
});

describe("the goal drawer", () => {
  const priya = toPersonView(employee("Priya Nair"));

  function fakeRequests(overrides: Partial<GoalRequests> = {}): GoalRequests {
    return {
      createGoal: vi.fn().mockResolvedValue({ id: "g-new", version: 1 }),
      updateGoal: vi.fn().mockResolvedValue({ id: "g1", version: 2 }),
      createKeyResult: vi.fn().mockResolvedValue({ id: "kr-new", version: 1 }),
      updateKeyResult: vi.fn().mockResolvedValue({ id: "kr-1", version: 2 }),
      ...overrides,
    };
  }

  function open(requests: GoalRequests, existing: typeof goal | null = null) {
    const onSaved = vi.fn();
    render(
      <GoalDrawer
        goal={existing}
        owners={[priya]}
        defaultOwnerId={priya.id}
        cycles={[cycle]}
        defaultCycleId={cycle.id}
        requests={requests}
        onSaved={onSaved}
        onClose={vi.fn()}
      />,
    );
    const dialog = screen.getByRole("dialog");
    const field = (label: string) => within(dialog).getByLabelText(label) as HTMLInputElement;
    const save = () => fireEvent.click(within(dialog).getByTestId("save-goal"));
    return { dialog, field, save, onSaved };
  }

  it("adds a goal, then its key results, in that order", async () => {
    const requests = fakeRequests();
    const { field, save, onSaved } = open(requests);
    fireEvent.change(field("Goal"), { target: { value: "Ship the payslip explainer" } });
    fireEvent.change(field("Key result 1"), { target: { value: "Explainer live for everyone" } });
    fireEvent.change(field("Target"), { target: { value: "1" } });
    save();

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("g-new", true));
    expect(requests.createGoal).toHaveBeenCalledWith({
      employee_id: priya.id,
      title: "Ship the payslip explainer",
      description: null,
      cycle_id: cycle.id,
      due_on: null,
    });
    expect(requests.createKeyResult).toHaveBeenCalledWith("g-new", { title: "Explainer live for everyone", start_value: "0", target_value: "1", unit: null });
    expect(requests.updateGoal).not.toHaveBeenCalled();
  });

  it("shows a key result's problem on its row, and trying again never adds the goal twice", async () => {
    const createKeyResult = vi
      .fn()
      .mockRejectedValueOnce(
        new ProblemError({
          type: "urn:verve:problem:validation-failed",
          title: "Validation failed",
          status: 422,
          errors: [{ pointer: "/body/title", detail: "Name the result, not the task." }],
        }),
      )
      .mockResolvedValueOnce({ id: "kr-new", version: 1 });
    const requests = fakeRequests({ createKeyResult });
    const { dialog, field, save, onSaved } = open(requests);
    fireEvent.change(field("Goal"), { target: { value: "Ship the payslip explainer" } });
    fireEvent.change(field("Key result 1"), { target: { value: "Work on it" } });
    fireEvent.change(field("Target"), { target: { value: "1" } });
    save();

    expect(await within(dialog).findByText("Name the result, not the task.")).toBeTruthy();
    expect(within(dialog).getByRole("alert").textContent).toContain("The goal is saved, but not every key result");

    fireEvent.change(field("Key result 1"), { target: { value: "Explainer live for everyone" } });
    save();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("g-new", true));
    expect(requests.createGoal).toHaveBeenCalledTimes(1);
    expect(createKeyResult).toHaveBeenCalledTimes(2);
  });

  it("sends only what changed on an existing goal", async () => {
    const requests = fakeRequests();
    const { field, save, onSaved } = open(requests, goal);
    expect(field("Key result 1").value).toBe("Questions answered within a day");
    fireEvent.change(field("Goal"), { target: { value: "Make payroll questions rarer" } });
    save();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("g1", false));
    expect(requests.updateGoal).toHaveBeenCalledWith("g1", 1, { title: "Make payroll questions rarer" });
    expect(requests.createKeyResult).not.toHaveBeenCalled();
    expect(requests.updateKeyResult).not.toHaveBeenCalled();
  });

  it("checks the form before sending anything", async () => {
    const requests = fakeRequests();
    const { dialog, save } = open(requests);
    save();
    expect(await within(dialog).findByText("Name the goal in at least 3 characters.")).toBeTruthy();
    expect(requests.createGoal).not.toHaveBeenCalled();
  });
});
