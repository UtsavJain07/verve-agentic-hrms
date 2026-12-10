"use client";

import type { ReactNode } from "react";
import { CircleAlert, Clock, Snowflake } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { Tile } from "@/components/verve/tile";
import { ProblemError } from "@/lib/problem";
import { formatCalendarDate, formatClockTime } from "@/lib/system/format";
import { useMeta } from "@/lib/system/queries";
import type { MetaResponse } from "@/lib/system/types";
import { cn } from "@/lib/utils";

const PROFILE_LABELS: Record<MetaResponse["profile"], string> = {
  dev: "Development",
  test: "Test",
  demo: "Demo",
  prod: "Production",
};

const LLM_MODE_LABELS: Record<MetaResponse["llm_mode"], string> = {
  live: "Live",
  record: "Record",
  replay: "Replay",
  replay_or_record: "Replay or record",
  fake: "Fake",
};

/** Why /meta failed, in a sentence: the problem the proxy or API sent, or a network failure. */
function unavailableReason(error: Error): string {
  return error instanceof ProblemError
    ? (error.problem.detail ?? error.problem.title)
    : "Your browser could not reach Verve.";
}

/** A full 40-character commit hash is shortened to the usual 7; anything else is shown as sent. */
function shortCommit(commit: string): string {
  return /^[0-9a-f]{40}$/i.test(commit) ? commit.slice(0, 7) : commit;
}

interface Fact {
  label: string;
  value: ReactNode;
  mono?: boolean;
}

function FactList({ facts }: { facts: readonly Fact[] }) {
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-3 text-md">
      {facts.map(({ label, value, mono }) => (
        <div key={label} className="contents">
          <dt className="text-fg-muted">{label}</dt>
          <dd className={cn("text-right text-fg wrap-anywhere", mono && "font-mono text-sm leading-[inherit]")}>
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function PanelTile({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Tile tilt={false}>
      <h3 className="mb-5 text-lg text-fg">{title}</h3>
      {children}
    </Tile>
  );
}

function FactsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="flex flex-col gap-3">
      {Array.from({ length: rows }, (_, row) => (
        <Skeleton key={row} className="h-5" />
      ))}
    </div>
  );
}

/**
 * What is running, from the API's /meta: build, profile, LLM mode and the
 * application clock (frozen in test and replay modes). The web app's own
 * version comes from the server, so it shows even while the API is down.
 */
export function MetaPanel({ webVersion }: { webVersion: string }) {
  const meta = useMeta();

  if (meta.isError) {
    return (
      <Tile tilt={false} data-testid="meta-unavailable">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-start gap-3 text-md text-fg-muted">
            <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
            <span>
              <span className="font-medium text-fg">Build details are unavailable.</span>{" "}
              {unavailableReason(meta.error)} They come back with the API.
            </span>
          </p>
          <p className="shrink-0 text-md text-fg-muted">
            Web app <span className="font-mono text-sm text-fg">v{webVersion}</span>
          </p>
        </div>
      </Tile>
    );
  }

  const data = meta.data;
  const ClockIcon = data?.clock.frozen ? Snowflake : Clock;

  return (
    <div className="grid gap-grout md:grid-cols-2">
      <PanelTile title="Build">
        {data ? (
          <FactList
            facts={[
              { label: "API release", value: `v${data.version}`, mono: true },
              { label: "Web app", value: `v${webVersion}`, mono: true },
              { label: "Commit", value: shortCommit(data.commit), mono: true },
              { label: "API version", value: data.api_version, mono: true },
              { label: "Profile", value: PROFILE_LABELS[data.profile] },
              { label: "LLM mode", value: LLM_MODE_LABELS[data.llm_mode] },
            ]}
          />
        ) : (
          <FactsSkeleton rows={6} />
        )}
      </PanelTile>
      <PanelTile title="Clock">
        {data ? (
          <FactList
            facts={[
              {
                label: "Mode",
                value: (
                  <span className="inline-flex items-center gap-1.5">
                    <ClockIcon aria-hidden className="size-4 text-fg-muted" />
                    {data.clock.frozen ? "Frozen" : "Live"}
                  </span>
                ),
              },
              { label: "Company date", value: formatCalendarDate(data.clock.today) },
              { label: "Time zone", value: data.clock.timezone },
              { label: "Time at last check", value: formatClockTime(data.clock.now, data.clock.timezone), mono: true },
            ]}
          />
        ) : (
          <FactsSkeleton rows={4} />
        )}
      </PanelTile>
    </div>
  );
}
