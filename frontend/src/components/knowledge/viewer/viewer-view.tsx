"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { PolicyViewer } from "./policy-viewer";

/** A policy's page, with the query cache it reads through. The API decides who may read it. */
export default function ViewerView() {
  return (
    <QueryProvider>
      <PolicyViewer />
    </QueryProvider>
  );
}
