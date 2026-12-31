"use client";

import Link from "next/link";
import { ChevronLeft, ChevronRight, Download } from "@/components/ui/icons";
import { buttonClass } from "@/components/ui/Button";
import { FilterSelect } from "@/components/ui/Field";
import { Alert } from "@/components/ui/States";
import { useAuth } from "@/lib/auth";
import { MONTHS, istParts } from "@/lib/format";
import type { PersonRef, Rules } from "@/lib/performance";

export interface Period {
  year: number;
  month: number;
}

export const thisMonth = (): Period => {
  const { year, month } = istParts();
  return { year, month };
};

export function shiftMonth({ year, month }: Period, by: number): Period {
  const n = year * 12 + (month - 1) + by;
  return { year: Math.floor(n / 12), month: (n % 12) + 1 };
}

export function MonthPicker({ value, onChange }: { value: Period; onChange: (p: Period) => void }) {
  const now = thisMonth();
  const years = Array.from({ length: 6 }, (_, i) => now.year - i);
  if (!years.includes(value.year)) years.push(value.year);
  const next = shiftMonth(value, 1);
  const future = next.year * 12 + next.month > now.year * 12 + now.month;
  const step = "inline-flex h-11 w-9 shrink-0 items-center justify-center rounded bg-surface-container-high text-on-surface hover:bg-surface-container-highest disabled:opacity-40 sm:h-9";
  return (
    <div className="flex w-full items-center gap-2 sm:w-auto">
      <button type="button" className={step} aria-label="Previous month" onClick={() => onChange(shiftMonth(value, -1))}>
        <ChevronLeft className="h-5 w-5" />
      </button>
      <FilterSelect label="Month" value={value.month} onChange={(e) => onChange({ ...value, month: Number(e.target.value) })}>
        {MONTHS.map((m, i) => (
          <option key={m} value={i + 1}>{m}</option>
        ))}
      </FilterSelect>
      <FilterSelect label="Year" value={value.year} onChange={(e) => onChange({ ...value, year: Number(e.target.value) })}>
        {years.map((y) => (
          <option key={y} value={y}>{y}</option>
        ))}
      </FilterSelect>
      <button type="button" className={step} aria-label="Next month" disabled={future} onClick={() => onChange(next)}>
        <ChevronRight className="h-5 w-5" />
      </button>
    </div>
  );
}

/** Says which figures cannot be calculated because the company rule is missing. */
export function RulesNotice({ rules }: { rules: Rules }) {
  const { can } = useAuth();
  const missing = [
    !rules.working_days && "working days (scheduled days, absences, streaks and the overall score)",
    !rules.late && "office start time and late limit (late arrivals)",
    !rules.early && "office end time (early departures)",
  ].filter(Boolean);
  if (!missing.length) return null;
  return (
    <Alert tone="warning">
      Some figures show &quot;n/a&quot; because the company settings are not complete: {missing.join("; ")}.{" "}
      {can("settings.manage") ? (
        <Link href="/settings" className="font-semibold underline underline-offset-2">Open settings</Link>
      ) : (
        "Ask HR to complete them."
      )}
    </Alert>
  );
}

export function ExportLinks({ path, params, disabled }: { path: string; params: Record<string, string | number>; disabled?: boolean }) {
  const href = (kind: string) => {
    const q = new URLSearchParams({ export: kind });
    for (const [k, v] of Object.entries(params)) if (v !== "") q.set(k, String(v));
    return `${path}?${q}`;
  };
  if (disabled) return null;
  return (
    <>
      <a href={href("pdf")} className={buttonClass("secondary", "sm")}>
        <Download className="h-4 w-4" /> Export PDF
      </a>
      <a href={href("xlsx")} className={buttonClass("secondary", "sm")}>
        <Download className="h-4 w-4" /> Export Excel
      </a>
    </>
  );
}

export function PersonLink({ person }: { person: PersonRef }) {
  return (
    <>
      <Link href={`/performance/employees/${person.id}`} className="font-medium text-primary hover:underline">
        {person.full_name}
      </Link>
      <span className="ml-2 font-code-mono text-code-mono text-outline">{person.employee_code}</span>
    </>
  );
}
