import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { ChecklistLoader } from "@/components/onboarding/checklist-loader";

export const metadata: Metadata = {
  title: "Checklist",
};

/**
 * One onboarding or offboarding checklist. The page around it is
 * prerendered; the checklist, its id read in the browser, loads after it.
 */
export default function ChecklistPage() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <Link href="/app/onboarding" className="inline-flex w-fit items-center gap-1.5 rounded-tile text-sm text-fg-muted hover:text-fg">
        <ArrowLeft aria-hidden className="size-4" />
        Onboarding board
      </Link>
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Onboarding</p>
        <h1 className="text-3xl text-fg">Checklist</h1>
        <p className="max-w-prose text-md text-fg-muted">Each task with whose it is and when it is due. Tick yours as you go; a note helps whoever looks next.</p>
      </header>
      <ChecklistLoader />
    </div>
  );
}
