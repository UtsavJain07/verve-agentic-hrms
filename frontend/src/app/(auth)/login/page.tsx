import { Suspense } from "react";
import type { Metadata } from "next";
import { Clock } from "lucide-react";

import { ClassicSignInForm } from "@/components/login/classic-sign-in-form";
import { PersonaPicker, PersonaPickerSkeleton } from "@/components/login/persona-picker";
import { ThemeToggle } from "@/components/theme/theme-toggle";
import { BrandLink } from "@/components/verve/brand-link";
import { MosaicBackground } from "@/components/verve/mosaic-background";

export const metadata: Metadata = {
  title: "Sign in",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** Explains the detour when a session ended and the visitor was sent back here. */
async function ExpiredNotice({ searchParams }: { searchParams: SearchParams }) {
  if ((await searchParams).reason !== "expired") {
    return null;
  }
  return (
    <p role="status" className="flex items-center gap-2 rounded-tile border border-marigold/45 bg-marigold/10 px-4 py-3 text-md text-fg">
      <Clock aria-hidden className="size-4 shrink-0 text-marigold" />
      Your session ended. Sign in again to pick up where you left off.
    </p>
  );
}

/**
 * Sign-in: pick one of the demo company's people to explore Verve as them,
 * or use an email and password. The page itself is prerendered; the demo
 * people stream in from the API.
 */
export default function LoginPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="relative isolate flex min-h-dvh flex-col overflow-hidden">
      <MosaicBackground className="-z-10" />
      <header className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
        <BrandLink />
        <ThemeToggle />
      </header>

      <main id="main" tabIndex={-1} className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-12 px-4 pt-8 pb-16 outline-none sm:px-6 md:pt-14">
        <section aria-labelledby="pick-heading" className="flex flex-col gap-6">
          <div className="flex max-w-2xl flex-col gap-3">
            <p className="eyebrow enter-rise">The demo company</p>
            <h1 id="pick-heading" className="text-3xl text-fg sm:text-4xl">
              Step in as <span className="text-kiln">anyone.</span>
            </h1>
            <p className="enter-rise text-lg text-fg-muted" style={{ "--stagger": 1 }}>
              Each person sees Verve through their own role: what they may read, change and approve. Pick one to
              begin.
            </p>
          </div>
          <Suspense fallback={null}>
            <ExpiredNotice searchParams={searchParams} />
          </Suspense>
          <Suspense fallback={<PersonaPickerSkeleton />}>
            <PersonaPicker />
          </Suspense>
        </section>

        <section aria-labelledby="classic-heading" className="glaze mx-auto flex w-full max-w-md flex-col gap-5 rounded-card p-6 sm:p-8">
          <div className="flex flex-col gap-1">
            <h2 id="classic-heading" className="text-xl text-fg">
              Sign in with your email
            </h2>
            <p className="text-md text-fg-muted">For accounts with a password.</p>
          </div>
          <ClassicSignInForm />
        </section>
      </main>
    </div>
  );
}
