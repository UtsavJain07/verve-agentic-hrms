"use client";

import { useId } from "react";
import { CalendarOff, TriangleAlert, X } from "lucide-react";

import { FieldMessages } from "@/components/ui/field-message";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { PersonView } from "@/lib/performance/types";
import { MAX_PANEL, leaveText, type PanelLeave } from "@/lib/recruiting/interviews";
import { cn } from "@/lib/utils";

import { PersonSearch } from "./person-search";

interface PanelPickerProps {
  panel: readonly PersonView[];
  onChange: (panel: PersonView[]) => void;
  /** Who is on leave on the interview's day, by employee id; null while it loads. */
  leave: ReadonlyMap<string, PanelLeave> | null;
  /** People who stay on the panel whatever happens: their scorecard is in. */
  locked?: readonly string[];
  error?: string;
}

/**
 * The interview's panel: one to five people from anywhere in the company,
 * each with any leave they have that day beside their name (the server does
 * not check for clashes, so this is where they show). People are added from
 * a directory search and removed with their own button, except anyone whose
 * scorecard is in: their seat stays.
 */
export function PanelPicker({ panel, onChange, leave, locked = [], error }: PanelPickerProps) {
  const id = useId();
  const full = panel.length >= MAX_PANEL;

  function remove(person: PersonView, button: HTMLElement) {
    const picker = button.closest<HTMLElement>("[data-panel-picker]");
    onChange(panel.filter((member) => member.id !== person.id));
    // The button leaves with the person, so focus moves on to the search box, which the room just made shows.
    requestAnimationFrame(() => picker?.querySelector<HTMLElement>("input[type='search']")?.focus());
  }

  return (
    <div className="flex flex-col gap-3" data-panel-picker data-testid="panel-picker">
      {panel.length > 0 && (
        <ul aria-label="The panel" className="flex flex-col gap-2">
          {panel.map((person) => (
            <PanelMember
              key={person.id}
              person={person}
              leave={leave?.get(person.id) ?? null}
              locked={locked.includes(person.id)}
              onRemove={(button) => remove(person, button)}
            />
          ))}
        </ul>
      )}
      {leave === null && panel.length > 0 && <p className="text-sm text-fg-muted">Checking who is on leave that day…</p>}
      {full ? (
        <p className="text-sm text-fg-muted">The panel is full: a panel has at most {MAX_PANEL} people.</p>
      ) : (
        <PersonSearch
          label={panel.length === 0 ? "Add the panel" : "Add someone else"}
          hint="Anyone in the company can sit on a panel. Their leave for the day shows beside them."
          exclude={panel.map((person) => person.id)}
          onPick={(person) => onChange([...panel, person])}
          error={error}
        />
      )}
      {full && <FieldMessages id={id} error={error} />}
    </div>
  );
}

interface PanelMemberProps {
  person: PersonView;
  leave: PanelLeave | null;
  locked: boolean;
  onRemove: (button: HTMLElement) => void;
}

function PanelMember({ person, leave, locked, onRemove }: PanelMemberProps) {
  return (
    <li className="flex items-start gap-3 rounded-tile border border-grout bg-surface-1 px-3 py-2.5" data-testid="panel-member">
      <TileAvatar name={person.name} color={person.tileColor} size="sm" />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-md text-fg">{person.name}</span>
        {person.title && <span className="truncate text-xs text-fg-muted">{person.title}</span>}
        {leave && <LeaveNote leave={leave} />}
        {locked && <span className="text-sm text-fg-muted">Their scorecard is in, so they stay on the panel.</span>}
      </div>
      {!locked && (
        <button
          type="button"
          onClick={(event) => onRemove(event.currentTarget)}
          aria-label={`Remove ${person.name} from the panel`}
          className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-[8px] text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg"
        >
          <X aria-hidden className="size-4" />
        </button>
      )}
    </li>
  );
}

/** Someone's leave that day in words; marked as a warning when it overlaps the interview. */
function LeaveNote({ leave }: { leave: PanelLeave }) {
  const Icon = leave.clashes ? TriangleAlert : CalendarOff;
  return (
    <span className={cn("flex items-start gap-1.5 text-sm", leave.clashes ? "text-fg" : "text-fg-muted")} data-testid="leave-note">
      <Icon aria-hidden className={cn("mt-0.5 size-3.5 shrink-0", leave.clashes ? "text-marigold" : "text-fg-muted")} />
      {leaveText(leave)}
    </span>
  );
}
