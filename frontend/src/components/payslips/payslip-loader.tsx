"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { PayslipSkeleton } from "./payslip-skeleton";

/* The payslip, its donut and the tax explainer load once the page itself has loaded, behind a skeleton of the same shape. */
const PayslipView = dynamic(() => afterPageLoad().then(() => import("./payslip-view")), {
  ssr: false,
  loading: () => <PayslipSkeleton />,
});

export function PayslipLoader() {
  return <PayslipView />;
}
