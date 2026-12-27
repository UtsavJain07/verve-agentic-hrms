"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

import type { ClientSnippetsProps } from "./client-snippets";

/* The snippets' tabs and Copy buttons, loaded once the page has. */
const ClientSnippets = dynamic(() => afterPageLoad().then(() => import("./client-snippets")), {
  ssr: false,
  loading: () => <Skeleton className="h-64" />,
});

export function ClientSnippetsSlot(props: ClientSnippetsProps) {
  return <ClientSnippets {...props} />;
}
