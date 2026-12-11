import { queryOptions, useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import { fetchMeta } from "@/lib/system/fetchers";

import { wallClock } from "./calendar";
import { halfOfHour, slot } from "./slots";

/*
 * The data the attendance and leave pages read, as TanStack Query options,
 * so every component asking for the same thing shares one request.
 */

/** The API's clock: what day it is in the company, and how far the browser's clock is off. */
export interface ApiClock {
  /** Today's date in the company's time zone. */
  today: string;
  timeZone: string;
  /** Add to Date.now() for the API's idea of now. */
  offsetMs: number;
}

export function clockOptions() {
  return queryOptions({
    queryKey: ["clock"] as const,
    queryFn: async (): Promise<ApiClock> => {
      const meta = await fetchMeta();
      return { today: meta.clock.today, timeZone: meta.clock.timezone, offsetMs: Date.parse(meta.clock.now) - Date.now() };
    },
    // The date only changes at midnight; once a minute is plenty.
    staleTime: 60_000,
    refetchInterval: 60_000,
  });
}

export function useApiClock() {
  return useQuery(clockOptions());
}

/** The current half-day slot in the office, for deciding what can still be done with leave. */
export function currentSlot(clock: ApiClock, now: number): number {
  const local = wallClock(now + clock.offsetMs, clock.timeZone);
  return slot(local.date, halfOfHour(local.hour));
}

/** The signed-in person's attendance from `from` to `to` (at most two months). */
export function attendanceOptions(from: string, to: string) {
  return queryOptions({
    queryKey: queryKeys.attendance.range("me", from, to),
    queryFn: ({ signal }) => unwrap(api.GET("/attendance", { params: { query: { from, to } }, signal })),
  });
}

/** The signed-in person's attendance corrections, newest first. */
export function regularisationsOptions() {
  return queryOptions({
    queryKey: queryKeys.attendance.regularisations,
    queryFn: ({ signal }) => unwrap(api.GET("/attendance/regularisations", { signal })),
  });
}

/** The holidays of the signed-in person's office in `year`. */
export function holidaysOptions(year: number) {
  return queryOptions({
    queryKey: queryKeys.holidays(year),
    queryFn: ({ signal }) => unwrap(api.GET("/holidays", { params: { query: { year } }, signal })),
    // Holidays are set once a year.
    staleTime: 60 * 60_000,
  });
}
