import type { ReactNode } from "react";

interface SectionProps {
  /** The heading's id, also the section's anchor. */
  id: string;
  title: string;
  /** One sentence under the heading. */
  description?: ReactNode;
  /** Something small beside the heading, such as the run it shows. */
  aside?: ReactNode;
  children: ReactNode;
}

/** A part of a Quality page: a region named by its level-two heading. */
export function Section({ id, title, description, aside, children }: SectionProps) {
  return (
    <section aria-labelledby={id} data-testid={`section-${id}`} className="flex scroll-mt-24 flex-col gap-4">
      <header className="flex flex-col gap-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 id={id} className="text-xl text-fg">
            {title}
          </h2>
          {aside}
        </div>
        {description && <p className="max-w-prose text-sm text-fg-muted">{description}</p>}
      </header>
      {children}
    </section>
  );
}
