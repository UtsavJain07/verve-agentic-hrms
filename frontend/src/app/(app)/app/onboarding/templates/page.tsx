import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { TemplatesLoader } from "@/components/onboarding/templates-loader";

export const metadata: Metadata = {
  title: "Checklist templates",
};

/**
 * The templates onboarding and offboarding checklists are made from, for HR
 * and admins. The heading is part of the prerendered page; the editor runs in
 * the browser, where it also checks the viewer's role.
 */
export default function TemplatesPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <Link href="/app/onboarding" className="inline-flex w-fit items-center gap-1.5 rounded-tile text-sm text-fg-muted hover:text-fg">
        <ArrowLeft aria-hidden className="size-4" />
        Onboarding board
      </Link>
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Onboarding</p>
        <h1 className="text-3xl text-fg">Checklist templates</h1>
        <p className="max-w-prose text-md text-fg-muted">
          What every checklist starts with: tasks for HR, IT, the manager and the person, each due a set number of days from the joining or last working
          day. Changes reach checklists made after them.
        </p>
      </header>
      <TemplatesLoader />
    </div>
  );
}
