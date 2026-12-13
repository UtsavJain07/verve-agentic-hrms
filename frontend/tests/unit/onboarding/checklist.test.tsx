import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ChecklistHeader } from "@/components/onboarding/checklist-header";
import { TaskGroups } from "@/components/onboarding/task-groups";
import { toChecklistView } from "@/lib/onboarding/mappers";

import { checklistSource, leaverChecklistSource, TODAY } from "../../support/onboarding";

const joining = toChecklistView(checklistSource());
const leaving = toChecklistView(leaverChecklistSource());

function buttonsOf(row: HTMLElement): string[] {
  return within(row)
    .queryAllByRole("button")
    .map((button) => button.textContent ?? "");
}

function rowOf(title: string): HTMLElement {
  const row = screen.getAllByTestId("task-row").find((candidate) => within(candidate).queryByText(title, { selector: "p" }));
  if (!row) {
    throw new Error(`No task "${title}"`);
  }
  return row;
}

describe("the checklist's header", () => {
  it("shows whose checklist it is, its kind, status and day, and the tasks closed so far", () => {
    render(<ChecklistHeader checklist={joining} today={TODAY} />);
    const header = screen.getByRole("region", { name: "Nikhil Rao" });

    expect(within(header).getByRole("heading", { level: 2, name: "Nikhil Rao" })).toBeTruthy();
    expect(within(header).getByText("Backend Engineer · Engineering")).toBeTruthy();
    expect(within(header).getByText("Onboarding")).toBeTruthy();
    expect(within(header).getByText("In progress")).toBeTruthy();
    expect(within(header).getByText("Joined 4 Jan 2027")).toBeTruthy();
    expect(within(header).getByTestId("checklist-progress").textContent).toBe("2 of 7 tasks closed");
    expect(within(header).getByTestId("overdue").textContent).toBe("3 overdue");
  });

  it("says when it was completed, or that it stopped", () => {
    const { rerender } = render(<ChecklistHeader checklist={{ ...joining, status: "completed", completedAt: "2027-02-03T09:00:00Z" }} today={TODAY} />);
    expect(screen.getByText("Completed on 3 Feb 2027")).toBeTruthy();

    rerender(<ChecklistHeader checklist={{ ...leaving, status: "cancelled" }} today={TODAY} />);
    expect(screen.getByText("Cancelled")).toBeTruthy();
    expect(screen.getByText("Stopped early: its tasks stay as they were, for the record.")).toBeTruthy();
  });
});

