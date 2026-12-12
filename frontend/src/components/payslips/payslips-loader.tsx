"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { PayslipsSkeleton } from "./payslips-skeleton";

/* The list, its donut and (for admins) the reason prompt load once the page itself has loaded, behind a skeleton of the same shape. */
const PayslipsView = dynamic(() => afterPageLoad().then(() => import("./payslips-view")), {
  ssr: false,
  loading: () => <PayslipsSkeleton />,
});

export function PayslipsLoader() {
  return <PayslipsView />;
}
