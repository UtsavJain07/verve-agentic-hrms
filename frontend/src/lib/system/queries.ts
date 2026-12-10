import { useQuery } from "@tanstack/react-query";

import { fetchMeta, fetchReadiness } from "./fetchers";

/** How often the status views poll. Polling pauses while the tab is hidden. */
export const STATUS_POLL_INTERVAL_MS = 10_000;

/** Query keys for system data, built in one place so every page shares the same cache entries. */
export const systemKeys = {
  all: ["system"] as const,
  readiness: () => [...systemKeys.all, "readiness"] as const,
  meta: () => [...systemKeys.all, "meta"] as const,
};

export function useReadiness() {
  return useQuery({
    queryKey: systemKeys.readiness(),
    // Wrapped so TanStack's context argument is not mistaken for a client.
    queryFn: () => fetchReadiness(),
    refetchInterval: STATUS_POLL_INTERVAL_MS,
  });
}

export function useMeta() {
  return useQuery({
    queryKey: systemKeys.meta(),
    queryFn: () => fetchMeta(),
    refetchInterval: STATUS_POLL_INTERVAL_MS,
  });
}
