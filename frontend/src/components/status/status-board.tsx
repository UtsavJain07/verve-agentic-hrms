"use client";

import type { ReactNode } from "react";

import { useReadiness } from "@/lib/system/queries";
import { deriveComponents, deriveOverallState, describeOverall } from "@/lib/system/status";

import { ComponentTile } from "./component-tile";
import { MetaPanel } from "./meta-panel";
import { OverallBanner } from "./overall-banner";
import { TILE_SPAN } from "./status-display";
import { ChecksSkeleton } from "./status-skeletons";

function Section({ id, title, description, children }: { id: string; title: string; description: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-5">
      <div className="flex flex-col gap-1">
        <h2 id={id} className="text-xl text-fg">
          {title}
        </h2>
        <p className="text-md text-fg-muted">{description}</p>
      </div>
      {children}
    </section>
  );
}

/**
 * The live status page: the overall verdict, one tile per part of the system
 * and the build details. It polls through this web app's API proxy every
 * 10 seconds, and every outcome (including no answer at all) has its own view.
 */
export function StatusBoard({ webVersion }: { webVersion: string }) {
  const readiness = useReadiness();
  const result = readiness.data;
  const state = deriveOverallState(result);
  const components = result ? deriveComponents(result) : [];
  const { title, description } = describeOverall(state, components);

  return (
    <div className="flex flex-col gap-12">
      <OverallBanner
        state={state}
        title={title}
        description={description}
        checkedAt={readiness.dataUpdatedAt}
        checking={readiness.isFetching}
        // Joins a check already in flight instead of cancelling it.
        onCheckNow={() => void readiness.refetch({ cancelRefetch: false })}
      />

      <Section id="checks-heading" title="Checks" description="Each part of Verve, as the API sees it right now.">
        {result ? (
          <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-6">
            {components.map((component, index) => (
              <ComponentTile key={component.id} component={component} index={index} className={TILE_SPAN[component.id]} />
            ))}
          </ul>
        ) : (
          <ChecksSkeleton />
        )}
      </Section>

      <Section id="deployment-heading" title="This deployment" description="What is running, and the time it runs on.">
        <MetaPanel webVersion={webVersion} />
      </Section>
    </div>
  );
}
