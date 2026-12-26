"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { Alert, ErrorState, SkeletonRows } from "@/components/ui/States";
import { WEEKDAYS, fmtDate, fmtPeriod } from "@/lib/format";
import { useResource } from "@/lib/hooks";
import type { CalendarDay, DayStatus, Streak, StreakResponse } from "@/lib/performance";
import { MonthPicker, thisMonth, type Period } from "./shared";

/** Letter + colour, so the meaning never depends on colour alone. */
const DAY: Record<DayStatus, { mark: string; label: string; style: string }> = {
  PRESENT: { mark: "P", label: "Present", style: "bg-primary-container text-on-primary-fixed" },
  HALF_DAY: { mark: "½", label: "Half day", style: "bg-primary-container/60 text-primary" },
  ABSENT: { mark: "A", label: "Absent", style: "bg-error-container text-on-error-container" },
  ON_LEAVE: { mark: "L", label: "Approved leave", style: "bg-surface-container-high text-info ring-1 ring-inset ring-info" },
  HOLIDAY: { mark: "H", label: "Holiday", style: "bg-warning-container text-warning ring-1 ring-inset ring-warning-outline" },
  WEEKLY_OFF: { mark: "–", label: "Weekly off", style: "bg-surface-container-high text-on-surface-variant" },
  NOT_MARKED: { mark: "", label: "Not recorded", style: "text-on-surface-variant ring-1 ring-inset ring-surface-container-high" },
  PENDING: { mark: "", label: "Open", style: "text-on-surface-variant ring-1 ring-inset ring-surface-container-high" },
};
const LEGEND: DayStatus[] = ["PRESENT", "HALF_DAY", "ON_LEAVE", "HOLIDAY", "WEEKLY_OFF", "ABSENT"];

export function AttendanceCalendar({ year, month, days, today }: { year: number; month: number; days: CalendarDay[]; today: string }) {
  const byDate = new Map(days.map((d) => [d.date, d]));
  const length = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const offset = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7; // Monday first
  return (
    <div>
      <div className="grid grid-cols-7 gap-1 text-center text-body-sm text-on-surface-variant" aria-hidden="true">
        {WEEKDAYS.map((d) => <span key={d}>{d}</span>)}
      </div>
      <ol className="mt-1 grid grid-cols-7 gap-1" aria-label={`Attendance in ${fmtPeriod(year, month)}`}>
        {Array.from({ length }, (_, i) => {
          const date = `${year}-${String(month).padStart(2, "0")}-${String(i + 1).padStart(2, "0")}`;
          const day = byDate.get(date);
          const look = DAY[day?.status ?? "NOT_MARKED"];
          const text = `${fmtDate(date)}: ${day ? look.label : "Not employed"}${day?.holiday ? ` (${day.holiday})` : ""}${day?.late ? ", late" : ""}`;
          return (
            <li
              key={date}
              style={i === 0 ? { gridColumnStart: offset + 1 } : undefined}
              title={text}
              className={`flex h-11 flex-col items-center justify-center rounded leading-tight ${look.style} ${date === today ? "outline outline-2 outline-offset-1 outline-on-surface" : ""}`}
            >
              <span className="sr-only">{text}</span>
              <span className="text-[11px]" aria-hidden="true">{i + 1}</span>
              <span className="text-[12px] font-bold" aria-hidden="true">{look.mark}{day?.late ? " late" : ""}</span>
            </li>
          );
        })}
      </ol>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-body-sm text-on-surface-variant" aria-label="Legend">
        {LEGEND.map((s) => (
          <li key={s} className="flex items-center gap-1.5">
            <span className={`inline-flex h-4 w-4 items-center justify-center rounded-sm text-[10px] font-bold ${DAY[s].style}`} aria-hidden="true">{DAY[s].mark}</span>
            {DAY[s].label}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function StreakNumbers({ streak }: { streak: Streak }) {
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-4">
        <div>
          <dt className="font-label-sm text-label-sm uppercase text-on-surface-variant">Current streak</dt>
          <dd className="font-data-metric text-data-metric text-primary" data-testid="current-streak">{streak.current} {streak.current === 1 ? "day" : "days"}</dd>
          {streak.current_since && <dd className="text-body-sm text-on-surface-variant">since {fmtDate(streak.current_since)}</dd>}
        </div>
        <div>
          <dt className="font-label-sm text-label-sm uppercase text-on-surface-variant">Longest streak</dt>
          <dd className="font-data-metric text-data-metric text-primary">{streak.longest} {streak.longest === 1 ? "day" : "days"}</dd>
        </div>
      </dl>
      <ul className="flex flex-wrap gap-2" aria-label="Milestones">
        {streak.milestones.map((m) => (
          <li key={m.days} title={m.achieved_on ? `Reached on ${fmtDate(m.achieved_on)}` : "Not reached yet"}>
            <Badge tone={m.achieved_on ? "lime" : "neutral"}>
              {m.days} days{m.achieved_on ? ` · ${fmtDate(m.achieved_on)}` : " · not yet"}
            </Badge>
          </li>
        ))}
      </ul>
      <p className="text-body-sm text-on-surface-variant">
        {streak.next_milestone ? `${streak.next_milestone - streak.current} more day(s) to the ${streak.next_milestone}-day milestone. ` : ""}
        Approved leave, holidays and weekly offs do not break the streak.
      </p>
    </div>
  );
}

/** Attendance streak, calendar, milestones and badges on a profile. Hidden when not permitted. */
export function StreakCard({ employeeId }: { employeeId: number }) {
  const [period, setPeriod] = useState<Period>(thisMonth);
  const { data, error, loading, reload } = useResource<StreakResponse>(`/api/performance/employees/${employeeId}/streak/`, { ...period });
  if (error?.status === 404 || error?.status === 403) return null;
  return (
    <Card>
      <CardHeader
        title="Attendance streak and badges"
        actions={<Link href={`/performance/employees/${employeeId}`} className="text-label-lg font-medium text-primary-fixed hover:underline">Open monitoring sheet</Link>}
      />
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : !data ? (
        <SkeletonRows />
      ) : (
        <div className={`grid gap-6 p-5 lg:grid-cols-2 ${loading ? "opacity-50" : ""}`} aria-busy={loading}>
          <div className="space-y-5">
            {data.streak.working_days_configured ? (
              <StreakNumbers streak={data.streak} />
            ) : (
              <Alert tone="warning">The streak is not available yet, because the company&apos;s working days are not set. HR can add them in Settings.</Alert>
            )}
            <section aria-label="Badges">
              <h3 className="mb-2 font-label-sm text-label-sm uppercase text-on-surface-variant">Performance badges</h3>
              {data.badges.length ? (
                <ul className="flex flex-wrap gap-2">
                  {data.badges.map((b) => (
                    <li key={b.id} title={b.description}><Badge tone="lime">{b.category} · {fmtPeriod(b.year, b.month)}</Badge></li>
                  ))}
                </ul>
              ) : (
                <p className="text-body-md text-on-surface-variant">No badges yet. They are awarded after each finished month.</p>
              )}
            </section>
          </div>
          <div className="space-y-3">
            <MonthPicker value={period} onChange={setPeriod} />
            <AttendanceCalendar year={data.streak.year} month={data.streak.month} days={data.streak.calendar} today={data.streak.today} />
          </div>
        </div>
      )}
    </Card>
  );
}
