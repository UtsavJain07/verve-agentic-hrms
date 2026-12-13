import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TemplateCard } from "@/components/onboarding/template-card";
import TemplateDialog, { type TemplateRequests } from "@/components/onboarding/template-dialog";
import TaskNoteDialog from "@/components/onboarding/task-note-dialog";
import TemplateTaskDialog, { type TemplateTaskRequests } from "@/components/onboarding/template-task-dialog";
import { toChecklistView, toTemplateView } from "@/lib/onboarding/mappers";
import type { TemplateView } from "@/lib/onboarding/types";
import { ProblemError } from "@/lib/problem";

import { checklistSource, DEPARTMENTS, joinerTemplateSource, leaverTemplateSource } from "../../support/onboarding";

const leavers = toTemplateView(leaverTemplateSource());
const joiners = toTemplateView(joinerTemplateSource());

function problem(status: number, slug: string, detail = "The API refused this in a test.") {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: "Refused", status, detail });
}

function valueOf(label: string): string {
  return (screen.getByLabelText(label) as HTMLInputElement).value;
}

describe("a template card", () => {
  it("shows who the template is for and its tasks in order, with owners and due days", () => {
    render(<TemplateCard template={leavers} />);
    const card = screen.getByTestId("template-card");

    expect(within(card).getByRole("heading", { level: 2, name: "Everyone leaving" })).toBeTruthy();
    expect(within(card).getByText("Offboarding · Every department · Every employment type")).toBeTruthy();
    const tasks = within(card).getAllByTestId("template-task");
    expect(tasks.map((task) => task.querySelector("p")?.textContent)).toEqual(["Return the laptop", "Turn the sign-in off", "Final settlement"]);
    expect(within(tasks[0]!).getByText("On the last working day")).toBeTruthy();
    expect(within(tasks[1]!).getByText("1 day after the last working day")).toBeTruthy();
    expect(within(tasks[1]!).getByText("IT")).toBeTruthy();
    expect(within(tasks[1]!).getByText("Turns the sign-in off")).toBeTruthy();
    expect(within(tasks[2]!).queryByText("Turns the sign-in off")).toBeNull();
    // Without handlers it is a record only.
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
  });

  it("hands each button's template, task and trigger to the page, and marks a switched-off template", () => {
    const handlers = { onEdit: vi.fn(), onAddTask: vi.fn(), onEditTask: vi.fn(), onRemoveTask: vi.fn() };
    render(<TemplateCard template={{ ...joiners, active: false }} {...handlers} />);

    expect(screen.getByText("Switched off")).toBeTruthy();
    expect(screen.getByText("Onboarding · Engineering · Full time")).toBeTruthy();
    expect(screen.getByText("3 days before the joining day")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit template “Engineering joiners”" }));
    expect(handlers.onEdit).toHaveBeenCalledWith(expect.objectContaining({ id: joiners.id }), expect.any(HTMLButtonElement));
    fireEvent.click(screen.getByRole("button", { name: "Add a task to “Engineering joiners”" }));
    expect(handlers.onAddTask).toHaveBeenCalledTimes(1);
    const remove = screen.getByRole("button", { name: "Remove task “Pair on a first change”" });
    fireEvent.click(remove);
    expect(handlers.onRemoveTask).toHaveBeenCalledWith(expect.objectContaining({ id: joiners.id }), joiners.tasks[1], remove);
    fireEvent.click(screen.getByRole("button", { name: "Edit task “Set up the laptop”" }));
    expect(handlers.onEditTask).toHaveBeenCalledWith(expect.objectContaining({ id: joiners.id }), joiners.tasks[0], expect.any(HTMLButtonElement));
  });

  it("says when a template has no tasks yet", () => {
    render(<TemplateCard template={{ ...joiners, tasks: [] }} />);
    expect(screen.getByText("No tasks yet. Checklists made from it get nothing until it has some.")).toBeTruthy();
  });
});

function templateProps(template: TemplateView | null, requests: Partial<TemplateRequests> = {}) {
  return {
    template,
    departments: DEPARTMENTS,
    requests: { create: vi.fn().mockResolvedValue({}), update: vi.fn().mockResolvedValue({}), ...requests },
    onSaved: vi.fn(),
    onStale: vi.fn(),
    onClose: vi.fn(),
  };
}

describe("the template dialog", () => {
  it("checks the name before sending anything", async () => {
    const props = templateProps(null);
    render(<TemplateDialog {...props} />);
    expect(screen.getByRole("dialog", { name: "New template" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Create template" }));
    expect(await screen.findByText("Give the template a name of at least 3 characters.")).toBeTruthy();
    expect(props.requests.create).not.toHaveBeenCalled();
  });

  it("makes a template for one department and employment type", async () => {
    const props = templateProps(null);
    render(<TemplateDialog {...props} />);

    fireEvent.click(screen.getByRole("radio", { name: "Leaving" }));
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: DEPARTMENTS[1]!.id } });
    fireEvent.change(screen.getByLabelText("Employment type"), { target: { value: "intern" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " Design interns leaving " } });
    fireEvent.click(screen.getByRole("button", { name: "Create template" }));

    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("Design interns leaving", true));
    expect(props.requests.create).toHaveBeenCalledWith({ name: "Design interns leaving", kind: "offboarding", department_id: DEPARTMENTS[1]!.id, employment_type: "intern" });
  });

  it("puts a clash with an existing template on the department", async () => {
    const props = templateProps(null, { create: vi.fn().mockRejectedValue(problem(409, "template-exists")) });
    render(<TemplateDialog {...props} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Everyone joining" } });
    fireEvent.click(screen.getByRole("button", { name: "Create template" }));

    expect(await screen.findByText("There is a template for this kind of checklist, department and employment type already. Edit that one instead.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Department"));
    expect(props.onSaved).not.toHaveBeenCalled();
  });

  it("renames a template or switches it off, its scope fixed", async () => {
    const props = templateProps(joiners);
    render(<TemplateDialog {...props} />);

    expect(screen.getByTestId("template-scope").textContent).toBe("Onboarding · Engineering · Full time");
    expect(screen.queryByLabelText("Department")).toBeNull();
    expect(valueOf("Name")).toBe("Engineering joiners");
    fireEvent.click(screen.getByRole("checkbox", { name: "Use for new checklists" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("Engineering joiners", false));
    expect(props.requests.update).toHaveBeenCalledWith(joiners, { active: false });
  });

  it("closes without a request when nothing changed, and reloads after someone else saved first", async () => {
    const unchanged = templateProps(joiners);
    const { unmount } = render(<TemplateDialog {...unchanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(unchanged.onClose).toHaveBeenCalled());
    expect(unchanged.requests.update).not.toHaveBeenCalled();
    unmount();

    const stale = templateProps(joiners, { update: vi.fn().mockRejectedValue(problem(412, "precondition-failed")) });
    render(<TemplateDialog {...stale} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Engineers joining" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Someone else saved first.")).toBeTruthy();
    expect(stale.onStale).toHaveBeenCalled();
  });
});

function taskProps(template: TemplateView, task: TemplateView["tasks"][number] | null, requests: Partial<TemplateTaskRequests> = {}) {
  return {
    template,
    task,
    requests: { add: vi.fn().mockResolvedValue({}), update: vi.fn().mockResolvedValue({}), ...requests },
    onSaved: vi.fn(),
    onClose: vi.fn(),
  };
}

describe("the template task dialog", () => {
  it("adds a task with its day counted from the last working day", async () => {
    const props = taskProps(leavers, null);
    render(<TemplateTaskDialog {...props} />);
    expect(screen.getByRole("dialog", { name: "New task" })).toBeTruthy();
    expect(screen.getByTestId("due-offset").textContent).toBe("Due on the last working day.");

    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Collect the badge" } });
    fireEvent.change(screen.getByLabelText("Whose task"), { target: { value: "hr" } });
    fireEvent.click(screen.getByRole("radio", { name: "After" }));
    expect(screen.getByTestId("due-offset").textContent).toBe("Enter how many days after the last working day.");
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "2" } });
    expect(screen.getByTestId("due-offset").textContent).toBe("Due 2 days after the last working day.");
    fireEvent.click(screen.getByRole("button", { name: "Add task" }));

    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("Collect the badge", true));
    expect(props.requests.add).toHaveBeenCalledWith(leavers, { title: "Collect the badge", description: null, owner_role: "hr", due_offset_days: 2, action: null });
  });

  it("checks the days before sending", async () => {
    const props = taskProps(joiners, null);
    render(<TemplateTaskDialog {...props} />);
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Order a desk" } });
    fireEvent.click(screen.getByRole("radio", { name: "Before" }));
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: "Add task" }));

    expect(await screen.findByText("Enter from 1 to 90 days before the day.")).toBeTruthy();
    expect(props.requests.add).not.toHaveBeenCalled();
  });

  it("offers the sign-in task only on an IT task of an offboarding template, once per template", () => {
    const { unmount } = render(<TemplateTaskDialog {...taskProps(joiners, null)} />);
    fireEvent.change(screen.getByLabelText("Whose task"), { target: { value: "it" } });
    expect(screen.queryByRole("checkbox")).toBeNull();
    unmount();

    render(<TemplateTaskDialog {...taskProps(leavers, null)} />);
    expect(screen.queryByRole("checkbox")).toBeNull();
    fireEvent.change(screen.getByLabelText("Whose task"), { target: { value: "it" } });
    const checkbox = screen.getByRole("checkbox", { name: "Verve ticks this when it turns the sign-in off" }) as HTMLInputElement;
    expect(checkbox.disabled).toBe(true);
    expect(screen.getByText("Another task of this template does this already: a template has one at most.")).toBeTruthy();
  });

  it("edits the sign-in task itself, sending only what changed", async () => {
    const signIn = leavers.tasks[1]!;
    const props = taskProps(leavers, signIn);
    render(<TemplateTaskDialog {...props} />);

    const checkbox = screen.getByRole("checkbox", { name: "Verve ticks this when it turns the sign-in off" }) as HTMLInputElement;
    expect([checkbox.checked, checkbox.disabled]).toEqual([true, false]);
    expect(valueOf("Days")).toBe("1");
    fireEvent.change(screen.getByLabelText("Description (optional)"), { target: { value: "Then check the audit log." } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("Turn the sign-in off", false));
    expect(props.requests.update).toHaveBeenCalledWith(signIn, { description: "Then check the audit log." });
  });

  it("shows the API's field problems on the fields", async () => {
    const refusal = new ProblemError({
      type: "urn:verve:problem:template-invalid",
      title: "Refused",
      status: 422,
      errors: [{ pointer: "/body/due_offset_days", detail: "Tasks fall due from 90 days before to 180 days after the day." }],
    });
    const props = taskProps(joiners, joiners.tasks[0]!, { update: vi.fn().mockRejectedValue(refusal) });
    render(<TemplateTaskDialog {...props} />);
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Tasks fall due from 90 days before to 180 days after the day.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Days"));
    expect(props.onSaved).not.toHaveBeenCalled();
  });
});

