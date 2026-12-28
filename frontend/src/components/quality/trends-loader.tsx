"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";
import type { TrendLine } from "@/lib/quality/trends";

import { ChartSkeleton } from "./chart-skeleton";

/* The chart's code arrives once the page itself has loaded, so it stays out of the first download. */
const TrendsChart = dynamic(() => afterPageLoad().then(() => import("./trends-chart")), {
  ssr: false,
  loading: () => <ChartSkeleton label="Loading the trends chart" />,
});

/** The trends chart, drawn in the browser after the page loads; the table beside it is already on the page. */
export function TrendsLoader({ lines }: { lines: TrendLine[] }) {
  return <TrendsChart lines={lines} />;
}
