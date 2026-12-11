import { RingGauge, type RingTone } from "@/components/verve/ring-gauge";
import { Tile } from "@/components/verve/tile";
import type { Balances } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";
import { formatDayCount, formatDays } from "@/lib/time/leave";

import { TileFooterLink } from "./tile-footer-link";

const TONES: readonly RingTone[] = ["terracotta", "jade", "marigold"];

/** The viewer's leave with a yearly quota, as small rings: what is left of the year's days. */
export function MyBalances({ result }: { result: Settled<Balances> }) {
  const rings = result.ok ? result.data.items.filter((item) => Number(item.annual_quota) > 0).slice(0, TONES.length) : [];
  return (
    <Tile tilt={false} className="h-full min-h-56" data-testid="my-balances">
      <div className="flex h-full flex-col gap-4">
        <h3 className="text-lg text-fg">Your leave</h3>
        {!result.ok ? (
          <p className="text-md text-fg-muted">This could not be loaded just now.</p>
        ) : (
          <ul className="flex flex-wrap gap-5">
            {rings.map((item, index) => (
              <li key={item.leave_type_id} className="flex flex-col items-center gap-1.5">
                <RingGauge value={Number(item.balance)} max={Number(item.annual_quota)} size="sm" tone={TONES[index]} order={index}>
                  <span className="font-sans text-md font-semibold text-fg tabular-nums">{formatDayCount(item.balance)}</span>
                </RingGauge>
                <span className="text-sm text-fg-muted">
                  {item.code}
                  <span className="sr-only">
                    , {item.name}: {formatDays(item.balance)} left
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
        <TileFooterLink href="/app/leave">Plan leave</TileFooterLink>
      </div>
    </Tile>
  );
}
