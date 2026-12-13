import { formatRupees, toAmount, type Money } from "./money";
import type { TaxView } from "./views";

/*
 * This month's income tax in plain words, from the projection the payslip
 * carries: the year's income as far as it can be told, the tax on it, what
 * was deducted already, and how the rest is spread over the months left.
 * Every figure comes from the server; this only arranges and words them, and
 * names the sections of the Income-tax Act, 2025 that the payroll rules
 * follow from FY 2026-27.
 */

/** The regime the tax follows and how it is deducted from salary. */
export const TAX_BASIS =
  "Worked out under the new tax regime of the Income-tax Act, 2025 (section 202), and deducted from salary under section 392 at the average rate for the year: each month takes a share of what the whole year will owe.";

/** The rebate, and the relief just above its limit. */
export const REBATE_RULE =
  "Under section 156 there is no tax on taxable income up to ₹12 lakh; just above it, marginal relief caps the tax at the income over ₹12 lakh.";

/** One line of a little sum: taken off, added, or the result under a rule. */
export interface TaxLine {
  id: string;
  label: string;
  amount: Money;
  sign: "minus" | "plus" | null;
  /** The sum's result, drawn under a rule. */
  total?: boolean;
}

export interface TaxSum {
  id: "income" | "tax";
  title: string;
  lines: TaxLine[];
}

function isPositive(amount: Money): boolean {
  return toAmount(amount) > 0;
}

/** The two sums of the year: taxable income, then the tax on it. Reliefs that do not apply are left out. */
export function taxSums(tax: TaxView, fy: string): TaxSum[] {
  const reliefs: TaxLine[] = [
    { id: "rebate", label: "Rebate under section 156", amount: tax.rebate, sign: "minus" },
    { id: "relief", label: "Marginal relief", amount: tax.marginalRelief, sign: "minus" },
    { id: "surcharge", label: "Surcharge on higher incomes", amount: tax.surcharge, sign: "plus" },
  ];
  return [
    {
      id: "income",
      title: `Your income for ${fy}`,
      lines: [
        { id: "projected", label: "Projected income: paid so far, and the months left at this month's pay", amount: tax.projectedIncome, sign: null },
        { id: "standard", label: "Standard deduction", amount: tax.standardDeduction, sign: "minus" },
        { id: "taxable", label: "Taxable income", amount: tax.taxableIncome, sign: null, total: true },
      ],
    },
    {
      id: "tax",
      title: "The tax on it",
      lines: [
        { id: "slabs", label: "Tax by the slabs", amount: tax.slabTax, sign: null },
        ...reliefs.filter((line) => isPositive(line.amount)),
        { id: "cess", label: "Health and education cess", amount: tax.cess, sign: "plus" },
        { id: "annual", label: "Tax for the year", amount: tax.annualTax, sign: null, total: true },
      ],
    },
  ];
}

/** What is left to deduct this year, its even share over the months left, and whether this month took less. */
export interface MonthShare {
  left: Money;
  share: Money;
  /** This month's deduction is below the even share: it was capped so net pay stays above zero. */
  capped: boolean;
}

export function monthShare(tax: TaxView): MonthShare {
  const left = Math.max(0, toAmount(tax.annualTax) - toAmount(tax.tdsToDate));
  const share = tax.monthsLeft > 0 ? left / tax.monthsLeft : left;
  // A rupee of slack for rounding: only a real shortfall counts as capped.
  return { left: left.toFixed(2), share: share.toFixed(2), capped: toAmount(tax.tds) + 1 < share };
}

function months(count: number): string {
  return `${count} ${count === 1 ? "month" : "months"}`;
}

/** How this month's deduction follows from the year, in a sentence or two. */
export function monthSentence(tax: TaxView): string {
  if (!isPositive(tax.annualTax)) {
    return isPositive(tax.rebate)
      ? "The rebate under section 156 covers all the tax on your projected income, so no income tax is deducted this year."
      : "No income tax is due on your projected income, so none is deducted.";
  }
  const { left, share, capped } = monthShare(tax);
  const deducted = isPositive(tax.tdsToDate) ? `${formatRupees(tax.tdsToDate)} was deducted in earlier months, so ` : "";
  const spread = `${formatRupees(left)} is left to deduct over the ${months(tax.monthsLeft)} left in the year, this one included: ${formatRupees(share)} a month.`;
  const cap = capped
    ? ` This month takes ${formatRupees(tax.tds)}, capped so your net pay stays above zero; the months after make up the rest.`
    : "";
  return `${deducted}${spread}${cap}`;
}
