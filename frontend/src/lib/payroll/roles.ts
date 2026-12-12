import type { LineKind } from "./views";

/*
 * What a payroll figure is, for the charts: take-home pay, one of the
 * deductions, or the employer's contributions on top. Each role has its own
 * colour, the same in the sankey, the donut and their legends, so income tax
 * looks the same wherever it appears.
 */

export type PayRole = "net" | "tax" | "pf" | "pt" | "esi" | "employer" | "other" | "neutral";

const DEDUCTION_ROLES: Readonly<Record<string, PayRole>> = {
  TDS: "tax",
  PF_EE: "pf",
  PT: "pt",
  ESI_EE: "esi",
};

/** Deductions in the order the charts stack them; the colours were checked side by side in this order. */
const DEDUCTION_ORDER: readonly string[] = ["TDS", "PF_EE", "PT", "ESI_EE"];

/** The role of a payslip line, from its side and code. */
export function roleOfLine(kind: LineKind, code: string): PayRole {
  if (kind === "employer") {
    return "employer";
  }
  if (kind === "deduction") {
    return DEDUCTION_ROLES[code] ?? "other";
  }
  return "neutral";
}

/** Deduction lines in chart order: the known ones first, in their fixed order, then any others by code. */
export function inChartOrder<T extends { code: string }>(lines: readonly T[]): T[] {
  const rank = (code: string) => {
    const index = DEDUCTION_ORDER.indexOf(code);
    return index === -1 ? DEDUCTION_ORDER.length : index;
  };
  return [...lines].sort((a, b) => rank(a.code) - rank(b.code) || a.code.localeCompare(b.code));
}

/** The CSS colour of a role, from the palette the chart's root element carries. */
export function roleColor(role: PayRole): string {
  return `var(--pay-${role})`;
}
