"use client";

import { useState } from "react";
import { TaskDetailModal } from "@/components/tasks/TaskDetailModal";
import { TaskTable } from "@/components/tasks/TaskTable";
import { Avatar, Badge, Card, CardHeader, PageHeader, StatCard, StatusBadge, photoUrl } from "@/components/ui/Display";
import { TextField } from "@/components/ui/Field";
import { Modal, Tabs } from "@/components/ui/Overlay";
import { Alert, EmptyState, ErrorState, Loading } from "@/components/ui/States";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { fmtDate, fmtDateTime, fmtMinutes, fmtPeriod, fmtTime, fmtWeekday, humanize } from "@/lib/format";
import { useResource } from "@/lib/hooks";
import { count, duration, type DayDetail, type Sheet, type SheetDay, type SheetTask } from "@/lib/performance";
import { EvidenceList, ReportView } from "./ReportView";
import { ExportLinks, MonthPicker, RulesNotice, thisMonth, type Period } from "./shared";
import { AttendanceCalendar, StreakNumbers } from "./StreakCard";

type Tab = "attendance" | "tasks" | "overtime" | "badges" | "report";
const CHECKOUT_NOTE: Record<string, string> = {
  GEO_FENCE_EXIT: "Checked out automatically after leaving the workplace",
  INACTIVITY_TIMEOUT: "Checked out automatically (no activity)",
  ADMIN: "Check-out recorded by HR",
};
const EVENT = { BREAK: "Break", MEETING: "Meeting", NON_WORKING: "Not working", OVERTIME: "Overtime", TASK: "Task" };
const LEAVE = { FULL: "Full day", FIRST: "First half", SECOND: "Second half" };

function checkOut(d: SheetDay) {
  if (d.check_out) return fmtTime(d.check_out);
  return d.missing_check_out ? "Missing" : d.check_in ? "Still checked in" : "—";
}

function notes(d: SheetDay) {
  return [
    d.late && "Late",
    d.early_minutes ? `Left ${fmtMinutes(d.early_minutes)} early` : "",
    d.leave && `Leave: ${LEAVE[d.leave].toLowerCase()}`,
    d.holiday,
    d.mode && d.mode !== "OFFICE" ? humanize(d.mode) : "",
    d.check_out ? CHECKOUT_NOTE[d.checkout_reason] : "",
  ].filter(Boolean).join(" · ") || "—";
}

function DayModal({ base, date, onClose }: { base: string; date: string | null; onClose: () => void }) {
  const { data, error, loading, reload } = useResource<DayDetail>(date ? `${base}day/` : null, { date });
  const d = data?.day;
  return (
    <Modal open={date !== null} size="lg" title={date ? `${fmtWeekday(date)}, ${fmtDate(date)}` : "Day"} onClose={onClose}>
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading || !data ? (
        <Loading />
      ) : !d ? (
        <EmptyState title="Not employed on this day" />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={d.status === "PENDING" ? "NOT_MARKED" : d.status} />
            <span className="text-body-md text-on-surface-variant">{notes(d)}</span>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatCard label="Check-in" value={fmtTime(d.check_in)} />
            <StatCard label="Check-out" value={checkOut(d)} />
            <StatCard label="Worked" value={fmtMinutes(d.worked_minutes)} />
            <StatCard label="Overtime" value={duration(d.overtime_seconds)} />
          </div>
          {data.events.length ? (
            <Table>
              <THead><Th>From</Th><Th>To</Th><Th>What</Th></THead>
              <TBody>
                {data.events.map((e, i) => (
                  <tr key={i}>
                    <Td>{fmtTime(e.started_at)}</Td>
                    <Td>{e.ended_at ? fmtTime(e.ended_at) : "Still running"}</Td>
                    <Td className="!whitespace-normal">{EVENT[e.kind]}{e.label && `: ${e.label}`}</Td>
                  </tr>
                ))}
              </TBody>
            </Table>
          ) : (
            <p className="text-body-md text-on-surface-variant">No breaks, meetings, overtime or timed tasks were recorded.</p>
          )}
        </div>
      )}
    </Modal>
  );
}

function recorded(t: SheetTask) {
  if (t.time_status === "UNAVAILABLE") return t.status === "PENDING" ? "Not started" : "Unavailable";
  return `${duration(t.recorded_seconds)}${t.time_status === "PARTIAL" ? " (incomplete)" : ""}`;
}

