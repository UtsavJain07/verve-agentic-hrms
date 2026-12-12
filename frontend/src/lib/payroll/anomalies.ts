import type { BulkAnomalyResult } from "@/lib/api/types";
import { profileTabHref, type ProfileTab } from "@/lib/people/profile-tabs";
import { describeProblem } from "@/lib/problem-messages";
import { formatDays } from "@/lib/time/leave";

import { formatRupees } from "./money";
import { isPeriod, periodLabel } from "./period";
import type { AnomalyRule, AnomalyStatus, AnomalyView, Severity, SeverityCounts } from "./views";

/*
 * Anomalies in plain words: what each rule means, how serious it is, the
 * numbers behind it, and where to fix it. The rules and their thresholds
 * live in the payroll rules file on the server; nothing here decides whether
 * something is an anomaly.
 */

export const RULE_TITLES: Record<AnomalyRule, string> = {
  net_change: "Net pay changed sharply",
  net_not_positive: "Net pay is zero or less",
  lop_over: "Long loss of pay",
  tds_jump: "Income tax jumped",
  esi_flip: "ESI eligibility changed",
  missing_bank: "Missing bank details",
  proration_mismatch: "Days do not add up",
  compute_error: "Could not be computed",
};

export const RULE_EXPLANATIONS: Record<AnomalyRule, string> = {
  net_change: "Net pay moved a lot since last month, and no pay revision explains it.",
  net_not_positive: "Deductions take all of this month's pay.",
  lop_over: "More days of loss of pay than the rules expect in a month.",
  tds_jump: "Income tax rose sharply since last month.",
  esi_flip: "ESI applies this month but not last month, or the other way round.",
  missing_bank: "There is no bank account on record, so the pay has nowhere to go.",
  proration_mismatch: "Attendance or leave falls outside the employment dates, or loss of pay is more than the days to work.",
  compute_error: "No payslip could be worked out from these records. Accepting it leaves this person out of the run.",
};

export const SEVERITY_LABELS: Record<Severity, string> = {
  high: "High",
  medium: "Medium",
  low: "Low",
};

export const SEVERITY_TONES: Record<Severity, "danger" | "warning" | "neutral"> = {
  high: "danger",
  medium: "warning",
  low: "neutral",
};

const SEVERITY_RANK: Record<Severity, number> = { high: 0, medium: 1, low: 2 };

/** Accepting an anomaly takes a note: why it is fine. The API's limits. */
export const NOTE_MIN = 10;
export const NOTE_MAX = 500;

/** What is wrong with a note, or null when it will do. */
export function noteProblem(note: string): string | null {
  const length = note.trim().length;
  if (length < NOTE_MIN) {
    return `Say why this is fine in at least ${NOTE_MIN} characters. The finalizer reads it.`;
  }
  if (length > NOTE_MAX) {
    return `Keep the note to ${NOTE_MAX} characters.`;
  }
  return null;
}

/** Open first, the most serious at the top, then by name; accepted and fixed ones after. */
export function sortAnomalies(anomalies: readonly AnomalyView[]): AnomalyView[] {
  const statusRank: Record<AnomalyStatus, number> = { open: 0, accepted: 1, fixed: 2 };
  return [...anomalies].sort(
    (a, b) =>
      statusRank[a.status] - statusRank[b.status] ||
      SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity] ||
      a.employee.name.localeCompare(b.employee.name),
  );
}

export function countBySeverity(anomalies: readonly AnomalyView[]): SeverityCounts {
  const counts = { high: 0, medium: 0, low: 0 };
  for (const anomaly of anomalies) {
    counts[anomaly.severity] += 1;
  }
  return counts;
}

export type StatusFilter = "open" | "accepted" | "all";
export type SeverityFilter = Severity | "all";

/** The anomalies a filter shows; fixed ones are never among them (they sit apart, folded away). */
export function filterAnomalies(anomalies: readonly AnomalyView[], status: StatusFilter, severity: SeverityFilter): AnomalyView[] {
  return sortAnomalies(
    anomalies.filter(
      (anomaly) =>
        anomaly.status !== "fixed" &&
        (status === "all" || anomaly.status === status) &&
        (severity === "all" || anomaly.severity === severity),
    ),
  );
}

