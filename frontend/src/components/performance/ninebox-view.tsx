"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { NineBox } from "./ninebox";

/** The 9-box for the people who calibrate, with the query cache it reads through; the board brings its own drag features. */
export default function NineBoxView() {
  return (
    <RoleCheck permission="performance.calibrate" refusal="The 9-box is for managers, HR and admins.">
      <QueryProvider>
        <NineBox />
      </QueryProvider>
    </RoleCheck>
  );
}
