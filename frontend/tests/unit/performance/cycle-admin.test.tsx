import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CycleAdmin } from "@/components/performance/cycle-admin";
import CycleDialog, { type CycleRequests } from "@/components/performance/cycle-dialog";
import { cycleDates } from "@/lib/performance/cycles";
import { toCycleView } from "@/lib/performance/mappers";
import type { CycleView } from "@/lib/performance/types";
import { ProblemError } from "@/lib/problem";

import { cycleSource } from "../../support/talent";

const closed = toCycleView(cycleSource("c-h1-2026", { name: "H1 2026", kind: "h1", status: "closed", ...cycleDates("h1", 2026) }));
const active = toCycleView(cycleSource("c-h2-2026"));
const draft = toCycleView(cycleSource("c-h1-2027", { name: "H1 2027", kind: "h1", year: 2027, status: "draft", ...cycleDates("h1", 2027) }));

function adminProps(cycles: readonly CycleView[] = [closed, draft, active]) {
  return {
    cycles,
    onNew: vi.fn(),
    onEdit: vi.fn(),
    onActivate: vi.fn().mockResolvedValue(undefined),
    onCloseCycle: vi.fn().mockResolvedValue(undefined),
  };
}

describe("the cycle list", () => {
  it("lists the cycles newest first, each with the step it is ready for", () => {
    render(<CycleAdmin {...adminProps()} />);
    const rows = screen.getAllByTestId("cycle");
    expect(rows.map((row) => within(row).getByRole("heading").textContent)).toEqual(["H1 2027", "H2 2026", "H1 2026"]);

    const [next, current, past] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(within(next).getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual(["Edit H1 2027", "Start H1 2027"]);
    expect(within(current).getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual(["Close H2 2026"]);
    expect(within(past).queryByRole("button")).toBeNull();
    expect(within(past).getByText("Closed")).toBeTruthy();
    expect(within(current).getByText("15 Dec 2026")).toBeTruthy();
  });

  it("invites HR to create the first cycle", () => {
    const props = adminProps([]);
    render(<CycleAdmin {...props} />);
    expect(screen.getByText("No review cycles yet. Create the first one.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "New cycle" });
    fireEvent.click(button);
    expect(props.onNew).toHaveBeenCalledWith(button);
  });

  it("opens a draft for editing from its own button", () => {
    const props = adminProps();
    render(<CycleAdmin {...props} />);
    const button = screen.getByRole("button", { name: "Edit H1 2027" });
    fireEvent.click(button);
    expect(props.onEdit).toHaveBeenCalledWith(draft, button);
  });

  it("starts a cycle only after a confirmation, then puts focus on its heading", async () => {
    const props = adminProps();
    const { rerender } = render(<CycleAdmin {...props} />);

    fireEvent.click(screen.getByRole("button", { name: "Start H1 2027" }));
    let dialog = screen.getByRole("alertdialog", { name: "Start H1 2027?" });
    expect(within(dialog).getByText(/Everyone active who joined by 30 Jun 2027 gets a review/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(props.onActivate).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Start H1 2027" }));
    dialog = screen.getByRole("alertdialog", { name: "Start H1 2027?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start the cycle" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(props.onActivate).toHaveBeenCalledWith(draft);

    const started = { ...draft, status: "active" as const, version: 2 };
    rerender(<CycleAdmin {...props} cycles={[closed, started, active]} />);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "H1 2027" })));
    expect(screen.getByRole("button", { name: "Close H1 2027" })).toBeTruthy();
  });

  it("keeps the confirmation open with the reason when closing fails", async () => {
    const props = adminProps();
    props.onCloseCycle.mockRejectedValue(
      new ProblemError({ type: "urn:verve:problem:cycle-state", title: "The cycle is not active", status: 409, detail: "H2 2026 is already closed." }),
    );
    render(<CycleAdmin {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Close H2 2026" }));
    const dialog = screen.getByRole("alertdialog", { name: "Close H2 2026?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close the cycle" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain("H2 2026 is already closed.");
    expect(props.onCloseCycle).toHaveBeenCalledWith(active);
    expect(screen.getByRole("alertdialog")).toBe(dialog);
  });
});

function dialogProps(cycle: CycleView | null, requests: Partial<CycleRequests> = {}) {
  return {
    cycle,
    cycles: [closed, active],
    today: "2026-12-10",
    requests: { create: vi.fn().mockResolvedValue(undefined), update: vi.fn().mockResolvedValue(undefined), ...requests },
    onSaved: vi.fn(),
    onClose: vi.fn(),
  };
}

function valueOf(label: string): string {
  return (screen.getByLabelText(label) as HTMLInputElement).value;
}

describe("the cycle dialog", () => {
  it("suggests the half after the newest cycle, with its usual due dates, and says when it runs", () => {
    render(<CycleDialog {...dialogProps(null)} />);
    expect(screen.getByRole("dialog", { name: "New review cycle" })).toBeTruthy();
    expect((screen.getByRole("radio", { name: "H1 (January to June)" }) as HTMLInputElement).checked).toBe(true);
    expect(valueOf("Year")).toBe("2027");
    expect(valueOf("Name")).toBe("H1 2027");
    expect([valueOf("Self reviews due"), valueOf("Manager reviews due")]).toEqual(["2027-06-15", "2027-06-30"]);
    // The half's own dates follow from it, so they are said rather than asked for.
    expect(screen.queryByLabelText("Starts")).toBeNull();
    expect(screen.getByText("Runs 1 Jan 2027 to 30 Jun 2027.")).toBeTruthy();
  });

  it("follows the half and year with the dates, and with the name until it is renamed", () => {
    render(<CycleDialog {...dialogProps(null)} />);
    fireEvent.click(screen.getByRole("radio", { name: "H2 (July to December)" }));
    expect(valueOf("Name")).toBe("H2 2027");
    expect(valueOf("Self reviews due")).toBe("2027-12-15");
    expect(screen.getByText("Runs 1 Jul 2027 to 31 Dec 2027.")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Second half review" } });
    fireEvent.change(screen.getByLabelText("Year"), { target: { value: "2028" } });
    expect(valueOf("Name")).toBe("Second half review");
    expect(valueOf("Manager reviews due")).toBe("2028-12-31");
    expect(screen.getByText("Runs 1 Jul 2028 to 31 Dec 2028.")).toBeTruthy();
  });

  it("creates the cycle with the year as a number", async () => {
    const props = dialogProps(null);
    render(<CycleDialog {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Create cycle" }));
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("H1 2027", true));
    expect(props.requests.create).toHaveBeenCalledWith({ name: "H1 2027", kind: "h1", year: 2027, self_due: "2027-06-15", manager_due: "2027-06-30" });
  });

  it("checks the order of the dates before sending", async () => {
    const props = dialogProps(null);
    render(<CycleDialog {...props} />);
    fireEvent.change(screen.getByLabelText("Manager reviews due"), { target: { value: "2027-06-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Create cycle" }));
    expect(await screen.findByText("Manager reviews are due on or after the self reviews.")).toBeTruthy();
    expect(props.requests.create).not.toHaveBeenCalled();
  });

  it("puts a clash with an existing half year on the year", async () => {
    const props = dialogProps(null, {
      create: vi.fn().mockRejectedValue(new ProblemError({ type: "urn:verve:problem:conflict", title: "Conflict", status: 409 })),
    });
    render(<CycleDialog {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Create cycle" }));
    expect(await screen.findByText("There is already a cycle for this half year.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Year"));
    expect(props.onSaved).not.toHaveBeenCalled();
  });

  it("puts the API's field problems on their fields", async () => {
    const props = dialogProps(null, {
      create: vi.fn().mockRejectedValue(
        new ProblemError({
          type: "urn:verve:problem:validation",
          title: "Invalid",
          status: 422,
          errors: [{ pointer: "/body/self_due", detail: "Self reviews are due inside the cycle." }],
        }),
      ),
    });
    render(<CycleDialog {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Create cycle" }));
    expect(await screen.findByText("Self reviews are due inside the cycle.")).toBeTruthy();
    expect(screen.getByLabelText("Self reviews due").getAttribute("aria-invalid")).toBe("true");
  });

  it("edits a draft's dates only, and sends only what changed", async () => {
    const props = dialogProps(draft);
    render(<CycleDialog {...props} />);
    expect(screen.getByRole("dialog", { name: "Edit H1 2027" })).toBeTruthy();
    expect(screen.getByText("First half (January to June), 2027")).toBeTruthy();
    expect(screen.queryByLabelText("Year")).toBeNull();

    fireEvent.change(screen.getByLabelText("Self reviews due"), { target: { value: "2027-06-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith("H1 2027", false));
    expect(props.requests.update).toHaveBeenCalledWith(draft, { self_due: "2027-06-20" });
  });

  it("closes without a request when nothing changed", async () => {
    const props = dialogProps(draft);
    render(<CycleDialog {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
    expect(props.requests.update).not.toHaveBeenCalled();
  });

  it("says when someone else changed the cycle first", async () => {
    const onStale = vi.fn();
    const props = {
      ...dialogProps(draft, { update: vi.fn().mockRejectedValue(new ProblemError({ type: "urn:verve:problem:precondition-failed", title: "Stale", status: 412 })) }),
      onStale,
    };
    render(<CycleDialog {...props} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "First half 2027" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Someone else saved first");
    expect(onStale).toHaveBeenCalled();
  });
});
