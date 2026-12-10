"use client";

import { LoaderCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { SelectField } from "@/components/ui/select-field";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { UsersQuery } from "@/lib/admin/queries";
import { lastSignInText, userName } from "@/lib/admin/users";
import type { AdminUser } from "@/lib/api/types";
import { ROLE_LABELS } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { RevokeSessions } from "./revoke-sessions";
import { ROLES } from "./users-filters";
import { useUpdateUser } from "./use-update-user";

const CELL = "border-b border-grout px-3 py-2.5 align-middle";
/** The API refuses both for one's own account; saying so beats a control that only fails. */
const NOT_YOURSELF = "You cannot change your own role or sign-in.";

interface UserRowProps {
  user: AdminUser;
  /** The list this row belongs to, so a change can update it in place. */
  filters: UsersQuery;
  isSelf: boolean;
  /** The time, to the minute, for "5 minutes ago". */
  now: number;
}

/** One user: who they are, their role, whether they may sign in, when they last did, and "Sign out everywhere". */
export function UserRow({ user, filters, isSelf, now }: UserRowProps) {
  const update = useUpdateUser(filters);
  const name = userName(user);
  const locked = isSelf || update.isPending;

  return (
    <tr aria-busy={update.isPending || undefined} className="transition-colors duration-hover hover:bg-surface-2">
      <th scope="row" className={cn(CELL, "text-left font-normal")}>
        <span className="flex items-center gap-3">
          <TileAvatar name={name} color={user.employee?.tile_color ?? ""} size="sm" />
          <span className="flex min-w-0 flex-col">
            <span className="flex items-center gap-2 text-fg">
              <span className="truncate">{name}</span>
              {isSelf && <Badge tone="brand">You</Badge>}
            </span>
            {/* The sign-in email is the account; people without an employee record are already named by it. */}
            <span className="truncate text-sm text-fg-muted">{user.employee ? user.email : "No employee record"}</span>
          </span>
        </span>
      </th>
      <td className={CELL}>
        <SelectField
          label={`Role of ${name}`}
          hideLabel
          value={user.role}
          disabled={locked}
          title={isSelf ? NOT_YOURSELF : undefined}
          onChange={(event) => {
            const role = ROLES.find((candidate) => candidate === event.target.value);
            if (role && role !== user.role) {
              update.mutate({ user, change: { role } });
            }
          }}
          className="w-36 has-disabled:opacity-60"
        >
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {ROLE_LABELS[role]}
            </option>
          ))}
        </SelectField>
      </td>
      <td className={CELL}>
        <label
          title={isSelf ? NOT_YOURSELF : undefined}
          className="inline-flex cursor-pointer items-center gap-2.5 has-disabled:cursor-not-allowed has-disabled:opacity-60"
        >
          <input
            type="checkbox"
            role="switch"
            checked={user.is_active}
            disabled={locked}
            aria-label={`${name} can sign in`}
            onChange={(event) => update.mutate({ user, change: { is_active: event.target.checked } })}
            className="peer sr-only"
          />
          {/* The switch: a track and a knob that slides across when it is on. */}
          <span
            aria-hidden
            className={cn(
              "relative h-5 w-9 shrink-0 rounded-full border border-grout-strong bg-surface-3 transition-colors duration-ui",
              "after:absolute after:top-0.5 after:left-0.5 after:size-3.5 after:rounded-full after:bg-fg-muted after:transition-transform after:duration-ui",
              "peer-checked:border-jade peer-checked:bg-jade/30 peer-checked:after:translate-x-4 peer-checked:after:bg-jade",
              "peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-(--focus-ring)",
              "motion-reduce:transition-none motion-reduce:after:transition-none",
            )}
          />
          <span aria-hidden className="text-sm whitespace-nowrap text-fg">
            {user.is_active ? "Can sign in" : "Blocked"}
          </span>
          {update.isPending && <LoaderCircle aria-hidden className="size-4 animate-spin text-fg-muted motion-reduce:animate-none" />}
        </label>
      </td>
      <td className={cn(CELL, "whitespace-nowrap text-fg-muted")}>
        {user.last_login_at ? (
          <time dateTime={user.last_login_at}>{lastSignInText(user.last_login_at, now)}</time>
        ) : (
          "Never"
        )}
      </td>
      <td className={cn(CELL, "text-right whitespace-nowrap")}>
        <RevokeSessions userId={user.id} name={name} unavailable={isSelf ? "Use Sign out in your own menu instead." : undefined} />
      </td>
    </tr>
  );
}
