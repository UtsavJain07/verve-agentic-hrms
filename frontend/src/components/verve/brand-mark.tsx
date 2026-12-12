import { Logo } from "./logo";

/** The classes of a link around the brand mark. */
export const BRAND_LINK_CLASS = "inline-flex items-center gap-2.5 rounded-tile";

/** The logo and the "Verve" wordmark, for a link to wrap. */
export function BrandMark() {
  return (
    <>
      <Logo decorative size={28} />
      <span className="font-display text-lg font-semibold tracking-tight text-fg">Verve</span>
    </>
  );
}
