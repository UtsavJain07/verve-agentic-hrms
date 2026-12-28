"use client";

import dynamic from "next/dynamic";

import type { GuardrailDayCount } from "@/lib/api/types";
import { afterPageLoad } from "@/lib/browser/after-load";

import { ChartSkeleton } from "./chart-skeleton";

/* The chart's code arrives once the page itself has loaded, so it stays out of the first download. */
const GuardrailChart = dynamic(() => afterPageLoad().then(() => import("./guardrail-chart")), {
  ssr: false,
  loading: () => <ChartSkeleton label="Loading the guardrail chart" />,
});

/** The 14-day stacked chart of guardrail events by check, drawn in the browser after the page loads. */
export function GuardrailLoader({ byDay, days }: { byDay: GuardrailDayCount[]; days: number }) {
  return <GuardrailChart byDay={byDay} days={days} />;
}
