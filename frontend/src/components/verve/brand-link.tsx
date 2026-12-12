import Link from "next/link";

import { cn } from "@/lib/utils";

import { BRAND_LINK_CLASS, BrandMark } from "./brand-mark";

/**
 * The logo and the "Verve" wordmark, linking home. Inside the app, pass
 * `prefetch={false}`: the link is on screen on every page, and prefetching
 * the public home page would load its route and stylesheet each time for a
 * link people rarely follow.
 */
export function BrandLink({ className, prefetch }: { className?: string; prefetch?: false }) {
  return (
    <Link href="/" prefetch={prefetch} className={cn(BRAND_LINK_CLASS, className)}>
      <BrandMark />
    </Link>
  );
}
