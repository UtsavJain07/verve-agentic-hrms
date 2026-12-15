import Link from "next/link";

import { BrandLink } from "@/components/verve/brand-link";
import { Copyright } from "@/components/verve/copyright";
import { RELEASE_NAME } from "@/lib/app-version";

// Careers is here as well as in the header, which hides it on narrow phones.
const FOOTER_LINKS = [
  { href: "/app", label: "Open the app" },
  { href: "/careers", label: "Careers" },
  { href: "/status", label: "System status" },
] as const;

/** The footer of the public pages. */
export function SiteFooter({ version }: { version: string }) {
  return (
    <footer className="border-t border-grout">
      <div className="mx-auto flex max-w-6xl flex-col gap-8 px-4 py-10 sm:px-6 md:flex-row md:items-center md:justify-between">
        <div className="flex flex-col gap-2">
          <BrandLink />
          <p className="text-md text-fg-muted">Every person, one piece of the whole.</p>
        </div>
        <nav aria-label="Footer">
          <ul className="flex flex-wrap gap-x-6 gap-y-2 text-md">
            {FOOTER_LINKS.map(({ href, label }) => (
              <li key={href}>
                <Link href={href} className="rounded-tile text-fg-muted hover:text-fg">
                  {label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <div className="flex flex-col gap-2 md:items-end">
          <p className="text-sm text-fg-muted">
            {RELEASE_NAME} release <span className="font-mono text-fg">v{version}</span>
          </p>
          <Copyright />
        </div>
      </div>
    </footer>
  );
}
