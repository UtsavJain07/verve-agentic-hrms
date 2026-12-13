"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ApplyFormSkeleton } from "./careers-skeletons";

/*
 * The application form runs in the browser. Its code loads once the page
 * itself has loaded, behind a skeleton of the same shape, so the job's
 * description paints first and the page's first download stays small.
 */
const ApplyForm = dynamic(() => afterPageLoad().then(() => import("./apply-form")), {
  ssr: false,
  loading: () => <ApplyFormSkeleton />,
});

export function ApplyFormLoader() {
  return <ApplyForm />;
}
