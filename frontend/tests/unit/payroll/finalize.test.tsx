import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import FinalizeDialog, { STAMP_HOLD_MS, type FinalizeDialogProps } from "@/components/payroll/finalize-dialog";
import { Stamp } from "@/components/verve/stamp";
import { confirmationText, confirmsPeriod, fourEyesSentence, isPreparer, stillOpen } from "@/lib/payroll/finalize";
import { isOutOfDate, payrollFailureText } from "@/lib/payroll/problems";
import { ProblemError } from "@/lib/problem";

import { ANOMALIES, MEERA, ROHAN, RUN_TOTALS } from "../../support/payroll";

vi.mock("motion/react", () => import("../../support/motion"));

function problem(slug: string, status: number, detail?: string): ProblemError {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status, detail });
}

describe("the four-eyes rule", () => {
  it("knows who prepared a run", () => {
    expect(isPreparer({ computedBy: MEERA, submittedBy: MEERA }, MEERA.id)).toBe(true);
    expect(isPreparer({ computedBy: MEERA, submittedBy: ROHAN }, ROHAN.id)).toBe(true);
    expect(isPreparer({ computedBy: MEERA, submittedBy: MEERA }, ROHAN.id)).toBe(false);
    expect(isPreparer({ computedBy: MEERA, submittedBy: MEERA }, null)).toBe(false);
  });

  it("states the rule with names, and the viewer as you", () => {
    expect(fourEyesSentence({ computedBy: MEERA, submittedBy: MEERA }, ROHAN.id)).toBe(
      "Meera Iyer computed and submitted this run; another HR user must finalize it.",
    );
    expect(fourEyesSentence({ computedBy: MEERA, submittedBy: MEERA }, MEERA.id)).toBe(
      "You computed and submitted this run; another HR user must finalize it.",
    );
    expect(fourEyesSentence({ computedBy: MEERA, submittedBy: ROHAN }, null)).toBe(
      "Meera Iyer computed this run and Rohan Kulkarni submitted it; an HR user who did neither must finalize it.",
    );
    expect(fourEyesSentence({ computedBy: MEERA, submittedBy: ROHAN }, ROHAN.id)).toBe(
      "Meera Iyer computed this run and you submitted it; an HR user who did neither must finalize it.",
    );
    expect(fourEyesSentence({ computedBy: MEERA, submittedBy: null }, null)).toBe("Meera Iyer computed this run; another HR user must finalize it.");
    expect(fourEyesSentence({ computedBy: null, submittedBy: null }, null)).toBe("Whoever computes or submits a run cannot finalize it; another HR user must.");
  });

  it("takes the month typed as words or as its number", () => {
    expect(confirmationText("2026-10")).toBe("October 2026");
    for (const typed of ["October 2026", " october   2026 ", "Oct 2026", "2026-10"]) {
      expect(confirmsPeriod(typed, "2026-10")).toBe(true);
    }
    for (const typed of ["", "October", "2026-11", "November 2026"]) {
      expect(confirmsPeriod(typed, "2026-10")).toBe(false);
    }
  });

  it("lists what is still open, most serious first", () => {
    expect(stillOpen(ANOMALIES).map((item) => item.id)).toEqual(["a-bank", "a-net", "a-lop"]);
  });
});

describe("payroll failures", () => {
  it("are explained in plain words, with the API's own detail when it has one", () => {
    expect(payrollFailureText(problem("four-eyes", 403))).toBe(
      "Someone else must finalize this run. The person who computed or submitted a run cannot also finalize it.",
    );
    expect(payrollFailureText(problem("open-anomalies", 409, "1 high anomaly is open."))).toBe("Some checks still need a look. 1 high anomaly is open.");
    expect(payrollFailureText(problem("rules-changed", 409))).toBe(
      "The payroll rules have changed. The run was computed under an earlier rules file. Compute it again before going on.",
    );
    expect(payrollFailureText(new Error("boom"))).toBe("Something went wrong. Nothing was changed. Try again in a moment.");
  });

  it("tell when the page holds an old copy", () => {
    expect(isOutOfDate(problem("precondition-failed", 412))).toBe(true);
    expect(isOutOfDate(problem("payroll-run-state", 409))).toBe(true);
    expect(isOutOfDate(problem("four-eyes", 403))).toBe(false);
  });
});

const OPEN_MEDIUM_AND_LOW = ANOMALIES.filter((item) => item.severity !== "high");

