/*
 * Pay as people read it. The API sends amounts as decimal strings such as
 * "1850000.00" (never floats, so nothing is lost on the way); they are only
 * turned into numbers here, for display.
 */

const formatters = new Map<string, Intl.NumberFormat>();

function formatterFor(currency: string): Intl.NumberFormat {
  let formatter = formatters.get(currency);
  if (!formatter) {
    try {
      formatter = new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 });
    } catch {
      // An unknown currency code: show the plain number with the code after it.
      formatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
    }
    formatters.set(currency, formatter);
  }
  return formatter;
}

/** "1850000.00", "INR" → "₹18,50,000" (Indian digit grouping). */
export function formatMoney(amount: string, currency: string): string {
  const value = Number(amount);
  if (!Number.isFinite(value)) {
    return `${amount} ${currency}`;
  }
  const formatter = formatterFor(currency);
  const text = formatter.format(value);
  return formatter.resolvedOptions().style === "currency" ? text : `${text} ${currency}`;
}

/** The change from `before` to `after` as a signed percentage ("+12.5%"), or null when it cannot be worked out. */
export function percentChange(before: string, after: string): string | null {
  const from = Number(before);
  const to = Number(after);
  if (!Number.isFinite(from) || !Number.isFinite(to) || from <= 0) {
    return null;
  }
  const change = ((to - from) / from) * 100;
  const sign = change > 0 ? "+" : change < 0 ? "−" : "";
  return `${sign}${Math.abs(change).toFixed(1)}%`;
}
