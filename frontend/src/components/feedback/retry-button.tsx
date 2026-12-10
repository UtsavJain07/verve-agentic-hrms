"use client";

import { useTransition } from "react";
import { useRouter } from "next/navigation";
import { RotateCw } from "lucide-react";

import { Button } from "@/components/ui/button";

/** Renders the page again on the server, for pages whose data failed to load. */
export function RetryButton() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  return (
    <Button onClick={() => startTransition(() => router.refresh())} disabled={pending}>
      <RotateCw aria-hidden className={pending ? "animate-spin motion-reduce:animate-none" : undefined} />
      {pending ? "Trying again…" : "Try again"}
    </Button>
  );
}