describe("the task note dialog", () => {
  const task = toChecklistView(checklistSource()).tasks[1]!;

  function noteProps(mode: "complete" | "skip", send = vi.fn().mockResolvedValue({})) {
    return { mode, task, send, onDone: vi.fn(), onStale: vi.fn(), onClose: vi.fn() };
  }

  it("asks why before skipping, then sends the note", async () => {
    const props = noteProps("skip");
    render(<TaskNoteDialog {...props} />);
    expect(screen.getByRole("dialog", { name: "Skip this task" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Skip task" }));
    expect(await screen.findByText("Say why this task is not needed.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Why it is not needed"));
    expect(props.send).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Why it is not needed"), { target: { value: " Signed on paper at the office. " } });
    fireEvent.click(screen.getByRole("button", { name: "Skip task" }));
    await waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(props.send).toHaveBeenCalledWith("Signed on paper at the office.");
  });

  it("completes without a note", async () => {
    const props = noteProps("complete");
    render(<TaskNoteDialog {...props} />);
    expect(screen.getByText("Collect the signed documents")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Complete task" }));
    await waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(props.send).toHaveBeenCalledWith(null);
  });

  it("explains a refusal, and reloads the checklist when the task changed underneath", async () => {
    const send = vi
      .fn()
      .mockRejectedValueOnce(problem(409, "task-state", "This task is done already."))
      .mockRejectedValueOnce(problem(412, "precondition-failed"));
    const props = noteProps("complete", send);
    render(<TaskNoteDialog {...props} />);

    fireEvent.click(screen.getByRole("button", { name: "Complete task" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe("Refused. This task is done already.");
    expect(props.onStale).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Complete task" }));
    await waitFor(() => expect(props.onStale).toHaveBeenCalled());
    expect(props.onDone).not.toHaveBeenCalled();
  });
});
