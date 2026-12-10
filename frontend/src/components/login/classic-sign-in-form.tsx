"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { signInErrorMessage, signInWithPassword } from "@/lib/auth/sign-in";

import { nextPathFromLocation } from "./next-path";

const FIELD =
  "h-11 w-full rounded-tile border border-grout-strong bg-surface-1 px-3 text-base text-fg placeholder:text-fg-muted/70 focus-visible:outline-2 focus-visible:outline-offset-2";

/**
 * Email and password sign-in. The browser checks that both are filled in;
 * the API checks everything else and answers with one generic message for a
 * wrong email or password, so the form never reveals which accounts exist.
 */
export function ClassicSignInForm() {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setPending(true);
    setError(null);
    const result = await signInWithPassword(String(form.get("email") ?? ""), String(form.get("password") ?? ""));
    if (result.ok) {
      router.replace(nextPathFromLocation());
      return;
    }
    setPending(false);
    setError(signInErrorMessage(result));
  }

  return (
    <form onSubmit={(event) => void handleSubmit(event)} className="flex flex-col gap-4" aria-describedby={error ? "sign-in-error" : undefined}>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="email" className="text-md font-medium text-fg">
          Work email
        </label>
        <input id="email" name="email" type="email" autoComplete="username" required maxLength={254} className={FIELD} />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="password" className="text-md font-medium text-fg">
          Password
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          maxLength={128}
          className={FIELD}
        />
      </div>
      {error && (
        <p id="sign-in-error" role="alert" className="rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
          {error}
        </p>
      )}
      <Button type="submit" size="lg" disabled={pending}>
        {pending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
        {pending ? "Signing in…" : "Sign in"}
      </Button>
    </form>
  );
}
