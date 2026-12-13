import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import SchedulerDrawer, { type SchedulerDrawerProps } from "@/components/recruiting/interviews/scheduler-drawer";
import type { Absence, EmployeeCard } from "@/lib/api/types";
import { ProblemError } from "@/lib/problem";
import { newSchedulerForm, type SchedulerForm } from "@/lib/recruiting/interviews";

import { person } from "../../support/approvals";
import { NOW, OFFICES, TODAY, absence, panelist } from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** Who the availability says is away; every test starts with nobody. */
let away: Absence[] = [];

const DIRECTORY: EmployeeCard[] = [person("Kabir Shah"), person("Kavya Menon", { status: "exited" }), person("Priya Nair"), person("Arjun Mehta")];

beforeEach(() => {
  away = [];
  api.GET.mockImplementation((path: string, init: { params: { query: { q?: string } } }) => {
    if (path === "/availability") {
      return answer(away);
    }
    if (path === "/people") {
      const query = (init.params.query.q ?? "").toLowerCase();
      return answer({ items: DIRECTORY.filter((card) => card.name.toLowerCase().includes(query)) });
    }
    return answer(null, 404);
  });
});

/** Monday 14 December at 10:30 IST for an hour, by video, with Priya and Arjun on the panel. */
function form(overrides: Partial<SchedulerForm> = {}): SchedulerForm {
  return {
    kind: "technical",
    date: "2026-12-14",
    start: "10:30",
    minutes: 60,
    mode: "video",
    locationId: "loc-blr",
    panel: [panelist("Priya Nair"), panelist("Arjun Mehta")],
    ...overrides,
  };
}

function renderDrawer(props: Partial<SchedulerDrawerProps> = {}) {
  const onSubmit = vi.fn<(form: SchedulerForm) => Promise<unknown>>(() => Promise.resolve());
  const onClose = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SchedulerDrawer
        purpose="schedule"
        candidateName="Devika Rao"
        initial={form()}
        offices={OFFICES}
        today={TODAY}
        now={NOW}
        onSubmit={onSubmit}
        onClose={onClose}
        {...props}
      />
    </QueryClientProvider>,
  );
  const dialog = screen.getByRole("dialog");
  const member = (name: string) => within(dialog).getAllByTestId("panel-member").find((row) => within(row).queryByText(name) !== null)!;
  const submit = () => fireEvent.click(within(dialog).getByRole("button", { name: props.purpose === "reschedule" ? "Move interview" : "Schedule interview" }));
  return { dialog, member, submit, onSubmit, onClose };
}

/** A form control by its label. */
function field(container: HTMLElement, label: string): HTMLInputElement | HTMLSelectElement {
  return within(container).getByLabelText<HTMLInputElement | HTMLSelectElement>(label);
}

function availabilityDays(): string[] {
  return api.GET.mock.calls.filter(([path]) => path === "/availability").map(([, init]) => `${init.params.query.from}..${init.params.query.to}`);
}