/** Everything recorded about one person, month by month and day by day. */
export function EmployeeSheet({ employeeId, initial }: { employeeId: number; initial?: Period }) {
  const [period, setPeriod] = useState<Period>(initial ?? thisMonth);
  const [tab, setTab] = useState<Tab>("attendance");
  const [day, setDay] = useState<string | null>(null);
  const [task, setTask] = useState<number | null>(null);
  const [version, setVersion] = useState(0);
  const base = `/api/performance/employees/${employeeId}/`;
  const { data, error, loading, reload } = useResource<Sheet>(base, { ...period });

  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return <Loading />;
  const { employee: e, figures: f } = data;
  const title = fmtPeriod(data.year, data.month);
  const rules = data.report?.rules;

  return (
    <>
      <PageHeader
        title={e.full_name}
        description={`${e.employee_code} · ${e.department?.name ?? "No department"} · ${e.designation?.name ?? "No designation"} · joined ${fmtDate(e.joining_date)}`}
        actions={<Avatar name={e.full_name} src={photoUrl(e.id, `${e.photo_version ?? ""}`, e.has_photo)} size={56} />}
      />
      <div className={`space-y-6 transition-opacity ${loading ? "opacity-50" : ""}`} aria-busy={loading}>
        <Card className="flex flex-wrap items-end gap-3 p-4">
          <MonthPicker value={period} onChange={setPeriod} />
          <TextField label="Open a date" type="date" max={data.today} value={day ?? ""} onChange={(ev) => setDay(ev.target.value || null)} />
          <div className="flex flex-wrap gap-2 sm:ml-auto">
            <ExportLinks path={`${base}report/`} params={{ ...period }} disabled={!data.report} />
          </div>
        </Card>
        {rules && <RulesNotice rules={rules} />}
        {data.tracking_since && data.days.length > 0 && data.days[0].date < data.tracking_since && (
          <Alert tone="info">Attendance records start on {fmtDate(data.tracking_since)}. Earlier days are shown as not recorded, not as absences.</Alert>
        )}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard label="Working hours" value={fmtMinutes(f.worked_minutes)} hint={f.missing_check_outs ? `${f.missing_check_outs} day(s) without a check-out are not counted` : title} />
          <StatCard label="Present days" value={f.present_days} hint={`Scheduled ${count(f.scheduled_days)} · absent ${count(f.absent_days)} · approved leave ${f.leave_days}`} />
          <StatCard label="Late arrivals" value={count(f.late_arrivals)} hint={`Early departures: ${count(f.early_departures)}`} />
          <StatCard label="Overtime" value={fmtMinutes(f.overtime_minutes)} hint={`${f.overtime_sessions} session(s)`} />
          <StatCard label="Tasks completed" value={f.tasks_completed} hint={`${f.tasks_assigned} assigned · ${f.tasks_pending} pending · ${f.tasks_overdue} overdue${f.tasks_awaiting_validation ? ` · ${f.tasks_awaiting_validation} waiting for review, not counted yet` : ""}`} />
          <StatCard label="Recorded task time" value={f.tasks_timed || f.task_minutes ? fmtMinutes(f.task_minutes) : "n/a"} hint={`Average per completed task: ${duration(f.avg_task_seconds)}`} />
          <StatCard label="Current streak" value={rules && !rules.working_days ? "n/a" : `${data.streak.current} days`} hint={`Longest: ${rules && !rules.working_days ? "n/a" : `${data.streak.longest} days`}`} />
          <StatCard label="Score" value={count(f.score)} hint="Work, deadlines, quality, attendance. Not hours." />
        </div>

        <Tabs
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "attendance", label: "Attendance" },
            { value: "tasks", label: "Tasks" },
            { value: "overtime", label: "Overtime" },
            { value: "badges", label: "Streak and badges" },
            { value: "report", label: "Monthly report" },
          ]}
        />

        {tab === "attendance" && (
          <Card>
            <CardHeader title={`Attendance, ${title}`} description="Check-out is the attendance check-out. Signing out of the app is never counted as leaving the office." />
            {data.days.length ? (
              <Table>
                <THead>
                  <Th>Date</Th><Th>Status</Th><Th>First check-in</Th><Th>Final check-out</Th>
                  <Th className="text-right">Worked</Th><Th className="text-right">Overtime</Th><Th>Notes</Th>
                </THead>
                <TBody>
                  {data.days.filter((d) => d.date <= data.today).map((d) => (
                    <tr key={d.date}>
                      <Td>
                        <button className="font-medium text-primary hover:underline" onClick={() => setDay(d.date)}>{fmtDate(d.date)}</button>
                        <span className="ml-2 text-on-surface-variant">{fmtWeekday(d.date).slice(0, 3)}</span>
                      </Td>
                      <Td><StatusBadge status={d.status === "PENDING" ? "NOT_MARKED" : d.status} /></Td>
                      <Td>{fmtTime(d.check_in)}</Td>
                      <Td>{checkOut(d)}</Td>
                      <Td className="text-right">{fmtMinutes(d.worked_minutes)}</Td>
                      <Td className="text-right">{d.overtime_sessions ? duration(d.overtime_seconds) : "—"}</Td>
                      <Td>{notes(d)}</Td>
                    </tr>
                  ))}
                </TBody>
              </Table>
            ) : (
              <EmptyState title={`Not employed in ${title}`} />
            )}
          </Card>
        )}

        {tab === "tasks" && (
          <>
          <Card>
            <CardHeader title={`Tasks, ${title}`} description="Recorded time comes only from start, pause, resume and completion events during working time." />
            {data.tasks.length ? (
              <Table>
                <THead>
                  <Th>Task</Th><Th>Category</Th><Th>Status</Th><Th>Assigned</Th><Th>Assigned by</Th><Th>Due</Th><Th>Started</Th><Th>Completed</Th>
                  <Th className="text-right">Recorded time</Th><Th>Quality</Th>
                </THead>
                <TBody>
                  {data.tasks.map((t) => (
                    <tr key={t.id}>
                      <Td className="max-w-xs !whitespace-normal font-medium text-primary"><button className="text-left hover:underline" onClick={() => setTask(t.id)}>{t.title}</button>{t.complexity && <span className="block text-body-sm font-normal text-on-surface-variant">{humanize(t.complexity)} complexity</span>}</Td>
                      <Td>{t.category ?? "—"}</Td>
                      <Td><StatusBadge status={t.status} />{t.completed_late && <span className="ml-1"><Badge tone="amber">After deadline</Badge></span>}</Td>
                      <Td>{fmtDateTime(t.assigned_at)}</Td>
                      <Td>{t.assigned_by ?? "—"}</Td>
                      <Td>{fmtDateTime(t.due_date)}</Td>
                      <Td>{t.started_at ? fmtDateTime(t.started_at) : t.status === "PENDING" ? "—" : "Unavailable"}</Td>
                      <Td>{fmtDateTime(t.completed_at)}</Td>
                      <Td className="text-right">{recorded(t)}</Td>
                      <Td>{t.review_status ? <StatusBadge status={t.review_status} /> : t.awaits_validation ? "Waiting for review (not counted yet)" : "Not reviewed"}</Td>
                    </tr>
                  ))}
                </TBody>
              </Table>
            ) : (
              <EmptyState title={`No tasks in ${title}`} />
            )}
          </Card>
          <TaskTable title="Full task history" description="Every task this person has or had, also before a reassignment. Choose any dates. Only tasks you have access to are listed." scope={{ employee: employeeId }} onOpen={setTask} version={version} />
          </>
        )}

        {tab === "overtime" && (
          <Card>
            <CardHeader title={`Overtime, ${title}`} description="Time already counted as normal attendance is not counted again." />
            {data.overtime.length ? (
              <Table>
                <THead><Th>Date</Th><Th>Started</Th><Th>Ended</Th><Th className="text-right">Duration</Th><Th>Status</Th></THead>
                <TBody>
                  {data.overtime.map((s) => (
                    <tr key={s.id}>
                      <Td>{fmtDate(s.date)}</Td>
                      <Td>{fmtTime(s.started_at)}</Td>
                      <Td>{s.ended_at ? fmtTime(s.ended_at) : "Still running"}</Td>
                      <Td className="text-right">{duration(s.duration_seconds)}</Td>
                      <Td><StatusBadge status={s.status} /></Td>
                    </tr>
                  ))}
                </TBody>
              </Table>
            ) : (
              <EmptyState title={`No overtime in ${title}`} />
            )}
          </Card>
        )}

        {tab === "badges" && (
          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader title="Attendance streak" />
              <div className="space-y-5 p-5">
                {rules && !rules.working_days ? <p className="text-body-md text-on-surface-variant">Not available until the company&apos;s working days are set.</p> : <StreakNumbers streak={data.streak} />}
                <AttendanceCalendar year={data.year} month={data.month} days={data.days} today={data.today} />
              </div>
            </Card>
            <Card>
              <CardHeader title="Badge history" />
              {data.badges.length ? (
                <ul className="divide-y divide-surface-container-high/40 px-5">
                  {data.badges.map((b) => (
                    <li key={b.id} className="py-3">
                      <span className="flex flex-wrap items-center gap-2">
                        <Badge tone={b.revoked_at ? "neutral" : "lime"}>{b.category}</Badge>
                        <span className="text-body-md text-on-surface">{fmtPeriod(b.year, b.month)}</span>
                        {b.revoked_at && <Badge tone="amber">Withdrawn {fmtDate(b.revoked_at)} after a correction</Badge>}
                      </span>
                      <EvidenceList evidence={b.evidence} />
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState title="No badges yet" description="Badges are awarded after each finished month." />
              )}
            </Card>
          </div>
        )}

        {tab === "report" && (
          <Card>
            <CardHeader title={`Monthly report, ${title}`} />
            {data.report ? <div className="p-5"><ReportView report={data.report} /></div> : <EmptyState title={`No report for ${title}`} />}
          </Card>
        )}
      </div>
      <TaskDetailModal taskId={task} onClose={() => setTask(null)} onChanged={() => { setVersion((v) => v + 1); reload(); }} />
      <DayModal base={base} date={day} onClose={() => setDay(null)} />
    </>
  );
}
