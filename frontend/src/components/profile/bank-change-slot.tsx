"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

import type { BankChangeControlProps } from "./bank-change-control";

/*
 * Where "Change bank account" goes on the private record. The control, with
 * the query cache and the API client, loads once the page itself has
 * loaded, so the profile's first download stays as it was.
 */
const BankChangeControl = dynamic(() => afterPageLoad().then(() => import("./bank-change-control")), {
  ssr: false,
  loading: () => <Skeleton className="h-8 w-44" />,
});

export function BankChangeSlot(props: BankChangeControlProps) {
  return <BankChangeControl {...props} />;
}