describe("the scheduler", () => {
  it("is about the candidate, in India Standard Time", () => {
    const { dialog } = renderDrawer();
    expect(screen.getByRole("dialog", { name: "Schedule an interview" })).toBe(dialog);
    expect(dialog.textContent).toContain("With Devika Rao. Times are India Standard Time.");
    expect(field(dialog, "Start (IST)").value).toBe("10:30");
    expect(field(dialog, "Day").value).toBe("2026-12-14");
  });

  it("reads the slot back with its zone as it changes", () => {
    const { dialog } = renderDrawer();
    const preview = within(dialog).getByTestId("slot-preview");
    expect(preview.textContent).toBe("Mon 14 Dec, 10:30–11:30 IST");

    fireEvent.change(field(dialog, "Length"), { target: { value: "45" } });
    expect(preview.textContent).toBe("Mon 14 Dec, 10:30–11:15 IST");

    fireEvent.change(field(dialog, "Start (IST)"), { target: { value: "17:45" } });
    expect(preview.textContent).toBe("Mon 14 Dec, 17:45–18:30 IST");

    fireEvent.change(field(dialog, "Day"), { target: { value: "" } });
    expect(preview.textContent).toBe("Choose a day and a start time.");
  });

  it("offers start times every quarter hour, and a moved interview's own", () => {
    const { dialog } = renderDrawer({ purpose: "reschedule", initial: form({ start: "10:10", minutes: 50 }) });
    const starts = within(field(dialog, "Start (IST)")).getAllByRole("option").map((option) => option.textContent);
    expect(starts.slice(0, 2)).toEqual(["07:00", "07:15"]);
    expect(starts).toContain("10:10");
    const lengths = within(field(dialog, "Length")).getAllByRole("option").map((option) => option.textContent);
    expect(lengths).toEqual(["30 minutes", "45 minutes", "50 minutes", "1 hour", "1 hour 30 minutes", "2 hours", "3 hours", "4 hours"]);
  });

  it("shows each person's leave that day beside them, and whether it overlaps", async () => {
    away = [absence("Priya Nair", "2026-12-14", "2026-12-14", { half_day_end: true, status: "pending" })];
    const { dialog, member } = renderDrawer();

    await within(member("Priya Nair")).findByText("On leave in the morning, not approved yet. Overlaps this interview.");
    expect(within(member("Arjun Mehta")).queryByTestId("leave-note")).toBeNull();
    expect(availabilityDays()).toEqual(["2026-12-14..2026-12-14"]);

    // An afternoon slot clears the overlap, without asking again.
    fireEvent.change(field(dialog, "Start (IST)"), { target: { value: "14:00" } });
    expect(within(member("Priya Nair")).getByTestId("leave-note").textContent).toBe("On leave in the morning, not approved yet.");
    expect(availabilityDays()).toHaveLength(1);

    // Another day asks about that day.
    fireEvent.change(field(dialog, "Day"), { target: { value: "2026-12-15" } });
    await waitFor(() => expect(availabilityDays()).toEqual(["2026-12-14..2026-12-14", "2026-12-15..2026-12-15"]));
    await waitFor(() => expect(within(dialog).queryByTestId("leave-note")).toBeNull());
  });

  it("says when leave could not be checked, and still lets the panel be chosen", async () => {
    api.GET.mockImplementation((path: string) =>
      path === "/availability" ? answer({ type: "about:blank", title: "Down", status: 503 }, 503) : answer(null, 404),
    );
    const { dialog } = renderDrawer();
    await within(dialog).findByText("Leave for that day could not be checked just now.");
    expect(within(dialog).queryByText("Checking who is on leave that day…")).toBeNull();
  });

  it("adds people from the directory, never someone who has left or is already on it", async () => {
    const { dialog } = renderDrawer({ initial: form({ panel: [panelist("Priya Nair")] }) });
    const search = field(dialog, "Add someone else");

    fireEvent.change(search, { target: { value: "Ka" } });
    const matches = await within(dialog).findByRole("list", { name: "Matching people" });
    expect(within(matches).getAllByRole("button")).toHaveLength(1);
    expect(within(matches).queryByText("Kavya Menon")).toBeNull();

    fireEvent.click(within(matches).getByRole("button", { name: /Kabir Shah/ }));
    const panel = within(dialog).getByRole("list", { name: "The panel" });
    expect(within(panel).getAllByTestId("panel-member").map((row) => row.textContent)).toEqual([
      expect.stringContaining("Priya Nair"),
      expect.stringContaining("Kabir Shah"),
    ]);
    expect(search.value).toBe("");

    fireEvent.change(search, { target: { value: "Priya" } });
    await within(dialog).findByText("No one matches “Priya”.");
  });

  it("holds five people at most", () => {
    const five = ["Priya Nair", "Arjun Mehta", "Meera Iyer", "Rohan Das", "Kabir Shah"].map((name) => panelist(name));
    const { dialog } = renderDrawer({ initial: form({ panel: five }) });
    within(dialog).getByText("The panel is full: a panel has at most 5 people.");
    expect(within(dialog).queryByRole("searchbox")).toBeNull();
  });

  it("takes focus to the search box when someone leaves the panel", async () => {
    const { dialog } = renderDrawer();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove Arjun Mehta from the panel" }));
    expect(within(dialog).queryByText("Arjun Mehta")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(field(dialog, "Add someone else")));
  });

  it("checks the form before sending, and takes focus to the first problem", () => {
    const { dialog, submit, onSubmit } = renderDrawer({
      initial: { ...newSchedulerForm({ today: TODAY, kind: "screening_call", locationId: "" }), mode: "onsite" },
    });
    submit();
    within(dialog).getByText("Choose the office for an interview there.");
    within(dialog).getByText("Add at least one person to the panel.");
    expect(document.activeElement).toBe(field(dialog, "Office"));
    expect(onSubmit).not.toHaveBeenCalled();

    fireEvent.change(field(dialog, "Office"), { target: { value: "loc-pune" } });
    submit();
    expect(within(dialog).queryByText("Choose the office for an interview there.")).toBeNull();
    expect(document.activeElement).toBe(field(dialog, "Add the panel"));
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("refuses a time the API's clock has passed", () => {
    const { dialog, submit, onSubmit } = renderDrawer({ initial: form({ date: TODAY, start: "09:45" }) });
    submit();
    within(dialog).getByText("That time has passed. Choose a later one.");
    expect(document.activeElement).toBe(field(dialog, "Start (IST)"));
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("sends the form, and says so while it is on its way", async () => {
    let settle: () => void = () => {};
    const { dialog, submit, onSubmit } = renderDrawer();
    onSubmit.mockImplementation(() => new Promise<void>((resolve) => (settle = resolve)));

    fireEvent.click(within(dialog).getByRole("radio", { name: "At the office" }));
    fireEvent.change(field(dialog, "Office"), { target: { value: "loc-pune" } });
    submit();

    expect(onSubmit).toHaveBeenCalledWith(form({ mode: "onsite", locationId: "loc-pune" }));
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Scheduling…" }).disabled).toBe(true);
    await act(async () => settle());
    expect(within(dialog).getByRole<HTMLButtonElement>("button", { name: "Schedule interview" }).disabled).toBe(false);
  });

  it("explains a refused slot or panel in Verve's words", async () => {
    const { dialog, submit, onSubmit } = renderDrawer();
    onSubmit.mockRejectedValue(
      new ProblemError({ type: "urn:verve:problem:interview-slot", title: "Unprocessable", status: 422, detail: "The interview must start in the future." }),
    );
    submit();
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("Choose another time. The interview must start in the future.");
  });

  it("puts a refusal about one field beside that field", async () => {
    const { dialog, submit, onSubmit } = renderDrawer({ initial: form({ mode: "onsite", locationId: "loc-pune" }) });
    onSubmit.mockRejectedValue(
      new ProblemError({
        type: "urn:verve:problem:validation",
        title: "Invalid request",
        status: 422,
        errors: [{ pointer: "/body/location_id", detail: "That office is closed for interviews." }],
      }),
    );
    submit();
    await within(dialog).findByText("That office is closed for interviews.");
    expect(field(dialog, "Office").getAttribute("aria-invalid")).toBe("true");
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it("moves an interview, keeping its kind and everyone whose scorecard is in", async () => {
    const { dialog, member, submit, onSubmit } = renderDrawer({ purpose: "reschedule", lockedPanel: [panelist("Priya Nair").id] });
    expect(screen.getByRole("dialog", { name: "Move the interview" })).toBe(dialog);
    expect(field(dialog, "Kind of interview").disabled).toBe(true);
    within(dialog).getByText("The kind stays when an interview moves.");

    expect(within(member("Priya Nair")).queryByRole("button")).toBeNull();
    expect(member("Priya Nair").textContent).toContain("Their scorecard is in, so they stay on the panel.");
    within(member("Arjun Mehta")).getByRole("button", { name: "Remove Arjun Mehta from the panel" });

    fireEvent.change(field(dialog, "Day"), { target: { value: "2026-12-16" } });
    submit();
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith(form({ date: "2026-12-16" })));
  });

  it("closes from its own button", () => {
    const { dialog, onClose } = renderDrawer();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalled();
  });
});
