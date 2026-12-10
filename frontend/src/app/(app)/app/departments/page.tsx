import { Suspense } from "react";
import type { Metadata } from "next";

import { DepartmentsOverview } from "@/components/departments/departments-overview";
import { DepartmentsSkeleton } from "@/components/departments/departments-skeleton";

export const metadata: Metadata = {
  title: "Departments",
};

/**
 * The departments and who leads them. The heading is part of the
 * prerendered page; the cards stream in from the server.
 */
export default function DepartmentsPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Departments</p>
        <h1 className="text-3xl text-fg">The teams that make up the company</h1>
      </header>
      <Suspense fallback={<DepartmentsSkeleton />}>
        <DepartmentsOverview />
      </Suspense>
    </div>
  );
}
