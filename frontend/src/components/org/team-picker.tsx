import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import type { TeamLead } from "@/lib/org/teams";

interface TeamPickerProps {
  /** The page the form reloads, with the chosen team in its address. */
  action: string;
  /** The query parameter that names the team on this page. */
  name: "manager" | "team";
  leads: readonly TeamLead[];
  /** The team on show; undefined for the viewer's own. */
  value: string | undefined;
  /** What the first choice, the viewer's own team, is called on this page. */
  ownLabel: string;
  /** Other query values to keep, such as the day or the month on show. */
  keep?: Readonly<Record<string, string | undefined>>;
}

/**
 * A choice of team for HR and admins, who may look at any team. It is a
 * plain form: choosing a team and pressing Show reloads the page for it, so
 * it needs no script.
 */
export function TeamPicker({ action, name, leads, value, ownLabel, keep = {} }: TeamPickerProps) {
  return (
    <form method="get" action={action} className="flex flex-wrap items-end gap-3">
      {Object.entries(keep).map(([key, kept]) => kept && <input key={key} type="hidden" name={key} value={kept} />)}
      <SelectField id={`${name}-picker`} label="Team" name={name} defaultValue={value ?? ""} className="w-full sm:w-80">
        <option value="">{ownLabel}</option>
        {leads.map((lead) => (
          <option key={lead.id} value={lead.id}>
            {lead.name}, {lead.title}
          </option>
        ))}
      </SelectField>
      <Button type="submit" variant="secondary">
        Show
      </Button>
    </form>
  );
}
