"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { adminUsersOptions, type UsersQuery } from "@/lib/admin/queries";
import { describeUserChange, updateFailureMessage, userName, withUpdatedUser } from "@/lib/admin/users";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { AdminUser, Role } from "@/lib/api/types";
import { ProblemError } from "@/lib/problem";

export interface UserChange {
  user: AdminUser;
  /** One change at a time: the role select and the sign-in switch each send their own. */
  change: { role: Role } | { is_active: boolean };
}

/**
 * Changes a user's role or sign-in, optimistically: the list shows the new
 * value at once, and goes back if the API refuses. Every change names the
 * version it was made against (If-Match), so it never silently overwrites a
 * change someone else made in the meantime.
 */
export function useUpdateUser(filters: UsersQuery) {
  const queryClient = useQueryClient();
  const { queryKey } = adminUsersOptions(filters);

  return useMutation({
    mutationFn: ({ user, change }: UserChange) =>
      unwrap(
        api.PATCH("/admin/users/{user_id}", {
          params: { path: { user_id: user.id }, header: { "If-Match": ifMatch(user.version) } },
          body: change,
        }),
      ),
    onMutate: async ({ user, change }) => {
      // A refetch already on its way would overwrite the optimistic row, so it is cancelled first.
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData(queryKey);
      queryClient.setQueryData(queryKey, withUpdatedUser(previous, user.id, (old) => ({ ...old, ...change })));
      return { previous };
    },
    onError: (error, { user }, context) => {
      if (context?.previous) {
        queryClient.setQueryData(queryKey, context.previous);
      }
      toast.error(updateFailureMessage(error instanceof ProblemError ? error.problem : null, userName(user)));
    },
    onSuccess: (updated, { user, change }) => {
      // The API's answer carries the new version, needed for the next change.
      queryClient.setQueryData(queryKey, (data) => withUpdatedUser(data, updated.id, () => updated));
      toast.success(describeUserChange(userName(user), change));
    },
    // Either way, the list is read again so it matches the server.
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.adminUsers.all }),
  });
}
