import type { JudgeCard, MetricView } from "@/lib/api/types";

import { formatNumber } from "./format";

/*
 * The evaluation judge and the rule for quoting what it grades. A judge's
 * numbers count only once its agreement with the owner's hand labels is
 * known; until then the card says it is waiting for those labels. Each
 * measure (correctness, groundedness) passes or fails the rule on its own.
 */

/** The bar κ must reach for judge-based numbers to be quoted. */
export const QUOTE_KAPPA = 0.6;
/** The bar the lower end of κ's 95% interval must reach. */
export const QUOTE_LOWER = 0.4;

/** The rule in plain words. */
export const QUOTE_RULE = "Judge-based numbers are quoted only when κ is at least 0.6 and its lower 95% bound at least 0.4.";

/** The judge card before any calibration. */
export const NOT_CALIBRATED = "Not yet calibrated: waiting for 120 hand-labelled answers";

/** What the card says while only the tuning labels have been compared. */
export const TUNING_NOTE = "Tuning: measured on the development labels while the rubric is tuned, so never quoted.";

export interface QuoteVerdict {
  quotable: boolean;
  /** Why, in words: "κ 0.62 ≥ 0.6 and lower bound 0.45 ≥ 0.4", or what falls short. */
  reason: string;
}

/**
 * Whether a κ may be quoted, and why. The report's own flag decides when it
 * has one; the reason always comes from the numbers, so the badge and the
 * words never disagree with the figures beside them.
 */
export function quoteVerdict(metric: Pick<MetricView, "value" | "low" | "quotable">): QuoteVerdict {
  const { value, low } = metric;
  if (value === null) {
    return { quotable: false, reason: "κ could not be measured" };
  }
  const kappa = formatNumber(value, "kappa");
  if (low === null) {
    return { quotable: false, reason: `κ ${kappa} has no interval to check` };
  }
  const lower = formatNumber(low, "kappa");
  const meetsRule = value >= QUOTE_KAPPA && low >= QUOTE_LOWER;
  const quotable = metric.quotable ?? meetsRule;
  if (quotable !== meetsRule) {
    // The report judged it against its own calibration run; say so rather than contradict it.
    return { quotable, reason: `the report marks it ${quotable ? "quotable" : "not quotable"} by its calibration run` };
  }
  if (value < QUOTE_KAPPA) {
    return { quotable, reason: `κ ${kappa} is below ${QUOTE_KAPPA}` };
  }
  if (low < QUOTE_LOWER) {
    return { quotable, reason: `κ's lower bound ${lower} is below ${QUOTE_LOWER}` };
  }
  return { quotable, reason: `κ ${kappa} ≥ ${QUOTE_KAPPA} and its lower bound ${lower} ≥ ${QUOTE_LOWER}` };
}

/** The correctness levels in the order the confusion matrix keeps them, worst first. */
export const CORRECTNESS_LEVELS = ["Incorrect", "Partial", "Correct"] as const;
/** The groundedness answers in the order the confusion matrix keeps them. */
export const GROUNDED_LEVELS = ["Not grounded", "Grounded"] as const;

/**
 * The labels of a confusion matrix's rows and columns: the known levels when
 * the size matches, else "Level 1", "Level 2" and so on, so an unexpected
 * shape still reads as a table.
 */
export function confusionLabels(matrix: readonly (readonly number[])[], known: readonly string[]): string[] {
  return matrix.length === known.length ? [...known] : matrix.map((_, index) => `Level ${index + 1}`);
}

/** The judge card's state in words, for its badge. */
export const STATE_LABELS: Record<JudgeCard["state"], string> = {
  not_calibrated: "Not yet calibrated",
  tuning: "Tuning",
  calibrated: "Calibrated",
};
