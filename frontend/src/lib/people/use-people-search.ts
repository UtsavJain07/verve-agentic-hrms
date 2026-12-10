"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api/client";
import type { EmployeeCard } from "@/lib/api/types";

/** Searches shorter than this would match half the company. */
export const MIN_SEARCH_LENGTH = 2;
/** Wait this long after the last keystroke before asking the API. */
const DEBOUNCE_MS = 180;

interface Found {
  query: string;
  people: EmployeeCard[];
}

/**
 * People whose name, code, email, title or skills match `search`, for the
 * command palette and the manager picker. Waits for typing to pause, cancels
 * answers that are no longer wanted, and never shows results for an older
 * search.
 */
export function usePeopleSearch(search: string, limit = 6): { people: EmployeeCard[]; searching: boolean } {
  const query = search.trim();
  const [found, setFound] = useState<Found>({ query: "", people: [] });

  useEffect(() => {
    if (query.length < MIN_SEARCH_LENGTH) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .GET("/people", { params: { query: { q: query, limit } }, signal: controller.signal })
        .then(({ data }) => setFound({ query, people: data?.items ?? [] }))
        .catch(() => {
          // Cancelled, or the network failed: this search just finds no one.
        });
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, limit]);

  const current = query.length >= MIN_SEARCH_LENGTH && found.query === query;
  return { people: current ? found.people : [], searching: query.length >= MIN_SEARCH_LENGTH && !current };
}
