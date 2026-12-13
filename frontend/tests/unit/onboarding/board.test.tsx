import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BoardFiltersBar } from "@/components/onboarding/board-filters";
import { ChecklistBoard } from "@/components/onboarding/checklist-board";
import { ChecklistTile } from "@/components/onboarding/checklist-tile";
import { MyTasks } from "@/components/onboarding/my-tasks";
import { DEFAULT_BOARD_FILTERS } from "@/lib/onboarding/board";
import { toChecklistCardView, toMyTaskView } from "@/lib/onboarding/mappers";

import {
  CHECKLIST_ID,
  checklistCardSource,
  LEAVER,
  LEAVER_CHECKLIST_ID,
  MANAGER,
  myTaskSource,
  taskSource,
  TODAY,
} from "../../support/onboarding";

const joining = toChecklistCardView(checklistCardSource());
const leaving = toChecklistCardView(
  checklistCardSource({
    id: LEAVER_CHECKLIST_ID,
    kind: "offboarding",
    employee: LEAVER,
    anchor_date: "2027-01-08",
    done: 0,
    total: 3,
    overdue: 0,
    next_task: taskSource({ title: "Return the laptop", due_on: "2027-01-08" }),
  }),
);

describe("a checklist tile", () => {
  it("shows whose checklist it is, linking to it, with the ring, the day, the overdue count and the next task", () => {
    render(<ChecklistTile checklist={joining} today={TODAY} />);
    const tile = screen.getByTestId("checklist-tile");

    expect(within(tile).getByRole("heading", { level: 3, name: "Nikhil Rao" })).toBeTruthy();
    expect(within(tile).getByRole("link", { name: "Nikhil Rao" }).getAttribute("href")).toBe(`/app/onboarding/${CHECKLIST_ID}`);
    expect(within(tile).getByText("Backend Engineer · Engineering")).toBeTruthy();
    expect(within(tile).getByText("Onboarding")).toBeTruthy();
    expect(within(tile).getByTestId("checklist-progress").textContent).toBe("2 of 7 tasks closed");
    expect(within(tile).getByText("Joined 4 Jan 2027")).toBeTruthy();
    expect(within(tile).getByTestId("overdue").textContent).toBe("3 overdue");
    expect(within(tile).getByTestId("next-task").textContent).toBe("Next taskSet up the laptopDue 4 Jan 2027");
    // The ring's own figures are for the eye; the sentence beside it is what is read out.
    expect(within(tile).getByText("2/7").getAttribute("aria-hidden")).toBe("true");
  });

  it("leaves out what does not apply, and says when nothing is left", () => {
    const { rerender } = render(<ChecklistTile checklist={leaving} today={TODAY} />);
    expect(screen.getByText("Offboarding")).toBeTruthy();
    expect(screen.getByText("Last working day 8 Jan 2027")).toBeTruthy();
    expect(screen.queryByTestId("overdue")).toBeNull();
    expect(screen.queryByText("In progress")).toBeNull();

    rerender(<ChecklistTile checklist={{ ...joining, status: "completed", done: 7, overdue: 0, nextTask: null }} today={TODAY} />);
    expect(screen.getByText("Completed")).toBeTruthy();
    expect(screen.getByTestId("next-task").textContent).toBe("Every task is closed.");

    rerender(<ChecklistTile checklist={{ ...leaving, status: "cancelled", nextTask: null }} today={TODAY} />);
    expect(screen.getByText("Cancelled")).toBeTruthy();
    expect(screen.getByTestId("next-task").textContent).toBe("Stopped before every task was closed.");
  });
});

describe("the board", () => {
  it("lists a tile per checklist", () => {
    render(<ChecklistBoard checklists={[joining, leaving]} today={TODAY} emptyText="Nothing here." />);
    const board = screen.getByRole("list", { name: "Checklists" });
    expect(within(board).getAllByTestId("checklist-tile").map((tile) => tile.dataset.checklistId)).toEqual([CHECKLIST_ID, LEAVER_CHECKLIST_ID]);
  });

  it("says so when the filters match nothing", () => {
    render(<ChecklistBoard checklists={[]} today={TODAY} emptyText="No checklist is in progress." />);
    expect(screen.getByTestId("board-empty").textContent).toBe("No checklist is in progress.");
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("filters by joining or leaving, and by status", () => {
    const onChange = vi.fn();
    render(<BoardFiltersBar filters={DEFAULT_BOARD_FILTERS} onChange={onChange} />);
    expect((screen.getByRole("radio", { name: "Everyone" }) as HTMLInputElement).checked).toBe(true);

    fireEvent.click(screen.getByRole("radio", { name: "Leaving" }));
    expect(onChange).toHaveBeenLastCalledWith({ kind: "offboarding", status: "active" });

    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "completed" } });
    expect(onChange).toHaveBeenLastCalledWith({ kind: "all", status: "completed" });
  });
});

describe("my tasks", () => {
  it("lists the viewer's open tasks, each leading to its checklist, overdue ones marked", () => {
    const tasks = [
      toMyTaskView(myTaskSource()),
      toMyTaskView(
        myTaskSource({
          id: "0193a7c2-0000-7000-8000-0000000f0002",
          title: "Return the laptop",
          owner_role: "manager",
          assignee: MANAGER,
          due_on: "2027-01-08",
          overdue: false,
          checklist_id: LEAVER_CHECKLIST_ID,
          kind: "offboarding",
          employee: LEAVER,
        }),
      ),
    ];
    render(<MyTasks tasks={tasks} today={TODAY} />);

    const section = screen.getByRole("region", { name: "My tasks" });
    expect(within(section).getByTestId("my-tasks-count").textContent).toBe("2 open");
    const [first, second] = within(section).getAllByRole("listitem");
    expect(within(first!).getByRole("link", { name: "Collect the signed documents" }).getAttribute("href")).toBe(`/app/onboarding/${CHECKLIST_ID}`);
    expect(within(first!).getByText("Nikhil Rao · Onboarding · for HR")).toBeTruthy();
    expect(within(first!).getByTestId("overdue").textContent).toBe("Overdue");
    expect(within(second!).getByRole("link", { name: "Return the laptop" }).getAttribute("href")).toBe(`/app/onboarding/${LEAVER_CHECKLIST_ID}`);
    expect(within(second!).getByText("Ananya Iyer · Offboarding")).toBeTruthy();
    expect(within(second!).queryByTestId("overdue")).toBeNull();
  });

  it("says when nothing is waiting", () => {
    render(<MyTasks tasks={[]} today={TODAY} />);
    expect(screen.getByRole("heading", { level: 2, name: "My tasks" })).toBeTruthy();
    expect(screen.getByText("Nothing is waiting for you.")).toBeTruthy();
  });
});
