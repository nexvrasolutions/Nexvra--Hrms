"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge, Card, CardHeader, StatCard } from "@/components/ui/Display";
import { FilterSelect, TextField } from "@/components/ui/Field";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui/States";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { useAuth } from "@/lib/auth";
import { MONTHS, fmtDate, fmtMinutes, fmtPeriod } from "@/lib/format";
import { useResource } from "@/lib/hooks";
import {
  MEASURES, count, duration, measure, rate, show,
  type Figures, type Granularity, type Overview, type PersonRef, type TrendPoint,
} from "@/lib/performance";
import type { Department, Paginated, TaskCategory } from "@/lib/types";
import { BarList, ColumnChart } from "./Charts";
import { MonthPicker, PersonLink, RulesNotice, thisMonth, type Period } from "./shared";

const ATTENDANCE = [
  { label: "Present", color: "var(--viz-1)" },
  { label: "On approved leave", color: "var(--viz-3)" },
  { label: "Absent", color: "var(--viz-2)" },
];

function unitOf(key: keyof Figures) {
  const kind = measure(key).kind;
  return kind === "minutes" ? 60 : kind === "seconds" ? 3600 : 1;
}
const topOf = (key: keyof Figures) => (["rate", "points"].includes(measure(key).kind) ? 100 : undefined);

function MeasureSelect({ label, value, onChange }: { label: string; value: keyof Figures; onChange: (k: keyof Figures) => void }) {
  return (
    <FilterSelect label={label} value={value} onChange={(e) => onChange(e.target.value as keyof Figures)}>
      {MEASURES.map((m) => (
        <option key={m.key} value={m.key}>{m.label}</option>
      ))}
    </FilterSelect>
  );
}

