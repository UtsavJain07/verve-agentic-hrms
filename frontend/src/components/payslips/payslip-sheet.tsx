"use client";

import { Printer } from "lucide-react";

import { Button } from "@/components/ui/button";
import { formatRupees } from "@/lib/payroll/money";
import { daysSentence, grossParts, linesOf } from "@/lib/payroll/payslip";
import { financialYearOf, periodLabel } from "@/lib/payroll/period";
import type { PayslipLineView, PayslipPerson, PayslipView } from "@/lib/payroll/views";
import { formatDayCount, formatDays } from "@/lib/time/leave";

import { PayDonut } from "./pay-donut";
import { PayslipPrintStyles } from "./print-styles";
import { TaxExplainer } from "./tax-explainer";

/** The words every payslip ends with. */
export const PAYSLIP_FOOTER = "Simplified and illustrative; not tax advice.";

/**
 * One payslip, on screen and on paper: who it is for as they were that
 * month, the days paid, where gross pay went (a donut with a legend and a
 * table), every line, how income tax was worked out, and the rules it was
 * computed under. "Print" gives an A4 page without the workspace around it.
 */
export function PayslipSheet({ payslip }: { payslip: PayslipView }) {
  const label = periodLabel(payslip.period);
  const earnings = linesOf(payslip.lines, "earning");
  const deductions = linesOf(payslip.lines, "deduction");
  const employer = linesOf(payslip.lines, "employer");

  return (
    <article data-payslip-sheet data-testid="payslip" aria-labelledby="payslip-title" className="flex flex-col gap-6 print:gap-4">
      <PayslipPrintStyles />

      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <p className="eyebrow">Payslip</p>
          <h2 id="payslip-title" className="text-2xl text-fg">
            {label}
          </h2>
          <p className="text-md text-fg-muted">
            <span className="text-fg">{payslip.person.name}</span> <span className="font-mono">{payslip.person.code}</span>
          </p>
        </div>
        <Button type="button" variant="secondary" onClick={() => window.print()} className="print:hidden">
          <Printer aria-hidden />
          Print
        </Button>
      </div>

      <PersonFacts person={payslip.person} />

      <section
        aria-labelledby="payslip-pay"
        className="grid items-center gap-6 rounded-tile border border-grout bg-surface-1 p-4 break-inside-avoid sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)] sm:p-5"
      >
        <div className="flex flex-col gap-2">
          <h3 id="payslip-pay" className="text-sm text-fg-muted">
            Net pay
          </h3>
          <p className="text-3xl font-semibold text-fg tabular-nums" data-testid="payslip-net">
            {formatRupees(payslip.net, { paise: true })}
          </p>
          <p className="text-md text-fg-muted">
            {formatRupees(payslip.gross)} gross, less {formatRupees(payslip.deductions)} of deductions.
          </p>
          <p className="text-md text-fg" data-testid="payslip-days">
            {daysSentence(payslip)}
          </p>
          <p className="text-sm text-fg-muted">Monthly cost to company: {formatRupees(payslip.monthlyCtc)}.</p>
        </div>
        <PayDonut parts={grossParts(payslip)} wholeLabel="Gross pay" caption={`Where ${label}'s gross pay went`} size="lg">
          <span className="text-xs text-fg-muted">Gross</span>
          <span className="text-md font-semibold text-fg tabular-nums">{formatRupees(payslip.gross, { compact: true })}</span>
        </PayDonut>
      </section>

      <div className="grid gap-4 sm:grid-cols-2">
        <LineTable title="Earnings" lines={earnings} totalLabel="Gross pay" total={payslip.gross} />
        <LineTable title="Deductions" lines={deductions} totalLabel="Total deductions" total={payslip.deductions} />
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <LineTable
          title="Paid by the company on top"
          note="The company pays these on top of your gross pay; nothing is taken from your pay for them."
          lines={employer}
          totalLabel="Employer contributions"
          total={payslip.employer}
        />
        <dl className="flex flex-col justify-center gap-1 rounded-tile border border-grout-strong bg-surface-2 px-4 py-3 break-inside-avoid">
          <div className="flex justify-between gap-3 text-md">
            <dt className="text-fg-muted">Paid days</dt>
            <dd className="text-fg tabular-nums">
              {formatDayCount(payslip.paidDays)} of {formatDayCount(payslip.workingDays)}
            </dd>
          </div>
          <div className="flex justify-between gap-3 text-md">
            <dt className="text-fg-muted">Loss of pay</dt>
            <dd className="text-fg tabular-nums">{formatDays(payslip.lopDays)}</dd>
          </div>
          <div className="mt-1 flex justify-between gap-3 border-t border-grout-strong pt-2 text-lg">
            <dt className="text-fg">Net pay</dt>
            <dd className="font-semibold text-fg tabular-nums">{formatRupees(payslip.net, { paise: true })}</dd>
          </div>
        </dl>
      </div>

      <TaxExplainer tax={payslip.tax} fy={financialYearOf(payslip.period)} />

      <footer className="flex flex-col gap-1 border-t border-grout pt-4 text-sm text-fg-muted" data-testid="payslip-footer">
        <p>
          Worked out under payroll rules <span className="font-mono text-fg">{payslip.rulesVersion}</span>.
        </p>
        <p className="text-fg">{PAYSLIP_FOOTER}</p>
      </footer>
    </article>
  );
}