/** "1 high, 3 medium and 2 low", leaving out the severities with none. */
export function severitySummary(counts: SeverityCounts): string {
  const parts = (["high", "medium", "low"] as const).filter((severity) => counts[severity] > 0).map((severity) => `${counts[severity]} ${severity}`);
  if (parts.length <= 1) {
    return parts[0] ?? "none";
  }
  return `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;
}

function anomaliesCount(count: number): string {
  return `${count} ${count === 1 ? "anomaly" : "anomalies"}`;
}

/**
 * "Accepted 4 anomalies." and, when some were refused, why: each is accepted
 * on its own, so one that changed meanwhile does not stop the rest.
 */
export function acceptSummary(result: Pick<BulkAnomalyResult, "succeeded" | "failed" | "results">): string {
  const accepted = result.succeeded > 0 ? `Accepted ${anomaliesCount(result.succeeded)}.` : "";
  if (result.failed === 0) {
    return accepted;
  }
  const reasons = [
    ...new Set(
      result.results
        .filter((item) => item.anomaly == null)
        .map((item) => describeProblem({ type: item.problem_type ?? "about:blank", title: "Not accepted", status: item.status, detail: item.detail }).title),
    ),
  ];
  return `${accepted} ${anomaliesCount(result.failed)} could not be accepted: ${reasons.join("; ")}.`.trim();
}

/** Where the record behind a rule is kept, so "Fix" opens the right part of the person's profile. */
const FIX_TAB: Record<AnomalyRule, ProfileTab> = {
  net_change: "job",
  net_not_positive: "job",
  lop_over: "overview",
  tds_jump: "job",
  esi_flip: "job",
  missing_bank: "private",
  proration_mismatch: "overview",
  compute_error: "job",
};

export function fixHref(anomaly: Pick<AnomalyView, "rule" | "employee">): string {
  return profileTabHref(anomaly.employee.id, FIX_TAB[anomaly.rule]);
}

/*
 * The numbers behind an anomaly, written for people. Every value arrives as a
 * string, with the keys sorted by name. The keys the engine sends get a label
 * and are read in the order below; any other key is still shown, after them,
 * under its own name.
 */

const DETAIL_LABELS: Readonly<Record<string, string>> = {
  previous_period: "Compared with",
  previous_net: "Net last month",
  net: "Net this month",
  previous_tds: "Income tax last month",
  tds: "Income tax this month",
  change: "Change",
  threshold: "Limit",
  lop_days: "Loss-of-pay days",
  raw_lop_days: "Loss-of-pay days before the cap",
  eligible_days: "Days to work",
  limit: "Limit",
  outside_employment_records: "Records outside employment",
  previous_esi_eligible: "ESI last month",
  esi_eligible: "ESI this month",
  has_bank: "Bank details on record",
  code: "Reason code",
  message: "What went wrong",
};

const DETAIL_ORDER: readonly string[] = Object.keys(DETAIL_LABELS);

/** What a rule's numbers are, unless their name says otherwise: rupees, days, or words. */
const RULE_UNITS: Record<AnomalyRule, "money" | "days" | "text"> = {
  net_change: "money",
  net_not_positive: "money",
  tds_jump: "money",
  lop_over: "days",
  proration_mismatch: "days",
  esi_flip: "text",
  missing_bank: "text",
  compute_error: "text",
};

const DAYS_HINT = /(^|_)days($|_)/;
const RATIO_HINT = /(^|_)(change|ratio|threshold|share|rate)($|_)/;
/** A change is signed (now less last, over last); limits and shares are not. */
const CHANGE_HINT = /(^|_)change($|_)/;

function humanise(key: string): string {
  const words = key.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** A ratio as a percentage to one decimal: a change with its sign ("+26.6%", "−26.6%"), anything else as it is ("20%"). */
function formatPercent(key: string, number: number): string {
  // Rounded by size, so a rise and a fall of the same size read alike.
  const size = Math.round(Math.abs(number) * 1000) / 10;
  if (size === 0) {
    return "0%";
  }
  const sign = number < 0 ? "−" : CHANGE_HINT.test(key) ? "+" : "";
  return `${sign}${size}%`;
}

function formatDetail(key: string, value: string, unit: "money" | "days" | "text"): string {
  if (value === "true" || value === "false") {
    return value === "true" ? "Yes" : "No";
  }
  if (key === "previous_period" && isPeriod(value)) {
    return periodLabel(value);
  }
  const number = Number(value);
  if (value.trim() === "" || !Number.isFinite(number) || unit === "text") {
    return value;
  }
  if (DAYS_HINT.test(key) || (unit === "days" && (key === "limit" || key === "threshold"))) {
    return formatDays(number);
  }
  if (unit === "days") {
    // A count, such as records outside the employment dates.
    return value;
  }
  // Rupee rules compare amounts; their changes and limits are shares of last month's figure.
  return RATIO_HINT.test(key) ? formatPercent(key, number) : formatRupees(value);
}

export interface DetailFact {
  label: string;
  value: string;
}

function readingRank(key: string): number {
  const index = DETAIL_ORDER.indexOf(key);
  return index === -1 ? DETAIL_ORDER.length : index;
}

/** Each detail as a label and a value (rupees, days, percentages, months or yes and no, as the rule suggests), in reading order. */
export function detailFacts(details: Readonly<Record<string, string>>, rule: AnomalyRule): DetailFact[] {
  const unit = RULE_UNITS[rule];
  return Object.entries(details)
    .sort(([a], [b]) => readingRank(a) - readingRank(b))
    .map(([key, value]) => ({ label: DETAIL_LABELS[key] ?? humanise(key), value: formatDetail(key, value, unit) }));
}
