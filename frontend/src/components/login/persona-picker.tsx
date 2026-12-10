import { Skeleton } from "@/components/ui/skeleton";
import { load, pageApi } from "@/lib/server/page-api";

import { PersonaCards } from "./persona-cards";

/** Same-size outlines of the five cards while the people load. */
export function PersonaPickerSkeleton() {
  return (
    <div role="status" className="grid gap-grout sm:grid-cols-2 lg:grid-cols-5">
      <span className="sr-only">Loading the demo people</span>
      {Array.from({ length: 5 }, (_, index) => (
        <Skeleton key={index} className="h-64 rounded-card" />
      ))}
    </div>
  );
}

/**
 * The demo people, read from the API on the server. When the server does not
 * offer them (a production profile), the classic form below is the way in.
 */
export async function PersonaPicker() {
  const result = await load((await pageApi()).GET("/auth/personas"));
  if (result.ok && result.data.length > 0) {
    return <PersonaCards personas={result.data} />;
  }
  const message =
    !result.ok && result.problem.status !== 404
      ? "The demo people could not be loaded right now. You can still sign in with your email and password."
      : "Signing in as a demo person is turned off on this server. Use your email and password below.";
  return (
    <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">{message}</p>
  );
}
