import { todayIso } from "@/lib/people/dates";
import { useApiClock } from "@/lib/time/queries";

/**
 * Today as the office's calendar has it ("YYYY-MM-DD"), from the API's clock;
 * null while the clock is still being read. Should the clock fail, the
 * browser's date in UTC stands in: it only words dates, and decides nothing.
 */
export function useOfficeToday(): string | null {
  const clock = useApiClock();
  if (clock.data) {
    return clock.data.today;
  }
  return clock.isError ? todayIso() : null;
}
