import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";

import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { problemStatus } from "@/lib/api/request";

/** A 401 from the BFF means the session ended and could not be renewed. */
function onError(error: unknown): void {
  if (problemStatus(error) === 401) {
    redirectToSignIn();
  }
}

function makeQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        // Data counts as fresh for 5 s, so revisiting a page shows it at once without refetching.
        staleTime: 5_000,
        // Failures show at once, with their own retry button, instead of after silent retries.
        retry: false,
      },
    },
  });
}

let browserQueryClient: QueryClient | undefined;

/**
 * One client per browser tab, so pages share cached data; a fresh client per
 * server render, so requests never share state.
 */
export function getQueryClient(): QueryClient {
  if (typeof window === "undefined") {
    return makeQueryClient();
  }
  browserQueryClient ??= makeQueryClient();
  return browserQueryClient;
}
