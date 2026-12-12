import packageJson from "../../package.json";

/**
 * The web app's version, read from package.json at build time. Import it from
 * Server Components only: a Client Component would ship the whole file.
 */
export const APP_VERSION: string = packageJson.version;

/** The name of the current release, shown next to its version. */
export const RELEASE_NAME = "Payroll, Performance and Announcements";
