"use client";

import { useState } from "react";
import { EmptyState } from "@/components/ui/States";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";

export interface Series {
  label: string;
  /** CSS colour, e.g. "var(--viz-1)". */
  color: string;
}

export interface Point {
  /** Short axis label and full name for the tooltip and the table. */
  label: string;
  name: string;
  /** One value per series; null = not known (no column is drawn). */
  values: (number | null)[];
  extra?: string;
}

/** The next "round" number at or above the value: 1, 2, 5, 10, 20, 50… */
export function niceMax(value: number) {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((n) => n * power).find((n) => n >= value - 1e-9)!;
}

const HEIGHT = 176;

/** Stacked columns with a tooltip on hover/focus and the same numbers as a table. */
export function ColumnChart({
  title,
  series,
  points,
  format = String,
  unit = 1,
  max,
}: {
  title: string;
  series: Series[];
  points: Point[];
  format?: (value: number) => string;
  /** Axis steps are round multiples of this (60 for minutes shown as hours). */
  unit?: number;
  max?: number;
}) {
  const [active, setActive] = useState<number | null>(null);
  const total = (p: Point) => p.values.reduce<number>((sum, v) => sum + (v ?? 0), 0);
  const top = max ?? niceMax(Math.max(0, ...points.map(total)) / unit) * unit;
  const ticks = [top, ...(Number.isInteger(top / unit / 2) || max ? [top / 2] : []), 0];
  const every = Math.ceil(points.length / 12);
  const shown = active === null ? null : points[active];
  const unknown = points.every((p) => p.values.every((v) => v === null));
  const text = (v: number | null) => (v === null ? "n/a" : format(v));

  if (unknown) return <EmptyState title="Not available" description="There is not enough recorded data for this figure." />;
  return (
    <figure className="p-5">
      <figcaption className="sr-only">{title}</figcaption>
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-1">
        {series.length > 1 ? (
          <ul className="flex flex-wrap gap-4 text-body-sm text-on-surface-variant">
            {series.map((s) => (
              <li key={s.label} className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} aria-hidden="true" />
                {s.label}
              </li>
            ))}
          </ul>
        ) : (
          <span />
        )}
        <p className="text-body-sm text-on-surface-variant" data-testid="chart-readout">
          {shown ? (
            <>
              {shown.name}:{" "}
              {shown.values.map((v, i) => (
                <span key={series[i].label} className="ml-1">
                  <strong className="font-semibold text-primary">{text(v)}</strong> {series.length > 1 && series[i].label.toLowerCase()}
                </span>
              ))}
              {shown.extra && <span className="ml-1">{shown.extra}</span>}
            </>
          ) : (
            "Point at a column to see its numbers."
          )}
        </p>
      </div>
      <div className="mt-3 flex gap-2">
        <div className="relative w-12 shrink-0 text-right text-body-sm text-on-surface-variant" style={{ height: HEIGHT }} aria-hidden="true">
          {ticks.map((t) => (
            <span key={t} className="absolute right-0 translate-y-1/2 whitespace-nowrap" style={{ bottom: (t / top) * HEIGHT }}>
              {format(t)}
            </span>
          ))}
        </div>
        <div className="min-w-0 flex-1 overflow-x-auto px-3 pb-1 pt-2">
          <div className="relative" style={{ minWidth: points.length * 8 }}>
            {ticks.map((t) => (
              <span
                key={t}
                className={`absolute inset-x-0 h-px ${t === 0 ? "bg-outline" : "bg-surface-container-high"}`}
                style={{ top: HEIGHT - (t / top) * HEIGHT }}
                aria-hidden="true"
              />
            ))}
            <ul className="relative flex" onMouseLeave={() => setActive(null)}>
              {points.map((p, i) => (
                <li
                  key={p.name}
                  className={`flex min-w-0 flex-1 flex-col items-center rounded-sm px-px focus-visible:ring-1 ${active === i ? "bg-surface-container-high/60" : ""}`}
                  tabIndex={0}
                  onMouseEnter={() => setActive(i)}
                  onFocus={() => setActive(i)}
                  onBlur={() => setActive(null)}
                  aria-label={`${p.name}: ${p.values.map((v, n) => `${text(v)} ${series[n].label.toLowerCase()}`).join(", ")}`}
                >
                  <span className="flex w-full max-w-6 flex-col-reverse gap-0.5" style={{ height: HEIGHT }} aria-hidden="true">
                    {p.values.map((v, n) =>
                      v ? (
                        <span
                          key={series[n].label}
                          className={p.values.slice(n + 1).some(Boolean) ? "" : "rounded-t"}
                          style={{ height: `max(2px, calc(${(v / top) * 100}% - 2px))`, background: series[n].color }}
                        />
                      ) : null,
                    )}
                  </span>
                  <span className="mt-1.5 h-4 whitespace-nowrap text-[11px] leading-4 text-on-surface-variant" aria-hidden="true">
                    {i % every === 0 ? p.label : ""}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
      <details className="mt-3">
        <summary className="cursor-pointer text-body-sm text-on-surface-variant hover:text-on-surface">Show as a table</summary>
        <div className="mt-2 max-h-72 overflow-y-auto">
          <Table>
            <THead>
              <Th>Period</Th>
              {series.map((s) => (
                <Th key={s.label} className="text-right">{s.label}</Th>
              ))}
            </THead>
            <TBody>
              {points.map((p) => (
                <tr key={p.name}>
                  <Td>{p.name}</Td>
                  {p.values.map((v, n) => (
                    <Td key={series[n].label} className="text-right">{text(v)}</Td>
                  ))}
                </tr>
              ))}
            </TBody>
          </Table>
        </div>
      </details>
    </figure>
  );
}

/** One bar per row with its value at the end. Rows without data say "n/a". */
export function BarList({ rows, format, max }: { rows: { name: string; value: number | null }[]; format: (v: number | null) => string; max?: number }) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.value ?? 0));
  return (
    <ul className="space-y-3 p-5">
      {rows.map((r) => (
        <li key={r.name}>
          <div className="mb-1 flex justify-between gap-3 text-body-md">
            <span className="min-w-0 truncate text-on-surface">{r.name}</span>
            <span className="font-medium text-primary">{format(r.value)}</span>
          </div>
          <div className="h-2 rounded-full bg-surface-container-high">
            <div className="h-2 rounded-r" style={{ width: `${((r.value ?? 0) / top) * 100}%`, background: "var(--viz-1)" }} />
          </div>
        </li>
      ))}
    </ul>
  );
}
