"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Attendance } from "./attendance";

/** The attendance page with the query cache it reads through. */
export default function AttendanceView() {
  return (
    <QueryProvider>
      <Attendance />
    </QueryProvider>
  );
}
