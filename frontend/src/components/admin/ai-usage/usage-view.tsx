"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { UsageCard } from "./usage-card";

/** The AI usage card for the people who watch the models' quality and cost, with the query cache it reads through. */
export default function UsageView() {
  return (
    <RoleCheck permission="ai.quality.read" refusal="AI usage is for the people who look after the AI features.">
      <QueryProvider>
        <UsageCard />
      </QueryProvider>
    </RoleCheck>
  );
}
