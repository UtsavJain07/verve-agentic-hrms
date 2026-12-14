import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { ViewerLoader } from "@/components/knowledge/viewer/viewer-loader";

export const metadata: Metadata = {
  title: "Policy",
};

/**
 * One policy, at the version the address names or the one in force, and at
 * the passage an answer cited. Who may read it is the API's to say, so the
 * policy, its title (the page's heading) included, loads in the browser.
 */
export default function PolicyPage() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <Link href="/app/knowledge" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
        <ArrowLeft aria-hidden className="size-4" />
        All policies
      </Link>
      <ViewerLoader />
    </div>
  );
}
