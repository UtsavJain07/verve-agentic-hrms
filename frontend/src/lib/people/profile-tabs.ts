/*
 * The sections of a profile. Each is its own URL (?tab=job), so a section can
 * be linked to, and Back returns to the one before.
 */

export const PROFILE_TABS = [
  { id: "overview", label: "Overview" },
  { id: "job", label: "Job & pay" },
  { id: "private", label: "Private" },
  { id: "timeline", label: "Timeline" },
] as const;

export type ProfileTab = (typeof PROFILE_TABS)[number]["id"];

/** The tab a ?tab= value names; anything else (or nothing) is the overview. */
export function parseProfileTab(value: string | string[] | undefined): ProfileTab {
  const wanted = Array.isArray(value) ? value[0] : value;
  return PROFILE_TABS.find((tab) => tab.id === wanted)?.id ?? "overview";
}

/** The link to `tab` of a profile; the overview is the bare profile URL. */
export function profileTabHref(employeeId: string, tab: ProfileTab): string {
  return tab === "overview" ? `/app/people/${employeeId}` : `/app/people/${employeeId}?tab=${tab}`;
}
