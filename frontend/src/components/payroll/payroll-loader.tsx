"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { RunsSkeleton } from "./runs-skeleton";

/*
 * The runs are live (a compute moves its card along) and animated, so they
 * run in the browser. Their code loads once the page itself has loaded,
 * behind a skeleton of the same shape.
 */
const PayrollView = dynamic(() => afterPageLoad().then(() => import("./payroll-view")), {
  ssr: false,
  loading: () => <RunsSkeleton />,
});

export function PayrollLoader() {
  return <PayrollView />;
}
