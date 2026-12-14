"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Library } from "./library";

/** The policy library, with the query cache it reads through. Everyone may read the policies shared with them. */
export default function LibraryView() {
  return (
    <QueryProvider>
      <Library />
    </QueryProvider>
  );
}
