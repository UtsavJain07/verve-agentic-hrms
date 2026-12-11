import { Skeleton } from "@/components/ui/skeleton";
import { RingGauge, type RingTone } from "@/components/verve/ring-gauge";
import { Tile } from "@/components/verve/tile";
import type { Balance } from "@/lib/api/types";
import { formatDayCount, formatDays } from "@/lib/time/leave";

const TONES: readonly RingTone[] = ["terracotta", "jade", "marigold"];

/** Leave with a yearly quota gets a ring; the rest (granted when needed, or unpaid) a line of text. */
function split(balances: readonly Balance[]): { rings: Balance[]; others: Balance[] } {
  return {
    rings: balances.filter((item) => Number(item.annual_quota) > 0),
    others: balances.filter((item) => Number(item.annual_quota) <= 0),
  };
}

/**
 * One ring per kind of leave with a yearly quota: the ring is the balance
 * against the quota, and the numbers say the same in words, with what is
 * waiting for a decision and what is free to ask for.
 */
export function BalanceCards({ balances }: { balances: readonly Balance[] | null }) {
  if (balances === null) {
    return (
      <>
        <div className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }, (_, index) => (
            <Skeleton key={index} className="h-44 rounded-card" />
          ))}
        </div>
        <Skeleton className="h-16 rounded-card" />
      </>
    );
  }
  const { rings, others } = split(balances);
  return (
    <>
      <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
        {rings.map((item, index) => (
          <li key={item.leave_type_id} className="enter-tile" style={{ "--stagger": index }}>
            <Tile className="h-full" data-testid={`balance-${item.code}`} data-balance={item.balance} data-available={item.available}>
              <div className="flex items-center gap-5">
                <RingGauge value={Number(item.balance)} max={Number(item.annual_quota)} tone={TONES[index % TONES.length]} order={index}>
                  <span className="font-sans text-2xl leading-tight font-semibold text-fg tabular-nums">{formatDayCount(item.balance)}</span>
                  <span className="text-xs text-fg-muted">days left</span>
                </RingGauge>
                <div className="flex min-w-0 flex-col gap-2">
                  <h3 className="text-lg text-fg">{item.name}</h3>
                  <p className="text-sm text-fg-muted">
                    {formatDays(item.balance)} left of {formatDayCount(item.annual_quota)} a year
                  </p>
                  <dl className="grid grid-cols-[auto_auto] gap-x-3 gap-y-0.5 text-sm">
                    <dt className="text-fg-muted">Waiting</dt>
                    <dd className="text-fg tabular-nums">{formatDays(item.pending)}</dd>
                    <dt className="text-fg-muted">Free to ask for</dt>
                    <dd className="text-fg tabular-nums">{formatDays(item.available)}</dd>
                    <dt className="text-fg-muted">Taken this year</dt>
                    <dd className="text-fg tabular-nums">{formatDays(item.used_this_year)}</dd>
                  </dl>
                </div>
              </div>
            </Tile>
          </li>
        ))}
      </ul>
      {others.length > 0 && (
        <Tile tilt={false}>
          <ul aria-label="Other leave" className="flex flex-wrap gap-x-8 gap-y-2 text-md">
            {others.map((item) => (
              <li key={item.leave_type_id} data-testid={`balance-${item.code}`} data-balance={item.balance} className="flex items-baseline gap-2">
                <span className="text-fg">{item.name}</span>
                <span className="text-fg-muted">
                  {item.paid ? `${formatDays(item.balance)} granted` : `${formatDays(item.used_this_year)} taken this year`}
                </span>
              </li>
            ))}
          </ul>
        </Tile>
      )}
    </>
  );
}
