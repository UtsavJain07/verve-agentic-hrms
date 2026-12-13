"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { TemplatesSkeleton } from "./onboarding-skeletons";

/* The editor runs in the browser, where it also checks the viewer's role; its code arrives once the page itself has loaded. */
const TemplatesView = dynamic(() => afterPageLoad().then(() => import("./templates-view")), {
  ssr: false,
  loading: () => <TemplatesSkeleton />,
});

export function TemplatesLoader() {
  return <TemplatesView />;
}
