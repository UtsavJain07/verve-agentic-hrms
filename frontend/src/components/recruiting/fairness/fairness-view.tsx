"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { FairnessPanel } from "./fairness-panel";

/** A job's fairness audits for HR and admins, with the query cache it reads through. */
export default function FairnessView() {
  return (
    <RoleCheck permission="recruiting.manage" refusal="Fairness audits are run by HR and admins.">
      <QueryProvider>
        <FairnessPanel />
      </QueryProvider>
    </RoleCheck>
  );
}
