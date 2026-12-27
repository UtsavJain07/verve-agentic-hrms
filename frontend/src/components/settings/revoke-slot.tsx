"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

import type { RevokeButtonProps } from "./revoke-button";

/* Each active token's Revoke button, loaded once the page has. */
const RevokeButton = dynamic(() => afterPageLoad().then(() => import("./revoke-button")), {
  ssr: false,
  loading: () => <Skeleton className="h-8 w-24" />,
});

export function RevokeSlot(props: RevokeButtonProps) {
  return <RevokeButton {...props} />;
}
