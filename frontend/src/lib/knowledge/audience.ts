import type { AudienceRole, AudienceView } from "./types";

/*
 * Who may read a policy, in plain words. A restricted policy carries one
 * badge per limit, each with a lock: "Managers only", "Engineering",
 * "Pune Office". A policy with no limits is for everyone.
 */

/** The roles in the order sentences name them. */
export const AUDIENCE_ROLES: readonly AudienceRole[] = ["employee", "manager", "hr", "admin"];

/** Each role as a plural noun ("managers"), and as a word that starts a sentence ("Managers"). */
const ROLE_WORDS: Record<AudienceRole, { plural: string; capitalised: string }> = {
  employee: { plural: "employees", capitalised: "Employees" },
  manager: { plural: "managers", capitalised: "Managers" },
  hr: { plural: "HR", capitalised: "HR" },
  admin: { plural: "admins", capitalised: "Admins" },
};

/** The roles as the upload form's checkboxes name them. */
export const ROLE_CHOICE_LABELS: Record<AudienceRole, string> = {
  employee: "Employees",
  manager: "Managers",
  hr: "HR",
  admin: "Admins",
};

/** "a", "a and b", "a, b and c". */
function joinWords(words: readonly string[]): string {
  if (words.length <= 1) {
    return words[0] ?? "";
  }
  return `${words.slice(0, -1).join(", ")} and ${words.at(-1) ?? ""}`;
}

/** The roles in sentence order, the first capitalised: ["Managers", "HR"]. */
function roleWords(roles: readonly AudienceRole[]): string[] {
  return AUDIENCE_ROLES.filter((role) => roles.includes(role)).map((role, index) => (index === 0 ? ROLE_WORDS[role].capitalised : ROLE_WORDS[role].plural));
}

/** "Managers only", "Managers and HR": the roles of an audience that names some. */
export function rolesText(roles: readonly AudienceRole[]): string {
  const words = roleWords(roles);
  return words.length === 1 ? `${words[0]} only` : joinWords(words);
}

export interface AudienceBadge {
  kind: "role" | "department" | "location";
  /** Unique within one policy's badges. */
  key: string;
  label: string;
}

/** One badge per limit of the audience: the roles together, then each department, then each office. */
export function audienceBadges(audience: AudienceView): AudienceBadge[] {
  const badges: AudienceBadge[] = [];
  if (audience.roles.length > 0) {
    badges.push({ kind: "role", key: "roles", label: rolesText(audience.roles) });
  }
  for (const department of audience.departments) {
    badges.push({ kind: "department", key: `department-${department.id}`, label: department.name });
  }
  for (const location of audience.locations) {
    badges.push({ kind: "location", key: `location-${location.id}`, label: location.name });
  }
  return badges;
}

export function isEveryone(audience: AudienceView): boolean {
  return audience.roles.length === 0 && audience.departments.length === 0 && audience.locations.length === 0;
}

/**
 * The audience as one sentence: "Everyone", or who may read it, with each
 * limit narrowing the others ("Managers in Engineering at Pune Office").
 */
export function audienceSentence(audience: AudienceView): string {
  if (isEveryone(audience)) {
    return "Everyone";
  }
  const who = audience.roles.length > 0 ? joinWords(roleWords(audience.roles)) : "Everyone";
  const departments = audience.departments.length > 0 ? ` in ${joinWords(audience.departments.map((department) => department.name))}` : "";
  const locations = audience.locations.length > 0 ? ` at ${joinWords(audience.locations.map((location) => location.name))}` : "";
  return `${who}${departments}${locations}`;
}
