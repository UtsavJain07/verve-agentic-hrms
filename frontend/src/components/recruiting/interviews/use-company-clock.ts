"use client";

import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { companyDateOf } from "@/lib/recruiting/interviews";
import { useApiClock } from "@/lib/time/queries";

export interface CompanyClock {
  /** The company's date by the API's clock. */
  today: string;
  /** The API's idea of now, to the minute (the demo's clock can stand still). */
  now: number;
  /** Whether the API's clock has been read; if it cannot be, the device's stands in. */
  ready: boolean;
}

/** The API's clock as the interview pages use it: what is still to come, what is due, and which days are past. */
export function useCompanyClock(): CompanyClock {
  const clock = useApiClock();
  const now = useMinuteClock() + (clock.data?.offsetMs ?? 0);
  return { today: clock.data?.today ?? companyDateOf(now), now, ready: clock.data !== undefined || clock.isError };
}
