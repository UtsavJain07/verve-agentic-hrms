"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import type { AttendanceDay } from "@/lib/api/types";
import { addMonths, monthEnd, monthStart } from "@/lib/time/calendar";
import { attendanceOptions, regularisationsOptions, useApiClock, type ApiClock } from "@/lib/time/queries";

import { AttendanceSkeleton } from "./attendance-skeleton";
import { ClockCard } from "./clock-card";
import { DayDetail } from "./day-detail";
import { MonthHeatmap } from "./month-heatmap";
import { RecordsList } from "./records-list";

/* The correction form loads when someone first asks for one. */
const RegularisationDrawer = dynamic(() => import("./regularisation-drawer"), { ssr: false });

/** How far back the month view goes. */
const MONTHS_BACK = 12;

export function Attendance() {
  const clock = useApiClock();
  if (clock.isPending) {
    return <AttendanceSkeleton />;
  }
  if (clock.isError) {
    return <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />;
  }
  return <AttendanceFor clock={clock.data} />;
}

function AttendanceFor({ clock }: { clock: ApiClock }) {
  const { today } = clock;
  const thisMonth = monthStart(today);
  const [month, setMonth] = useState(thisMonth);
  const [selected, setSelected] = useState<string | null>(today);
  const [correcting, setCorrecting] = useState<AttendanceDay | null>(null);

  // This month always loads, for the clock card; the month on show may be another.
  const current = useQuery(attendanceOptions(thisMonth, monthEnd(thisMonth)));
  const shown = useQuery(attendanceOptions(month, monthEnd(month)));
  const corrections = useQuery(regularisationsOptions());

  const todayRecord = current.data?.days.find((day) => day.date === today) ?? null;
  const selectedDay = shown.data?.days.find((day) => day.date === selected) ?? null;
  const pending = (corrections.data ?? []).filter((item) => item.status === "pending");

  function showMonth(next: string) {
    setMonth(next);
    setSelected(next === thisMonth ? today : null);
  }

  return (
    <div className="flex flex-col gap-grout">
      <div className="grid gap-grout lg:grid-cols-5">
        <div className="enter-tile lg:col-span-2" style={{ "--stagger": 1 }}>
          <ClockCard day={todayRecord} loading={current.isPending} error={current.error} clock={clock} />
        </div>
        <div className="enter-tile lg:col-span-3" style={{ "--stagger": 2 }}>
          <MonthHeatmap
            month={month}
            data={shown.data ?? null}
            error={shown.error}
            onRetry={() => void shown.refetch()}
            today={today}
            selected={selected}
            onSelect={setSelected}
            canGoBack={month > addMonths(thisMonth, -MONTHS_BACK)}
            canGoForward={month < thisMonth}
            onMonthChange={(step) => showMonth(addMonths(month, step))}
          >
            <DayDetail
              day={selectedDay}
              today={today}
              timeZone={clock.timeZone}
              pending={pending.find((item) => item.work_date === selected) ?? null}
              onCorrect={setCorrecting}
            />
          </MonthHeatmap>
        </div>
      </div>
      <div className="enter-tile" style={{ "--stagger": 3 }}>
        <RecordsList
          month={month}
          days={shown.data?.days ?? null}
          today={today}
          timeZone={clock.timeZone}
          pending={pending}
          onCorrect={setCorrecting}
        />
      </div>
      {correcting && (
        <RegularisationDrawer day={correcting} timeZone={clock.timeZone} onClose={() => setCorrecting(null)} />
      )}
    </div>
  );
}
