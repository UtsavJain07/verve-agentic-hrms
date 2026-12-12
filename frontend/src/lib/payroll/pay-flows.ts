import { addMoney, toAmount, type Money } from "./money";
import { inChartOrder, roleOfLine } from "./roles";
import type { SankeyLinkInput, SankeyNodeInput } from "./sankey";
import type { ComponentTotalView, RunTotals } from "./views";

/*
 * Where a run's money goes, as sankey flows in three columns:
 *   1. the month's cost to company (gross pay and the employer contributions
 *      inside it) and what the employer paid on top of it: the ESI share, and
 *      the provident fund where a structure pays it on top;
 *   2. gross pay and the employer's contributions;
 *   3. net pay and each deduction (from gross pay), and each employer
 *      contribution line.
 * Amounts come from the run's summary. The only one worked out here is the
 * part paid on top, which the summary implies but does not state.
 */

export interface PayFlows {
  nodes: SankeyNodeInput[];
  links: SankeyLinkInput[];
}

function link(source: string, target: string, amount: string): SankeyLinkInput {
  return { source, target, value: toAmount(amount), amount };
}

/**
 * What the employer paid on top of the cost to company: every employer
 * contribution (`employer`) less those inside it (`ctc` − `gross`). Never
 * below zero, so a summary that does not add up draws no negative flow.
 */
export function onTopOfCtc(totals: Pick<RunTotals, "ctc" | "gross" | "employer">): Money {
  const onTop = addMoney(totals.gross, totals.employer, -toAmount(totals.ctc));
  return toAmount(onTop) > 0 ? onTop : "0.00";
}

/** The flows of a run, from its totals and its totals per payslip line. */
export function runFlows(totals: RunTotals, components: readonly ComponentTotalView[]): PayFlows {
  const deductions = inChartOrder(components.filter((line) => line.kind === "deduction"));
  const employerLines = components.filter((line) => line.kind === "employer");
  const onTop = onTopOfCtc(totals);

  // Flows of nothing (nothing paid on top, say) are dropped by the layout, with their nodes.
  const nodes: SankeyNodeInput[] = [
    { id: "ctc", label: "Cost to company", column: 0, role: "neutral" },
    { id: "on-top", label: "On top of cost to company", column: 0, role: "neutral" },
    { id: "gross", label: "Gross pay", column: 1, role: "neutral" },
    { id: "employer", label: "Employer contributions", column: 1, role: "employer" },
    { id: "net", label: "Net pay", column: 2, role: "net" },
    ...deductions.map((line) => ({ id: `line-${line.code}`, label: line.label, column: 2, role: roleOfLine(line.kind, line.code) })),
    ...employerLines.map((line) => ({ id: `line-${line.code}`, label: line.label, column: 2, role: "employer" })),
  ];

  const links: SankeyLinkInput[] = [
    link("ctc", "gross", totals.gross),
    link("ctc", "employer", addMoney(totals.employer, -toAmount(onTop))),
    link("on-top", "employer", onTop),
    link("gross", "net", totals.net),
    ...deductions.map((line) => link("gross", `line-${line.code}`, line.amount)),
    ...employerLines.map((line) => link("employer", `line-${line.code}`, line.amount)),
  ];

  return { nodes, links };
}