export function OverviewPanel() {
  const [mode, setMode] = useState<"month" | "range">("month");
  const [period, setPeriod] = useState<Period>(thisMonth);
  const [range, setRange] = useState({ from: "", to: "" });
  const [filters, setFilters] = useState({ department: "", designation: "", employee: "", category: "" });
  const [granularity, setGranularity] = useState<Granularity>("day");
  const [compared, setCompared] = useState<keyof Figures>("score");
  const [trend, setTrend] = useState<keyof Figures>("score");
  const [people, setPeople] = useState<PersonRef[]>([]);

  const departments = useResource<Paginated<Department>>("/api/departments/", { page_size: 100 });
  const designations = useResource<Paginated<{ id: number; name: string }>>("/api/designations/", { page_size: 100 });
  const categories = useResource<Paginated<TaskCategory>>("/api/tasks/categories/", { page_size: 100 });

  const ready = mode === "month" || (range.from !== "" && range.to !== "");
  const when = mode === "month" ? { ...period } : { date_from: range.from, date_to: range.to };
  const { data, error, loading, reload } = useResource<Overview>(ready ? "/api/performance/overview/" : null, { ...when, ...filters, granularity });
  const end = mode === "month" || !range.to ? period : { year: Number(range.to.slice(0, 4)), month: Number(range.to.slice(5, 7)) };
  const { category: _category, ...peopleFilters } = filters;
  const trends = useResource<{ results: TrendPoint[] }>("/api/performance/trends/", { ...end, ...peopleFilters, months: 6 });

  // The employee list for the filter: everyone found while no single employee is chosen.
  useEffect(() => {
    if (data && !filters.employee) setPeople(data.results.map((r) => r.employee));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const set = (key: keyof typeof filters) => (e: { target: { value: string } }) => setFilters((f) => ({ ...f, [key]: e.target.value }));
  const t = data?.totals;

  return (
    <div className="space-y-6">
      <Card className="flex flex-wrap items-end gap-3 p-4">
        <FilterSelect label="Period" value={mode} onChange={(e) => setMode(e.target.value as "month" | "range")}>
          <option value="month">Month and year</option>
          <option value="range">Date range</option>
        </FilterSelect>
        {mode === "month" ? (
          <MonthPicker value={period} onChange={setPeriod} />
        ) : (
          <>
            <TextField label="From" type="date" value={range.from} max={range.to || undefined} onChange={(e) => setRange({ ...range, from: e.target.value })} />
            <TextField label="To" type="date" value={range.to} min={range.from || undefined} onChange={(e) => setRange({ ...range, to: e.target.value })} />
          </>
        )}
        <FilterSelect label="Department" value={filters.department} onChange={(e) => setFilters((f) => ({ ...f, department: e.target.value, employee: "" }))}>
          <option value="">All departments</option>
          {departments.data?.results.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </FilterSelect>
        <FilterSelect label="Designation" value={filters.designation} onChange={(e) => setFilters((f) => ({ ...f, designation: e.target.value, employee: "" }))}>
          <option value="">All designations</option>
          {designations.data?.results.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </FilterSelect>
        <FilterSelect label="Employee" value={filters.employee} onChange={set("employee")}>
          <option value="">All employees</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.full_name} ({p.employee_code})</option>)}
        </FilterSelect>
        <FilterSelect label="Task category" value={filters.category} onChange={set("category")}>
          <option value="">All task categories</option>
          {categories.data?.results.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </FilterSelect>
      </Card>

      {!ready ? (
        <Card><EmptyState title="Choose both dates" description="Select the first and the last day of the range (at most one year)." /></Card>
      ) : error ? (
        <Card><ErrorState error={error} onRetry={reload} /></Card>
      ) : !data || !t ? (
        <Card><SkeletonRows /></Card>
      ) : data.employees === 0 ? (
        <Card><EmptyState title="No employees match these filters" /></Card>
      ) : (
        <div className={`space-y-6 transition-opacity ${loading ? "opacity-50" : ""}`} aria-busy={loading}>
          <RulesNotice rules={data.rules} />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Employees" value={data.employees} hint={`${fmtDate(data.date_from)} to ${fmtDate(data.date_to)}`} />
            <StatCard label="Total working hours" value={fmtMinutes(t.worked_minutes)} hint={t.missing_check_outs ? `${t.missing_check_outs} day(s) without a check-out are not counted` : "From attendance records"} />
            <StatCard label="Total overtime" value={fmtMinutes(t.overtime_minutes)} hint={`${t.overtime_sessions} session(s)`} />
            <StatCard label="Average score" value={count(t.score)} hint="Work, deadlines, quality, attendance. Not hours." />
            <StatCard label="Tasks completed" value={t.tasks_completed} hint={`${t.tasks_assigned} newly assigned`} />
            <StatCard label="Tasks pending" value={t.tasks_pending} hint={`${t.tasks_overdue} overdue`} />
            <StatCard label="Average work time per task" value={duration(t.avg_task_seconds)} hint={`${t.tasks_timed} of ${t.tasks_completed} completed task(s) have recorded time. Assignment to completion: ${duration(t.avg_turnaround_seconds)}`} />
            <StatCard label="Late arrivals" value={count(t.late_arrivals)} hint={`Early departures: ${count(t.early_departures)}`} />
          </div>

          <Card>
            <CardHeader
              title="Attendance"
              description="People per day; week and month columns add up the days."
              actions={
                <FilterSelect label="Attendance by" value={granularity} onChange={(e) => setGranularity(e.target.value as Granularity)}>
                  <option value="day">Daily</option>
                  <option value="week">Weekly</option>
                  <option value="month">Monthly</option>
                </FilterSelect>
              }
            />
            {data.attendance.length ? (
              <ColumnChart
                title="Attendance"
                series={ATTENDANCE}
                points={data.attendance.map((a) => ({
                  label: granularity === "month" ? MONTHS[Number(a.start.slice(5, 7)) - 1].slice(0, 3) : fmtDate(a.start).slice(0, 6),
                  name: granularity === "month" ? fmtPeriod(Number(a.start.slice(0, 4)), Number(a.start.slice(5, 7))) : `${granularity === "week" ? "Week of " : ""}${fmtDate(a.start)}`,
                  values: [a.present, a.on_leave, a.absent],
                  extra: `· ${a.late} late · ${a.early} left early · ${fmtMinutes(a.worked_minutes)} worked · ${fmtMinutes(a.overtime_minutes)} overtime`,
                }))}
              />
            ) : (
              <EmptyState title="No attendance in this period yet" />
            )}
          </Card>

          <div className="grid gap-6 xl:grid-cols-2">
            <Card>
              <CardHeader title="Department comparison" actions={<MeasureSelect label="Compare departments by" value={compared} onChange={setCompared} />} />
              <BarList
                rows={data.departments.map((d) => ({ name: `${d.department?.name ?? "No department"} (${d.employees})`, value: d[compared] }))}
                format={(v) => show(compared, v)}
                max={topOf(compared)}
              />
            </Card>
            <Card>
              <CardHeader title="Six-month trend" description="All task categories." actions={<MeasureSelect label="Trend of" value={trend} onChange={setTrend} />} />
              {trends.error ? (
                <ErrorState error={trends.error} onRetry={trends.reload} />
              ) : !trends.data ? (
                <SkeletonRows />
              ) : !trends.data.results.length ? (
                <EmptyState title="No earlier months" description="The trend starts with the first attendance record." />
              ) : (
                <ColumnChart
                  title={`Trend: ${measure(trend).label}`}
                  series={[{ label: measure(trend).label, color: "var(--viz-1)" }]}
                  unit={unitOf(trend)}
                  max={topOf(trend)}
                  format={(v) => show(trend, v)}
                  points={trends.data.results.map((p) => ({ label: MONTHS[p.month - 1].slice(0, 3), name: fmtPeriod(p.year, p.month), values: [p[trend]] }))}
                />
              )}
            </Card>
          </div>

          <Card>
            <CardHeader title="Departments" />
            <DepartmentTable rows={data.departments} />
          </Card>

          <Card>
            <CardHeader title="Task categories" description="Work time counts only recorded start, pause, resume and completion events." />
            {data.categories.length ? (
              <Table>
                <THead>
                  <Th>Category</Th>
                  {["Assigned", "Completed", "Pending", "Overdue", "Completion", "Deadlines met", "Approved", "Average work time"].map((h) => <Th key={h} className="text-right">{h}</Th>)}
                </THead>
                <TBody>
                  {data.categories.map((c) => (
                    <tr key={c.category?.id ?? 0}>
                      <Td className="font-medium text-primary">{c.category?.name ?? "No category"}</Td>
                      {[c.tasks_assigned, c.tasks_completed, c.tasks_pending, c.tasks_overdue, rate(c.completion_rate), rate(c.on_time_rate), rate(c.quality_rate), duration(c.avg_task_seconds)].map((v, i) => <Td key={i} className="text-right">{v}</Td>)}
                    </tr>
                  ))}
                </TBody>
              </Table>
            ) : (
              <EmptyState title="No tasks in this period" />
            )}
          </Card>

          <Card>
            <CardHeader title="Employees" description="Select a name to open the complete monitoring sheet." />
            <Table>
              <THead>
                <Th>Employee</Th>
                <Th>Department</Th>
                {["Score", "Present", "Absent", "Leave", "Late", "Early", "Hours", "Overtime", "Done", "Pending", "Overdue"].map((h) => <Th key={h} className="text-right">{h}</Th>)}
                <Th>Badges</Th>
              </THead>
              <TBody>
                {data.results.map(({ employee, figures: f, badges }) => (
                  <tr key={employee.id}>
                    <Td><PersonLink person={employee} /></Td>
                    <Td>{employee.department?.name ?? "—"}</Td>
                    {[count(f.score), f.present_days, count(f.absent_days), f.leave_days, count(f.late_arrivals), count(f.early_departures), fmtMinutes(f.worked_minutes), fmtMinutes(f.overtime_minutes), f.tasks_completed, f.tasks_pending, f.tasks_overdue].map((v, i) => <Td key={i} className="text-right">{v}</Td>)}
                    <Td><span className="flex gap-1">{badges.length ? badges.map((b) => <Badge key={b} tone="green">{b}</Badge>) : "—"}</span></Td>
                  </tr>
                ))}
              </TBody>
            </Table>
          </Card>
        </div>
      )}
    </div>
  );
}

export function DepartmentTable({ rows }: { rows: Overview["departments"] }) {
  const { can } = useAuth();
  return (
    <Table>
      <THead>
        <Th>Department</Th>
        {["People", "Score", "Present", "Absent", "Leave", "Late", "Early", "Hours", "Overtime", "Assigned", "Done", "Pending", "Overdue"].map((h) => <Th key={h} className="text-right">{h}</Th>)}
      </THead>
      <TBody>
        {rows.map((d) => (
          <tr key={d.department?.id ?? 0}>
            <Td>
              <Link href={`/tasks?tab=${can("tasks.view_all") ? "all" : "team"}&department=${d.department?.id ?? "none"}`} title="Open the department's tasks" className="font-medium text-primary hover:underline">{d.department?.name ?? "No department"}</Link>
            </Td>
            {[d.employees, count(d.score), d.present_days, count(d.absent_days), d.leave_days, count(d.late_arrivals), count(d.early_departures), fmtMinutes(d.worked_minutes), fmtMinutes(d.overtime_minutes), d.tasks_assigned, d.tasks_completed, d.tasks_pending, d.tasks_overdue].map((v, i) => <Td key={i} className="text-right">{v}</Td>)}
          </tr>
        ))}
      </TBody>
    </Table>
  );
}
