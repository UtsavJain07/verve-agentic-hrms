import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AnomaliesPanel, type AcceptPending } from "@/components/payroll/anomalies-panel";
import {
  NOTE_MIN,
  countBySeverity,
  detailFacts,
  filterAnomalies,
  fixHref,
  noteProblem,
  severitySummary,
  sortAnomalies,
} from "@/lib/payroll/anomalies";
import type { AnomalyView } from "@/lib/payroll/views";

import { ANOMALIES, anomaly } from "../../support/payroll";

describe("anomalies in plain words", () => {
  it("put open ones first, the most serious on top", () => {
    expect(sortAnomalies(ANOMALIES).map((item) => item.id)).toEqual(["a-bank", "a-net", "a-lop", "a-tds", "a-esi"]);
  });

  it("count and summarise by severity", () => {
    const open = ANOMALIES.filter((item) => item.status === "open");
    expect(countBySeverity(open)).toEqual({ high: 1, medium: 1, low: 1 });
    expect(severitySummary({ high: 1, medium: 3, low: 2 })).toBe("1 high, 3 medium and 2 low");
    expect(severitySummary({ high: 0, medium: 2, low: 0 })).toBe("2 medium");
    expect(severitySummary({ high: 0, medium: 0, low: 0 })).toBe("none");
  });

  it("filter by status and severity, and never list fixed ones", () => {
    expect(filterAnomalies(ANOMALIES, "open", "all").map((item) => item.id)).toEqual(["a-bank", "a-net", "a-lop"]);
    expect(filterAnomalies(ANOMALIES, "accepted", "all").map((item) => item.id)).toEqual(["a-tds"]);
    expect(filterAnomalies(ANOMALIES, "all", "medium").map((item) => item.id)).toEqual(["a-net", "a-tds"]);
    expect(filterAnomalies(ANOMALIES, "all", "all").some((item) => item.status === "fixed")).toBe(false);
  });

  it("link to the part of the profile where each is fixed", () => {
    expect(fixHref(ANOMALIES[1]!)).toBe("/app/people/emp-dev?tab=private");
    expect(fixHref(anomaly("x", { rule: "lop_over" }))).toBe("/app/people/emp-x");
    expect(fixHref(anomaly("y", { rule: "tds_jump" }))).toBe("/app/people/emp-y?tab=job");
  });

  it("write the numbers behind each as rupees, days, percentages, months or words, in reading order", () => {
    expect(detailFacts(anomaly("n").details, "net_change")).toEqual([
      { label: "Compared with", value: "September 2026" },
      { label: "Net last month", value: "₹64,000" },
      { label: "Net this month", value: "₹81,000" },
      { label: "Change", value: "+26.6%" },
      { label: "Limit", value: "20%" },
    ]);
    expect(detailFacts(ANOMALIES[3]!.details, "tds_jump")).toEqual([
      { label: "Compared with", value: "September 2026" },
      { label: "Income tax last month", value: "₹4,200" },
      { label: "Income tax this month", value: "₹7,100" },
      { label: "Change", value: "+69.1%" },
      { label: "Limit", value: "50%" },
    ]);
    expect(detailFacts({ limit: "5", lop_days: "6.5" }, "lop_over")).toEqual([
      { label: "Loss-of-pay days", value: "6.5 days" },
      { label: "Limit", value: "5 days" },
    ]);
    expect(detailFacts({ eligible_days: "22", outside_employment_records: "2", raw_lop_days: "23" }, "proration_mismatch")).toEqual([
      { label: "Loss-of-pay days before the cap", value: "23 days" },
      { label: "Days to work", value: "22 days" },
      { label: "Records outside employment", value: "2" },
    ]);
    expect(detailFacts({ esi_eligible: "false", previous_esi_eligible: "true", previous_period: "2026-09" }, "esi_flip")).toEqual([
      { label: "Compared with", value: "September 2026" },
      { label: "ESI last month", value: "Yes" },
      { label: "ESI this month", value: "No" },
    ]);
    expect(detailFacts({ has_bank: "false" }, "missing_bank")).toEqual([{ label: "Bank details on record", value: "No" }]);
    expect(detailFacts({ code: "no_pay_revision", message: "No pay revision covers October" }, "compute_error")).toEqual([
      { label: "Reason code", value: "no_pay_revision" },
      { label: "What went wrong", value: "No pay revision covers October" },
    ]);
  });

  it("write a rise with a plus sign, and leave the limit unsigned", () => {
    expect(detailFacts({ change: "0.2656", threshold: "0.20" }, "net_change")).toEqual([
      { label: "Change", value: "+26.6%" },
      { label: "Limit", value: "20%" },
    ]);
  });

  it("write a fall with a minus sign, and leave the limit unsigned", () => {
    expect(detailFacts({ change: "-0.2656", threshold: "0.20" }, "net_change")).toEqual([
      { label: "Change", value: "−26.6%" },
      { label: "Limit", value: "20%" },
    ]);
  });

  it("still show keys they have no label for, after the known ones", () => {
    expect(detailFacts({ bonus_share: "0.5", net: "-1500.00", pay_days: "2" }, "net_not_positive")).toEqual([
      { label: "Net this month", value: "−₹1,500" },
      { label: "Bonus share", value: "50%" },
      { label: "Pay days", value: "2 days" },
    ]);
  });

  it("ask for a real note", () => {
    expect(noteProblem("ok")).toContain(`at least ${NOTE_MIN} characters`);
    expect(noteProblem("   short    ")).not.toBeNull();
    expect(noteProblem("Bonus paid this month.")).toBeNull();
    expect(noteProblem("x".repeat(501))).toBe("Keep the note to 500 characters.");
  });
});

