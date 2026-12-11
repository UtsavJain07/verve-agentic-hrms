"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { AttendanceSkeleton } from "./attendance-skeleton";

/*
 * Everything on the attendance page reacts to clicks (clocking in, moving
 * through the months, asking for a correction), so it runs in the browser.
 * Its code loads once the page itself has loaded, behind a skeleton of the
 * same shape.
 */
const AttendanceView = dynamic(() => afterPageLoad().then(() => import("./attendance-view")), {
  ssr: false,
  loading: () => <AttendanceSkeleton />,
});

export function AttendanceLoader() {
  return <AttendanceView />;
}
