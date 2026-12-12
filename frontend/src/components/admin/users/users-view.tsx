"use client";

import { Suspense } from "react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { TableSkeleton } from "../table-skeleton";
import { UsersBrowser } from "./users-browser";

/** The user list for admins, with what it needs around it: the query cache and the URL-state adapter. */
export default function UsersView() {
  return (
    <RoleCheck permission="admin.users" refusal="Only admins manage users and their roles.">
      <QueryProvider>
        <NuqsAdapter>
          <Suspense fallback={<TableSkeleton label="Loading users" />}>
            <UsersBrowser />
          </Suspense>
        </NuqsAdapter>
      </QueryProvider>
    </RoleCheck>
  );
}