const NOT_ON_RECORD = "Not on record";

/** The person as they were in the payslip's month. */
function PersonFacts({ person }: { person: PayslipPerson }) {
  const facts = [
    { label: "Title", value: person.title },
    { label: "Grade", value: person.grade },
    { label: "Department", value: person.department },
    { label: "Location", value: `${person.location} (${person.state})` },
    { label: "Salary structure", value: person.structure ?? NOT_ON_RECORD },
    { label: "PAN", value: person.panMasked ?? NOT_ON_RECORD, mono: true },
    { label: "Bank account", value: person.bankMasked ?? NOT_ON_RECORD, mono: true },
  ];
  return (
    <dl
      className="grid gap-x-6 gap-y-2 rounded-tile border border-grout bg-surface-1 px-4 py-3 break-inside-avoid sm:grid-cols-2 lg:grid-cols-4"
      data-testid="payslip-person"
    >
      {facts.map((fact) => (
        <div key={fact.label} className="flex min-w-0 flex-col">
          <dt className="text-xs text-fg-muted">{fact.label}</dt>
          <dd className={fact.mono && fact.value !== NOT_ON_RECORD ? "font-mono text-md text-fg" : "text-md text-fg"}>{fact.value}</dd>
        </div>
      ))}
    </dl>
  );
}

interface LineTableProps {
  title: string;
  note?: string;
  lines: readonly PayslipLineView[];
  totalLabel: string;
  /** The payslip's own total for the side, as the server worked it out. */
  total: string;
}

/** One side of the payslip: each line with its amount to the paisa, and the side's total. */
function LineTable({ title, note, lines, totalLabel, total }: LineTableProps) {
  return (
    <div className="flex flex-col gap-2 rounded-tile border border-grout bg-surface-1 px-4 py-3 break-inside-avoid">
      <table className="w-full text-md">
        <caption className="pb-1 text-left text-base font-medium text-fg">{title}</caption>
        <thead className="sr-only">
          <tr>
            <th scope="col">Line</th>
            <th scope="col">Amount</th>
          </tr>
        </thead>
        <tbody>
          {lines.length === 0 ? (
            <tr>
              <td colSpan={2} className="py-1 text-fg-muted">
                None this month.
              </td>
            </tr>
          ) : (
            lines.map((line) => (
              <tr key={line.code} data-line={line.code}>
                <th scope="row" className="py-1 pr-3 text-left font-normal text-fg-muted">
                  {line.label}
                </th>
                <td className="py-1 text-right text-fg tabular-nums">{formatRupees(line.amount, { paise: true })}</td>
              </tr>
            ))
          )}
        </tbody>
        <tfoot>
          <tr className="border-t border-grout-strong">
            <th scope="row" className="pt-1.5 pr-3 text-left font-medium text-fg">
              {totalLabel}
            </th>
            <td className="pt-1.5 text-right font-semibold text-fg tabular-nums">{formatRupees(total, { paise: true })}</td>
          </tr>
        </tfoot>
      </table>
      {note && <p className="text-sm text-fg-muted">{note}</p>}
    </div>
  );
}
