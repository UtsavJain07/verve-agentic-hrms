import { useEffect, useState } from "react";

/**
 * `value`, but only once it has stopped changing for `delayMs`. Pass a
 * string or number: equal values then never cause another render.
 */
export function useDebouncedValue<T extends string | number | null>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return settled;
}
