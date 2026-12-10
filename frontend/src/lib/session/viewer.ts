import type { Me, Permission, Role } from "@/lib/api/types";

/*
 * The viewer: who is signed in, as the pages need to know it. It is a small,
 * token-free summary of the API's `Me`, kept inside the sealed session cookie
 * so the server can draw role-aware navigation on the first paint without
 * asking the API. The API still checks every request on its own; the viewer
 * only decides what the interface offers.
 */

export interface ViewerEmployee {
  id: string;
  code: string;
  name: string;
  title: string;
  tileColor: string;
}

export interface Viewer {
  userId: string;
  email: string;
  role: Role;
  permissions: Permission[];
  /** The person record behind the account; null for accounts that are not employees. */
  employee: ViewerEmployee | null;
}

export function viewerFromMe(me: Me): Viewer {
  return {
    userId: me.user_id,
    email: me.email,
    role: me.role,
    permissions: [...me.permissions],
    employee: me.employee && {
      id: me.employee.id,
      code: me.employee.code,
      name: me.employee.name,
      title: me.employee.title,
      tileColor: me.employee.tile_color,
    },
  };
}

export function can(viewer: Viewer, permission: Permission): boolean {
  return viewer.permissions.includes(permission);
}

/** How each role is named in the interface. */
export const ROLE_LABELS: Record<Role, string> = {
  employee: "Employee",
  manager: "Manager",
  hr: "HR",
  admin: "Admin",
};
