import type { GuardrailEvent, GuardrailSummary } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";
import { formatCompanyTime } from "@/lib/people/timeline";
import { formatCount } from "@/lib/quality/format";
import { ACTION_NAMES, ACTION_ORDER, CHANNEL_NAMES, CHECK_NAMES, SOURCE_NAMES, outcomeName, totalEvents } from "@/lib/quality/guardrails";

import { GuardrailLoader } from "./guardrail-loader";
import { Section } from "./section";

/** How many of the latest events the panel lists. */
export const LATEST_EVENTS = 20;

/** Counts as a small definition list: "Flagged 12", "Blocked 3". */
function Counts({ label, entries, testId }: { label: string; entries: readonly (readonly [string, number])[]; testId: string }) {
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-md text-fg">{label}</h3>
      {entries.length === 0 ? (
        <p className="text-sm text-fg-muted">None in these days.</p>
      ) : (
        <dl className="flex flex-wrap gap-x-6 gap-y-2" data-testid={testId}>
          {entries.map(([name, count]) => (
            <div key={name} className="flex flex-col gap-0.5">
              <dt className="text-xs text-fg-muted">{name}</dt>
              <dd className="text-lg text-fg tabular-nums">{formatCount(count)}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

/** The latest events: which check spoke, what it did, how it decided, where, and when. Never the text it read. */
function EventTable({ events }: { events: readonly GuardrailEvent[] }) {
  if (events.length === 0) {
    return <p className="text-sm text-fg-muted">No guardrail event yet.</p>;
  }
  return (
    <div role="group" aria-labelledby="guardrail-events-caption" tabIndex={0} className="max-h-[28rem] overflow-auto rounded-tile border border-grout-strong bg-surface-1">
      <table className="w-full border-collapse text-sm" data-testid="guardrail-events">
        <caption id="guardrail-events-caption" className="px-3 pt-2.5 pb-1 text-left text-sm text-fg-muted">
          The latest {LATEST_EVENTS} guardrail events, newest first
        </caption>
        <thead className="sticky top-0 bg-surface-2">
          <tr>
            {["Check", "Action", "Decided by", "Where", "When"].map((name) => (
              <th key={name} scope="col" className="border-b border-grout-strong px-3 py-2 text-left font-medium whitespace-nowrap text-fg">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {events.map((event) => (
            <tr key={event.id} className="border-b border-grout last:border-b-0" data-check={event.check} data-action={event.action}>
              <td className="px-3 py-1.5 text-fg">{CHECK_NAMES[event.check]}</td>
              <td className="px-3 py-1.5 text-fg">{ACTION_NAMES[event.action]}</td>
              <td className="px-3 py-1.5 text-fg">{SOURCE_NAMES[event.source]}</td>
              <td className="px-3 py-1.5 text-fg">{CHANNEL_NAMES[event.channel]}</td>
              <td className="px-3 py-1.5 whitespace-nowrap text-fg-muted">
                <time dateTime={event.at}>{formatCompanyTime(event.at)}</time>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface GuardrailPanelProps {
  summary: GuardrailSummary;
  /** The latest events, or why they could not be read. */
  events: Settled<{ items: GuardrailEvent[] }>;
}

/**
 * The guardrails over the last days: a stacked chart of events by check
 * (drawn after the page loads), the totals by action, the latest events,
 * and the resume guard's checks by outcome. Counts and names only.
 */
export function GuardrailPanel({ summary, events }: GuardrailPanelProps) {
  const total = totalEvents(summary.by_day);
  const byAction = ACTION_ORDER.map((action) => [ACTION_NAMES[action], summary.by_action[action] ?? 0] as const);
  const resumeChecks = Object.entries(summary.resume_checks)
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([outcome, count]) => [outcomeName(outcome), count] as const);
  return (
    <Section
      id="guardrails"
      title="Guardrail events"
      description={`What the checks on every answer flagged, regenerated, replaced or blocked over the last ${summary.days} days: ${formatCount(total)} ${total === 1 ? "event" : "events"} in all.`}
    >
      {total === 0 ? (
        <p className="text-md text-fg-muted">No guardrail events in the last {summary.days} days.</p>
      ) : (
        <GuardrailLoader byDay={summary.by_day} days={summary.days} />
      )}
      <div className="grid gap-6 md:grid-cols-2">
        <Counts label="By action" entries={byAction} testId="guardrail-actions" />
        <Counts label="Resume guard checks" entries={resumeChecks} testId="resume-checks" />
      </div>
      <div className="flex flex-col gap-2">
        <h3 className="text-md text-fg">Latest events</h3>
        {events.ok ? <EventTable events={events.data.items.slice(0, LATEST_EVENTS)} /> : <p className="text-sm text-fg-muted">The latest events could not be read: {events.problem.title}.</p>}
      </div>
    </Section>
  );
}
