"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { AgentMark } from "@/components/verve/agent-mark";
import { cn } from "@/lib/utils";

import { currentLink, type NavLink } from "./navigation";

/**
 * A link's icon, or Vera's agent mark in its place. The mark is a 12 px tile
 * with 2 px on each side, so it takes the 16 px of an icon and the labels of
 * a list line up. `className` sizes the icon.
 */
export function NavLinkIcon({ link, className = "size-4" }: { link: NavLink; className?: string }) {
  if (link.mark === "agent") {
    return <AgentMark className="mx-0.5 size-3" />;
  }
  const Icon = link.icon;
  return <Icon aria-hidden className={className} strokeWidth={1.75} />;
}

interface NavListProps {
  /** The eyebrow above the links; it also names the list for screen readers. */
  title: string;
  links: readonly NavLink[];
  /** The page being shown, or null while it is not known yet (nothing is marked then). */
  pathname: string | null;
}

/** One titled group of sidebar links, with the current page marked. */
export function NavList({ title, links, pathname }: NavListProps) {
  const titleId = `nav-${title.toLowerCase().replaceAll(" ", "-")}`;
  // Decided over the whole sidebar, so a page below two links marks only the closer one.
  const current = pathname === null ? undefined : currentLink(pathname);
  return (
    <div className="flex flex-col gap-2">
      <p id={titleId} className="eyebrow px-3">
        {title}
      </p>
      <ul aria-labelledby={titleId} className="flex flex-col gap-1">
        {links.map((link) => {
          const { href, label } = link;
          const active = href === current?.href;
          return (
            <li key={href}>
              <Link
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative flex h-10 items-center gap-3 rounded-tile px-3 text-md",
                  active ? "bg-surface-3 text-fg shadow-glaze" : "text-fg-muted hover:bg-surface-2 hover:text-fg",
                )}
              >
                {active && <span aria-hidden className="absolute inset-y-2.5 left-0 w-0.5 rounded-chip bg-terracotta" />}
                <NavLinkIcon link={link} />
                {label}
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function CurrentNavList(props: Omit<NavListProps, "pathname">) {
  return <NavList {...props} pathname={usePathname()} />;
}

/**
 * A NavList that marks the page being shown. On pages whose address holds an
 * id, such as a profile, the address is known only per request, so the plain
 * list is sent first and the marked one replaces it a moment later. Every
 * other page is built with the right link marked from the start.
 */
export function LiveNavList(props: Omit<NavListProps, "pathname">) {
  return (
    <Suspense fallback={<NavList {...props} pathname={null} />}>
      <CurrentNavList {...props} />
    </Suspense>
  );
}
