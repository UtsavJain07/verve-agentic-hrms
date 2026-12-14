"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, LoaderCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Persona, PersonaCard } from "@/lib/api/types";
import { signInAsPersona, signInErrorMessage } from "@/lib/auth/sign-in";
import { ROLE_LABELS } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { nextPathFromLocation } from "./next-path";

/** What each demo person shows about Verve, in a few words. */
const WHAT_YOU_SEE: Record<Persona, string> = {
  priya: "The directory, your own profile, and answers from policies.",
  arjun: "Your team's private details and the jobs you hire for.",
  meera: "Hiring and offers, every profile, publishing policies.",
  rohan: "Onboarding, finalizing payroll and the audit log.",
  kabir: "User accounts and roles, and audited pay reads.",
};

/**
 * The role picker: one card per demo person. Choosing a card signs in as
 * that person and opens the page the visitor was heading for. Each card's
 * avatar assembles itself from tiles as the cards arrive.
 */
export function PersonaCards({ personas }: { personas: PersonaCard[] }) {
  const router = useRouter();
  const [pending, setPending] = useState<Persona | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function choose(persona: Persona) {
    setPending(persona);
    setError(null);
    const result = await signInAsPersona(persona);
    if (result.ok) {
      router.replace(nextPathFromLocation());
      return;
    }
    setPending(null);
    setError(signInErrorMessage(result));
  }

  return (
    <div className="flex flex-col gap-4">
      {error && (
        <p role="alert" className="rounded-tile border border-vermilion/45 bg-vermilion/10 px-4 py-3 text-md text-fg">
          {error}
        </p>
      )}
      <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-5" aria-label="Demo people">
        {personas.map((card, index) => {
          const busy = pending === card.persona;
          return (
            <li key={card.persona} className="enter-tile" style={{ "--stagger": index + 2 }}>
              <button
                type="button"
                onClick={() => void choose(card.persona)}
                disabled={pending !== null}
                aria-busy={busy}
                data-testid={`persona-${card.persona}`}
                className={cn(
                  "group/card glaze relative flex h-full w-full cursor-pointer flex-col gap-4 overflow-hidden rounded-card p-5 text-left",
                  "transition-transform duration-ui ease-snappy hover:-translate-y-1 focus-glow motion-reduce:transition-none motion-reduce:hover:translate-y-0",
                  "disabled:cursor-default disabled:opacity-60",
                  busy && "disabled:opacity-100",
                )}
              >
                {/* A soft wash of the person's colour behind the avatar. */}
                <span
                  aria-hidden
                  className="pointer-events-none absolute -top-10 -left-10 size-36 rounded-full opacity-25 blur-2xl"
                  style={{ backgroundColor: card.tile_color }}
                />
                <TileAvatar name={card.name} color={card.tile_color} size="lg" assemble order={index} />
                <span className="flex flex-col gap-1">
                  <span className="font-display text-lg font-semibold text-fg">{card.name}</span>
                  <span className="text-md text-fg-muted">{card.title}</span>
                  <span className="text-sm text-fg-muted">{card.department}</span>
                </span>
                <span className="text-sm text-fg-muted">{WHAT_YOU_SEE[card.persona]}</span>
                <span className="mt-auto flex items-center justify-between gap-2">
                  <Badge tone="neutral">{ROLE_LABELS[card.role]}</Badge>
                  {busy ? (
                    <span className="flex items-center gap-1.5 text-sm text-fg">
                      <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
                      Signing in…
                    </span>
                  ) : (
                    <span className="flex items-center gap-1 text-sm text-fg-muted transition-transform duration-ui group-hover/card:translate-x-0.5 group-hover/card:text-fg motion-reduce:transition-none">
                      Sign in
                      <ArrowRight aria-hidden className="size-4" />
                    </span>
                  )}
                </span>
                <span className="sr-only">as {card.name}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
