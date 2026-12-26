import { worstPairRows, type FairnessWorstPair } from "@/lib/recruiting/fairness";

interface WorstPairsProps {
  pairs: readonly FairnessWorstPair[];
  /** Each application's applicant as the job's screening list names them now: a name, or a label in a blind job. */
  candidates: ReadonlyMap<string, string>;
}

/** The pairs whose total moved most when one thing was swapped, largest change first. */
export function WorstPairs({ pairs, candidates }: WorstPairsProps) {
  if (pairs.length === 0) {
    return <p className="text-md text-fg-muted">No swap changed a total.</p>;
  }
  return (
    <div className="overflow-x-auto rounded-tile border border-grout">
      <table className="w-full text-left text-md" data-testid="worst-pairs">
        <caption className="sr-only">The pairs that moved most, largest change first</caption>
        <thead className="bg-surface-2 text-sm text-fg-muted">
          <tr>
            <th scope="col" className="px-4 py-2.5 font-normal">
              Applicant
            </th>
            <th scope="col" className="px-4 py-2.5 font-normal">
              Swap
            </th>
            <th scope="col" className="px-4 py-2.5 font-normal">
              Replaced
            </th>
            <th scope="col" className="px-4 py-2.5 text-right font-normal">
              Change
            </th>
          </tr>
        </thead>
        <tbody>
          {worstPairRows(pairs, candidates).map((row) => (
            <tr key={row.key} className="border-t border-grout" data-testid="worst-pair">
              <td className="px-4 py-2.5 text-fg">{row.candidate}</td>
              <td className="px-4 py-2.5 text-fg">{row.kind}</td>
              <td className="px-4 py-2.5 text-fg-muted">{row.swapped}</td>
              <td className="px-4 py-2.5 text-right text-fg tabular-nums">{row.delta}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