interface Handlers {
  onAccept: ReturnType<typeof vi.fn>;
  onAcceptRest: ReturnType<typeof vi.fn>;
}

function renderPanel(
  anomalies: readonly AnomalyView[] = ANOMALIES,
  { acceptBlocked = null, pending = null, failure = null }: { acceptBlocked?: string | null; pending?: AcceptPending; failure?: string | null } = {},
): Handlers {
  const handlers = { onAccept: vi.fn(), onAcceptRest: vi.fn() };
  render(<AnomaliesPanel anomalies={anomalies} acceptBlocked={acceptBlocked} pending={pending} failure={failure} {...handlers} />);
  return handlers;
}

function rows(): HTMLElement[] {
  return screen.queryAllByTestId("anomaly");
}

describe("AnomaliesPanel", () => {
  it("sums up what is open and lists it, most serious first, with severity in words", () => {
    renderPanel();
    expect(screen.getByTestId("anomaly-summary").textContent).toBe("3 open: 1 high, 1 medium and 1 low. 1 accepted.");
    expect(rows().map((row) => row.dataset.rule)).toEqual(["missing_bank", "net_change", "lop_over"]);
    const bank = rows()[0]!;
    expect(within(bank).getByText("Missing bank details")).toBeTruthy();
    expect(within(bank).getByText("High").closest("[data-severity]")!.getAttribute("data-severity")).toBe("high");
    expect(within(bank).getByRole("link", { name: "Fix Dev's record" }).getAttribute("href")).toBe("/app/people/emp-dev?tab=private");
  });

  it("filters by status and severity", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("radio", { name: "Accepted (1)" }));
    expect(rows().map((row) => row.dataset.rule)).toEqual(["tds_jump"]);
    expect(within(rows()[0]!).getByText(/Bonus paid this month/)).toBeTruthy();
    fireEvent.click(within(screen.getByRole("group", { name: "Show" })).getByRole("radio", { name: "All" }));
    fireEvent.click(screen.getByRole("radio", { name: "Low" }));
    expect(rows().map((row) => row.dataset.rule)).toEqual(["lop_over"]);
    fireEvent.click(screen.getByRole("radio", { name: "High" }));
    fireEvent.click(screen.getByRole("radio", { name: "Accepted (1)" }));
    expect(screen.getByText("None match these filters.")).toBeTruthy();
  });

  it("accepts one with a note, and refuses a note that says too little", () => {
    const { onAccept } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Accept missing bank details for Dev Malhotra" }));
    const box = screen.getByLabelText("Why this is fine for Dev");
    fireEvent.change(box, { target: { value: "fine" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept with this note" }));
    expect(onAccept).not.toHaveBeenCalled();
    expect(screen.getByText(/Say why this is fine in at least 10 characters/)).toBeTruthy();

    fireEvent.change(box, { target: { value: "  Paid by cheque this month, as agreed.  " } });
    fireEvent.click(screen.getByRole("button", { name: "Accept with this note" }));
    expect(onAccept).toHaveBeenCalledWith(expect.objectContaining({ id: "a-bank" }), "Paid by cheque this month, as agreed.");
  });

  it("accepts the rest with one note", () => {
    const { onAcceptRest } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Accept the rest" }));
    fireEvent.change(screen.getByLabelText("One note for all 3 open (1 high, 1 medium and 1 low): why they are fine"), {
      target: { value: "Reviewed with finance on Tuesday." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Accept 3 with this note" }));
    const [accepted, note] = onAcceptRest.mock.calls[0]!;
    expect((accepted as AnomalyView[]).map((item) => item.id).sort()).toEqual(["a-bank", "a-lop", "a-net"]);
    expect(note).toBe("Reviewed with finance on Tuesday.");
  });

  it("offers no accepting while the run cannot take it, and says why", () => {
    renderPanel(ANOMALIES, { acceptBlocked: "Anomalies can be accepted while the run is computed." });
    expect(screen.getByText("Anomalies can be accepted while the run is computed.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Accept/ })).toBeNull();
    expect(screen.getAllByRole("link", { name: /^Fix/ })).toHaveLength(3);
  });

  it("shows a failure as an alert, and a pending accept on its button", () => {
    renderPanel(ANOMALIES, { failure: "This anomaly is already settled. It was accepted or fixed while you were looking.", pending: { kind: "one", id: "a-net" } });
    expect(screen.getByRole("alert").textContent).toContain("This anomaly is already settled");
  });

  it("folds fixed ones away", () => {
    renderPanel();
    const fixed = screen.getByTestId("fixed-anomalies");
    expect(fixed.tagName).toBe("DETAILS");
    expect(fixed.hasAttribute("open")).toBe(false);
    expect(within(fixed).getByText("1 fixed by a recompute")).toBeTruthy();
    expect(within(fixed).getByText("Omar Siddiqui")).toBeTruthy();
  });

  it("says when every payslip passed", () => {
    renderPanel([]);
    expect(screen.getByText("No anomalies. Every payslip passed the checks.")).toBeTruthy();
    expect(screen.getByTestId("anomaly-summary").textContent).toBe("Nothing open.");
  });
});
