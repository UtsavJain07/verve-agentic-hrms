import { formatRupees } from "@/lib/payroll/money";
import { REBATE_RULE, TAX_BASIS, monthSentence, taxSums, type TaxLine } from "@/lib/payroll/tax";
import type { TaxView } from "@/lib/payroll/views";
import { cn } from "@/lib/utils";

const SIGNS: Record<NonNullable<TaxLine["sign"]>, { glyph: string; words: string }> = {
  minus: { glyph: "−", words: "less" },
  plus: { glyph: "+", words: "plus" },
};

/**
 * How this month's income tax was worked out, step by step and in plain
 * words: the law it follows, the year's income, the tax on it, and how what
 * is left is spread over the months to come.
 */
export function TaxExplainer({ tax, fy }: { tax: TaxView | null; fy: string }) {
  return (
    <section
      aria-labelledby="tax-heading"
      className="flex flex-col gap-4 rounded-tile border border-grout bg-surface-1 p-4 break-inside-avoid sm:p-5"
      data-testid="tax-explainer"
    >
      <div className="flex flex-col gap-1">
        <h2 id="tax-heading" className="text-lg text-fg">
          How your income tax was worked out
        </h2>
        {tax !== null && (
          <p className="text-md text-fg-muted" data-testid="tax-basis">
            {TAX_BASIS}
          </p>
        )}
      </div>

      {tax === null ? (
        <p className="text-md text-fg-muted">This payslip has no income tax projection.</p>
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            {taxSums(tax, fy).map((sum) => (
              <table key={sum.id} className="w-full text-md">
                <caption className="pb-2 text-left text-sm font-medium text-fg">{sum.title}</caption>
                <tbody>
                  {sum.lines.map((line) => (
                    <tr key={line.id} className={cn(line.total && "border-t border-grout-strong")}>
                      <th scope="row" className={cn("py-1 pr-3 text-left font-normal", line.total ? "text-fg" : "text-fg-muted")}>
                        {line.sign && (
                          <span className="mr-1.5 inline-block w-3 text-fg-muted">
                            <span aria-hidden>{SIGNS[line.sign].glyph}</span>
                            <span className="sr-only">{SIGNS[line.sign].words} </span>
                          </span>
                        )}
                        {line.label}
                      </th>
                      <td className={cn("py-1 text-right tabular-nums", line.total ? "font-semibold text-fg" : "text-fg")}>{formatRupees(line.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
          </div>
          <p className="text-sm text-fg-muted" data-testid="tax-rebate-rule">
            {REBATE_RULE}
          </p>
          <p className="rounded-tile bg-surface-2 px-3 py-2.5 text-md text-fg" data-testid="tax-month">
            {monthSentence(tax)} <span className="font-semibold">This month: {formatRupees(tax.tds)}.</span>
          </p>
        </>
      )}
    </section>
  );
}
