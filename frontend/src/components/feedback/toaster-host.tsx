"use client";

import dynamic from "next/dynamic";

import { afterPageIdle } from "@/lib/browser/after-load";

/*
 * Toasts only ever follow something the person did, so the toaster loads
 * once the page has loaded and gone quiet, outside the first download.
 */
const LazyToaster = dynamic(() => afterPageIdle().then(() => import("./toaster")), { ssr: false });

export function ToasterHost() {
  return <LazyToaster />;
}
