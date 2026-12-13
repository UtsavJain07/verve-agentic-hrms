"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { ChecklistDetail } from "./checklist-detail";

/** One checklist with the query cache it reads through. The API decides who may see it: the person, their managers, HR and admins. */
export default function ChecklistView() {
  return (
    <QueryProvider>
      <ChecklistDetail />
    </QueryProvider>
  );
}
