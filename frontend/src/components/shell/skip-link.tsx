/** The first thing keyboard users reach: jumps past the navigation to the page content. */
export function SkipLink() {
  return (
    <a
      href="#main"
      className="sr-only rounded-tile bg-terracotta px-4 py-2 font-medium text-on-accent focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50"
    >
      Skip to content
    </a>
  );
}
