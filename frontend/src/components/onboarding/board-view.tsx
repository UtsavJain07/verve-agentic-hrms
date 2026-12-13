"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { OnboardingBoard } from "./onboarding-board";

/** The onboarding board with the query cache it reads through. Everyone has one: the API shows each person the checklists they may see. */
export default function BoardView() {
  return (
    <QueryProvider>
      <OnboardingBoard />
    </QueryProvider>
  );
}
