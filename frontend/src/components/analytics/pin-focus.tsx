import Link from "next/link";

import { PageProblem } from "@/components/feedback/page-problem";
import { Tile } from "@/components/verve/tile";
import { ANALYTICS_PERMISSION } from "@/lib/analytics/answers";
import { rowCountText } from "@/lib/charts/format";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";
import { can } from "@/lib/session/viewer";

import { ResultChart } from "./result-chart";
import { LazyUnpinButton } from "./lazy-buttons";
import { SqlView } from "./sql-view";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * One of the viewer's pinned charts, opened from its Command Center tile
 * (`?pin=<id>`): the chart run again just now, the question and SQL behind
 * it, and the button that unpins it. Nothing without a pin in the address,
 * or for a viewer who cannot use Analytics (the dashboards say why).
 */
export async function PinFocus({ searchParams }: { searchParams: SearchParams }) {
  const { pin: pinParam } = await searchParams;
  const pinId = typeof pinParam === "string" && pinParam !== "" ? pinParam : null;
  if (pinId === null) {
    return null;
  }
  const [viewer, api] = await Promise.all([getViewer(), pageApi()]);
  if (viewer === null || !can(viewer, ANALYTICS_PERMISSION)) {
    return null;
  }
  const result = await load(api.GET("/analytics/pins"));
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const pin = result.data.find((item) => item.id === pinId);

  return (
    <section aria-labelledby="pin-heading" data-testid="pin-focus" className="enter-rise flex flex-col gap-4">
      <h2 id="pin-heading" className="text-xl text-fg">
        Pinned chart
      </h2>
      {pin === undefined ? (
        <Tile variant="outline" tilt={false}>
          <p className="text-md text-fg-muted">
            That chart is not pinned any more.{" "}
            <Link href="/app" className="text-fg underline underline-offset-4">
              Back to the Command Center
            </Link>
          </p>
        </Tile>
      ) : (
        <Tile tilt={false} accent="terracotta">
          <div className="flex flex-col gap-4">
            <p className="text-sm text-fg-muted [overflow-wrap:anywhere]">You asked: “{pin.question}”</p>
            <ResultChart id={`pin-${pin.id}`} title={pin.title} chart={pin.chart} result={pin.result} problem={pin.problem} size="wide" headingLevel={3} />
            <div className="flex flex-wrap items-end justify-between gap-3">
              <p className="text-sm text-fg-muted">
                {pin.result !== null && `${rowCountText(pin.result.row_count)}, run again for you just now. `}
                It shows on the Command Center until you unpin it.
              </p>
              <LazyUnpinButton pinId={pin.id} />
            </div>
            <SqlView sql={pin.sql} />
          </div>
        </Tile>
      )}
    </section>
  );
}
