"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { SearchPlayground } from "./search-playground";

/** The search playground for the people who keep the policies, with the query cache it reads through. */
export default function PlaygroundView() {
  return (
    <RoleCheck permission="knowledge.manage" refusal="The search playground is for the people who keep the policies.">
      <QueryProvider>
        <SearchPlayground />
      </QueryProvider>
    </RoleCheck>
  );
}
