"use client";

import dynamic from "next/dynamic";

import { VeraSkeleton } from "@/components/copilot/vera-skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

/*
 * The conversation streams, asks and decides in the browser, so it runs
 * there. Its code loads once the page itself has loaded, behind a skeleton
 * of the same shape.
 */
const VeraView = dynamic(() => afterPageLoad().then(() => import("@/components/copilot/vera-view")), {
  ssr: false,
  loading: () => <VeraSkeleton />,
});

export function VeraLoader() {
  return <VeraView />;
}