function props(overrides: Partial<FinalizeDialogProps> = {}): FinalizeDialogProps {
  return {
    period: "2026-10",
    preparers: { computedBy: MEERA, submittedBy: MEERA },
    viewerId: ROHAN.id,
    totals: RUN_TOTALS,
    anomalies: OPEN_MEDIUM_AND_LOW,
    pending: false,
    done: false,
    failure: null,
    onConfirm: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
}

describe("FinalizeDialog", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("states the rule with names, what goes out and what is still open", () => {
    render(<FinalizeDialog {...props()} />);
    const dialog = screen.getByRole("dialog", { name: "Finalize October 2026" });
    expect(within(dialog).getByText("Finalizing releases 240 payslips and locks the run for good.")).toBeTruthy();
    expect(screen.getByTestId("four-eyes").textContent).toBe(
      "Meera Iyer computed and submitted this run; another HR user must finalize it. You did neither, so you can.",
    );
    expect(within(screen.getByTestId("run-totals")).getByText("₹2,27,50,000")).toBeTruthy();
    const open = screen.getByTestId("finalize-anomalies");
    expect(within(open).getByText("These 2 anomalies go out with the run as they are:")).toBeTruthy();
    expect(within(open).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Medium severityNet pay changed sharplyAnika Rao",
      "Low severityLong loss of payFarhan Ali",
    ]);
  });

  it("asks for the month before finalizing", () => {
    const onConfirm = vi.fn();
    render(<FinalizeDialog {...props({ onConfirm })} />);
    const box = screen.getByLabelText("Type October 2026 to confirm");
    expect(document.activeElement).toBe(box);
    fireEvent.change(box, { target: { value: "September 2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Finalize October 2026" }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByText("Type October 2026 to finalize this run.")).toBeTruthy();

    fireEvent.change(box, { target: { value: "october 2026" } });
    fireEvent.click(screen.getByRole("button", { name: "Finalize October 2026" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("only explains the rule to whoever prepared the run", () => {
    const onClose = vi.fn();
    render(<FinalizeDialog {...props({ viewerId: MEERA.id, onClose })} />);
    expect(screen.getByTestId("four-eyes").textContent).toBe("You computed and submitted this run; another HR user must finalize it.");
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: /Finalize October/ })).toBeNull();
    // The header's close button and the footer's both close it.
    fireEvent.click(screen.getAllByRole("button", { name: "Close" }).at(-1)!);
    expect(onClose).toHaveBeenCalled();
  });

  it("waits for totals and anomalies, and says when none are open", () => {
    const { rerender } = render(<FinalizeDialog {...props({ totals: null, anomalies: null })} />);
    expect(screen.getByText("Finalizing releases the payslips and locks the run for good.")).toBeTruthy();
    expect(screen.queryByTestId("run-totals")).toBeNull();
    rerender(<FinalizeDialog {...props({ anomalies: [] })} />);
    expect(screen.getByText("No anomalies were raised.")).toBeTruthy();
  });

  it("shows why finalizing failed", () => {
    render(<FinalizeDialog {...props({ failure: "Someone else must finalize this run. The person who computed or submitted a run cannot also finalize it." })} />);
    expect(screen.getByRole("alert").textContent).toContain("Someone else must finalize this run");
  });

  it("stamps the run once finalized, then closes on its own", () => {
    vi.useFakeTimers();
    const onClose = vi.fn();
    const { rerender } = render(<FinalizeDialog {...props({ onClose, pending: true })} />);
    expect(screen.getByRole("button", { name: "Finalizing…" }).hasAttribute("disabled")).toBe(true);
    rerender(<FinalizeDialog {...props({ onClose, done: true })} />);
    expect(screen.getByTestId("stamp").textContent).toBe("Finalized");
    expect(screen.getByTestId("stamp").getAttribute("data-decision")).toBe("finalize");
    expect(screen.getByText("October 2026 is finalized. Its payslips are out.")).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
    act(() => {
      vi.advanceTimersByTime(STAMP_HOLD_MS);
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("Stamp", () => {
  const classesOf = (element: HTMLElement) => element.className.split(/\s+/);

  it("has a finalized look of its own: a wider jade seal with a double rule", () => {
    render(<Stamp decision="finalize" />);
    const stamp = screen.getByTestId("stamp");
    expect(stamp.textContent).toBe("Finalized");
    expect(stamp.getAttribute("data-decision")).toBe("finalize");
    expect(stamp.getAttribute("aria-hidden")).toBe("true");
    expect(classesOf(stamp)).toEqual(expect.arrayContaining(["w-72", "border-double", "border-jade", "text-jade", "whitespace-nowrap"]));
  });

  it("keeps the approval looks as they were", () => {
    const { rerender } = render(<Stamp decision="approve" />);
    expect(screen.getByTestId("stamp").textContent).toBe("Approved");
    expect(classesOf(screen.getByTestId("stamp"))).toEqual(expect.arrayContaining(["w-56", "border-4", "border-jade", "text-jade"]));
    expect(classesOf(screen.getByTestId("stamp"))).not.toContain("border-double");

    rerender(<Stamp decision="reject" />);
    expect(screen.getByTestId("stamp").textContent).toBe("Rejected");
    expect(screen.getByTestId("stamp").getAttribute("data-decision")).toBe("reject");
    expect(classesOf(screen.getByTestId("stamp"))).toEqual(expect.arrayContaining(["w-56", "border-4", "border-vermilion", "text-vermilion"]));
  });
});
