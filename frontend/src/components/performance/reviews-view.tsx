"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Reviews } from "./reviews";

/** The reviews page with the query cache it reads through. */
export default function ReviewsView() {
  return (
    <QueryProvider>
      <Reviews />
    </QueryProvider>
  );
}
