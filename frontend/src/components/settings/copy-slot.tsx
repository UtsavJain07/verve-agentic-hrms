"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

import type { CopyValueProps } from "./copy-value";

/* The Copy button is the only script the connection card needs: it loads once the page has. */
const CopyValue = dynamic(() => afterPageLoad().then(() => import("./copy-value")), {
  ssr: false,
  loading: () => <Skeleton className="h-8 w-20" />,
});

export function CopySlot(props: CopyValueProps) {
  return <CopyValue {...props} />;
}