describe("the checklist's tasks", () => {
  it("are grouped by owner, HR first and the person last under their name, each group in due-date order", () => {
    render(<TaskGroups checklist={joining} today={TODAY} />);
    const groups = screen.getAllByTestId("task-group");

    expect(groups.map((group) => group.dataset.owner)).toEqual(["hr", "it", "manager", "employee"]);
    expect(groups.map((group) => within(group).getByRole("heading", { level: 3 }).textContent)).toEqual(["HR", "IT", "Manager", "Nikhil Rao"]);
    expect(within(groups[0]!).getByText("1 of 3 closed")).toBeTruthy();
    expect(within(groups[0]!).getAllByTestId("task-row").map((row) => row.dataset.status)).toEqual(["done", "open", "open"]);
    expect(within(groups[3]!).getAllByTestId("task-row").map((row) => row.querySelector("p[id]")?.textContent)).toEqual(["Add a profile photo", "Read the handbook"]);
  });

  it("show due days, owners, overdue marks, who closed a task and their note", () => {
    render(<TaskGroups checklist={joining} today={TODAY} />);

    expect(within(rowOf("Collect the signed documents")).getByText("Due yesterday")).toBeTruthy();
    expect(within(rowOf("Collect the signed documents")).getByTestId("overdue")).toBeTruthy();
    expect(within(rowOf("Read the handbook")).queryByTestId("overdue")).toBeNull();
    expect(within(rowOf("Set up the laptop")).getByText("Any admin")).toBeTruthy();
    expect(within(rowOf("Set up the laptop")).getByText("A laptop with the usual tools, ready on the desk.")).toBeTruthy();
    expect(within(rowOf("Plan the first week")).getByText("Dev Malhotra")).toBeTruthy();
    expect(within(rowOf("Send the welcome email")).getByText("Done by Asha Pillai on 1 Jan 2027")).toBeTruthy();
    const skipped = rowOf("Add a profile photo");
    expect(within(skipped).getByText("Skipped")).toBeTruthy();
    expect(within(skipped).getByText("Taken at the office on the first day.").tagName).toBe("BLOCKQUOTE");
    expect(screen.getAllByTestId("overdue")).toHaveLength(3);
  });

  it("offer complete, skip and reopen where the API allows each", () => {
    render(<TaskGroups checklist={joining} today={TODAY} onComplete={vi.fn()} onReopen={vi.fn()} onSkip={vi.fn()} />);

    expect(buttonsOf(rowOf("Collect the signed documents"))).toEqual(["Complete", "Skip"]);
    expect(buttonsOf(rowOf("Plan the first week"))).toEqual(["Skip"]);
    expect(buttonsOf(rowOf("Send the welcome email"))).toEqual(["Reopen"]);
    // Closed, and the API says this viewer may not reopen it.
    expect(buttonsOf(rowOf("Add a profile photo"))).toEqual([]);
  });

  it("hand the task and its button to the page, and offer no skip where the API allows none", () => {
    const onComplete = vi.fn();
    const onSkip = vi.fn();
    const onReopen = vi.fn();
    const noSkips = { ...joining, tasks: joining.tasks.map((task) => ({ ...task, canSkip: false })) };
    render(<TaskGroups checklist={noSkips} today={TODAY} onComplete={onComplete} onReopen={onReopen} onSkip={onSkip} />);

    expect(screen.queryByRole("button", { name: /^Skip/ })).toBeNull();
    const complete = screen.getByRole("button", { name: "Complete “Collect the signed documents”" });
    fireEvent.click(complete);
    expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ title: "Collect the signed documents", version: 1 }), complete);
    fireEvent.click(screen.getByRole("button", { name: "Reopen “Send the welcome email”" }));
    expect(onReopen).toHaveBeenCalledWith(expect.objectContaining({ status: "done" }), expect.any(HTMLButtonElement));
  });

  it("leave the task Verve ticks itself, and a cancelled checklist, without buttons", () => {
    const { rerender } = render(<TaskGroups checklist={leaving} today={TODAY} onComplete={vi.fn()} onSkip={vi.fn()} />);
    const signIn = rowOf("Turn the sign-in off");
    expect(buttonsOf(signIn)).toEqual([]);
    expect(within(signIn).getByText("Verve ticks this itself when it turns the sign-in off, the night after the last working day.")).toBeTruthy();
    expect(buttonsOf(rowOf("Return the laptop"))).toEqual(["Complete", "Skip"]);
    expect(screen.getAllByTestId("task-group").map((group) => within(group).getByRole("heading").textContent)).toEqual(["HR", "IT", "Ananya Iyer"]);

    rerender(<TaskGroups checklist={{ ...leaving, status: "cancelled" }} today={TODAY} onComplete={vi.fn()} onSkip={vi.fn()} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("show the request on its way", () => {
    const task = joining.tasks[1]!;
    render(<TaskGroups checklist={joining} today={TODAY} onComplete={vi.fn()} onSkip={vi.fn()} pendingTaskId={task.id} />);
    expect((screen.getByRole("button", { name: `Complete “${task.title}”` }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Complete “Thirty-day check-in”" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("say so when there are none", () => {
    render(<TaskGroups checklist={{ ...joining, tasks: [] }} today={TODAY} />);
    expect(screen.getByText("This checklist has no tasks.")).toBeTruthy();
  });
});
