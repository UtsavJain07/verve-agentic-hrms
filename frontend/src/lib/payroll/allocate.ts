/**
 * Splits `total` among `values` in proportion, but gives every value above
 * zero at least `min` when there is room for that; the larger ones give up
 * the difference. Charts use it so a tiny amount (a ₹200 tax beside lakhs of
 * pay) still shows as a sliver instead of vanishing. Zeros stay zero.
 */
export function allocate(values: readonly number[], total: number, min: number): number[] {
  const positive = values.map((value) => Number.isFinite(value) && value > 0);
  const sum = values.reduce((acc, value, index) => (positive[index] ? acc + value : acc), 0);
  if (sum <= 0 || total <= 0) {
    return values.map(() => 0);
  }
  const count = positive.filter(Boolean).length;
  if (min * count >= total) {
    return values.map((value, index) => (positive[index] ? (value / sum) * total : 0));
  }
  // Raising one small value to the minimum can push another below it, so repeat until nothing changes.
  const raised = new Set<number>();
  for (;;) {
    const restSum = values.reduce((acc, value, index) => (positive[index] && !raised.has(index) ? acc + value : acc), 0);
    const restTotal = total - raised.size * min;
    const newlySmall = values
      .map((value, index) => index)
      .filter((index) => positive[index] && !raised.has(index) && (values[index]! / restSum) * restTotal < min);
    if (newlySmall.length === 0) {
      return values.map((value, index) => (!positive[index] ? 0 : raised.has(index) ? min : (value / restSum) * restTotal));
    }
    newlySmall.forEach((index) => raised.add(index));
  }
}
