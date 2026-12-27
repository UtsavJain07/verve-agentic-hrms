"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

import type { CreateTokenControlProps } from "./create-token-control";

/*
 * "Create token", with its dialog and the one-time reveal behind it. Its code
 * loads once the page itself has loaded, so the list arrives first.
 */
const CreateTokenControl = dynamic(() => afterPageLoad().then(() => import("./create-token-control")), {
  ssr: false,
  loading: () => <Skeleton className="h-10 w-36" />,
});

export function CreateTokenSlot(props: CreateTokenControlProps) {
  return <CreateTokenControl {...props} />;
}
