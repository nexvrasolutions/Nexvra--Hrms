/** Shapes of /api/performance/ (backend/apps/performance) and their display helpers. */
import { fmtMinutes } from "./format";

export interface NamedRef {
  id: number;
  name: string;
}

export interface PersonRef {
  id: number;
  employee_code: string;
  full_name: string;
  department: NamedRef | null;
  designation: NamedRef | null;
}

/** null always means "not known" (no data or no company rule), never zero. */
export interface Figures {
  score: number | null;
  scheduled_days: number | null;
  present_days: number;
  half_days: number;
  absent_days: number | null;
  leave_days: number;
  late_arrivals: number | null;
  early_departures: number | null;
  missing_check_outs: number;
  worked_minutes: number;
  overtime_sessions: number;
  overtime_minutes: number;
  attendance_rate: number | null;
  punctuality_rate: number | null;
  tasks_assigned: number;
  tasks_completed: number;
  tasks_pending: number;
  tasks_overdue: number;
  tasks_completed_late: number;
  /** Finished tasks from colleagues without a quality review: not in any rate, score or badge. */
  tasks_awaiting_validation: number;
  tasks_reviewed: number;
  tasks_approved: number;
  tasks_needing_improvement: number;
  tasks_timed: number;
  task_minutes: number;
  avg_task_seconds: number | null;
  avg_turnaround_seconds: number | null;
  completion_rate: number | null;
  on_time_rate: number | null;
  quality_rate: number | null;
}

export interface Rules {
  working_days: boolean;
  late: boolean;
  early: boolean;
}

export type DepartmentFigures = Figures & { department: NamedRef | null; employees: number };

export interface CategoryFigures {
  category: NamedRef | null;
  tasks_assigned: number;
  tasks_completed: number;
  tasks_pending: number;
  tasks_overdue: number;
  tasks_timed: number;
  avg_task_seconds: number | null;
  avg_turnaround_seconds: number | null;
  completion_rate: number | null;
  on_time_rate: number | null;
  quality_rate: number | null;
}

export type Granularity = "day" | "week" | "month";

export interface AttendancePoint {
  start: string;
  present: number;
  absent: number;
  on_leave: number;
  late: number;
  early: number;
  worked_minutes: number;
  overtime_minutes: number;
}

export interface Overview {
  date_from: string;
  date_to: string;
  employees: number;
  totals: Figures;
  departments: DepartmentFigures[];
  categories: CategoryFigures[];
  attendance: AttendancePoint[];
  results: { employee: PersonRef; figures: Figures; badges: string[] }[];
  rules: Rules;
}

export type TrendPoint = Figures & { year: number; month: number; employees: number };

export interface Evidence {
  metric: string;
  op: "min" | "max";
  value: number;
  label: string;
  unit: string;
  actual: number | null;
  met: boolean;
}

export interface MonthlyReport {
  employee: PersonRef;
  year: number;
  month: number;
  figures: Figures;
  streak: { current: number; longest: number; milestones: number[] };
  badges: { code: string; name: string; description: string; evidence: Evidence[] }[];
  previous: { year: number; month: number; figures: Partial<Figures>; changes: Partial<Record<keyof Figures, number | null>> } | null;
  rules: Rules;
  status: "FINAL" | "PROVISIONAL";
  generated_at: string | null;
}

export interface MonthlyReports {
  year: number;
  month: number;
  finished: boolean;
  departments: DepartmentFigures[];
  results: MonthlyReport[];
}

export interface BadgeAward {
  id: number;
  category: string;
  code: string;
  description: string;
  year: number;
  month: number;
  awarded_at: string;
  revoked_at: string | null;
  evidence: Evidence[];
}

export type DayStatus =
  | "PRESENT" | "HALF_DAY" | "ABSENT" | "ON_LEAVE" | "HOLIDAY" | "WEEKLY_OFF" | "NOT_MARKED" | "PENDING";

export interface CalendarDay {
  date: string;
  status: DayStatus;
  scheduled: boolean;
  attended: boolean;
  late: boolean;
  leave: "FULL" | "FIRST" | "SECOND" | null;
  holiday: string | null;
}

export interface Streak {
  current: number;
  longest: number;
  current_since: string | null;
  milestones: { days: number; achieved_on: string | null }[];
  next_milestone: number | null;
}

export interface StreakResponse {
  employee: number;
  streak: Streak & { working_days_configured: boolean; year: number; month: number; today: string; calendar: CalendarDay[] };
  badges: BadgeAward[];
}

export interface SheetDay extends CalendarDay {
  check_in: string | null;
  check_out: string | null;
  checkout_reason: string;
  mode: string | null;
  missing_check_out: boolean;
  worked_minutes: number | null;
  early_minutes: number | null;
  overtime_sessions: number;
  overtime_seconds: number;
}

export interface SheetTask {
  id: number;
  title: string;
  category: string | null;
  complexity: string;
  priority: string;
  status: string;
  assigned_at: string;
  assigned_by?: string | null;
  due_date: string | null;
  started_at: string | null;
  completed_at: string | null;
  time_status: "RECORDED" | "PARTIAL" | "UNAVAILABLE";
  recorded_seconds: number | null;
  completed_late: boolean;
  review_status: string;
  awaits_validation: boolean;
}

export interface Sheet {
  employee: PersonRef & { joining_date: string; has_photo: boolean; photo_version: string | null };
  year: number;
  month: number;
  today: string;
  tracking_since: string | null;
  figures: Figures;
  report: MonthlyReport | null;
  days: SheetDay[];
  tasks: SheetTask[];
  overtime: {
    id: number;
    date: string;
    started_at: string;
    ended_at: string | null;
    duration_seconds: number | null;
    status: string;
    end_reason: string;
  }[];
  streak: Streak;
  badges: BadgeAward[];
}

export interface DayDetail {
  date: string;
  day: SheetDay | null;
  events: { kind: "BREAK" | "MEETING" | "NON_WORKING" | "OVERTIME" | "TASK"; started_at: string; ended_at: string | null; label: string }[];
}

export interface Criterion {
  metric: string;
  op: "min" | "max";
  value: number;
}

export interface BadgeCategory {
  id: number;
  code: string;
  name: string;
  description: string;
  criteria: Criterion[];
  is_active: boolean;
}

export interface BadgeCategories {
  results: BadgeCategory[];
  metrics: { key: string; label: string; unit: string }[];
  score_weights: Record<string, number>;
}

/** What is shown when a figure is not known. */
export const NA = "n/a";

export const count = (v: number | null | undefined) => (v === null || v === undefined ? NA : String(v));
export const rate = (v: number | null | undefined) => (v === null || v === undefined ? NA : `${v}%`);
/** 5400 -> "1h 30m"; under a minute -> "< 1m". Unknown -> "n/a". */
export function duration(seconds: number | null | undefined) {
  if (seconds === null || seconds === undefined) return NA;
  if (seconds > 0 && seconds < 60) return "< 1m";
  return fmtMinutes(Math.floor(seconds / 60));
}

/** 90, "%" -> "90%"; 5, "tasks" -> "5 tasks". */
export const withUnit = (v: number | null, unit: string) => (v === null ? NA : `${v}${unit === "%" ? "" : " "}${unit}`);

type Kind = "count" | "rate" | "minutes" | "seconds" | "points";
/** Figures offered for comparisons and trends. `better`: which direction is an improvement. */
export const MEASURES: { key: keyof Figures; label: string; kind: Kind; better?: "up" | "down" }[] = [
  { key: "score", label: "Overall score", kind: "points", better: "up" },
  { key: "completion_rate", label: "Task completion rate", kind: "rate", better: "up" },
  { key: "on_time_rate", label: "Deadlines met", kind: "rate", better: "up" },
  { key: "quality_rate", label: "Reviewed work approved", kind: "rate", better: "up" },
  { key: "attendance_rate", label: "Attendance", kind: "rate", better: "up" },
  { key: "punctuality_rate", label: "On-time arrivals", kind: "rate", better: "up" },
  { key: "scheduled_days", label: "Scheduled working days", kind: "count" },
  { key: "present_days", label: "Present days", kind: "count" },
  { key: "absent_days", label: "Absent days", kind: "count", better: "down" },
  { key: "leave_days", label: "Approved leave days", kind: "count" },
  { key: "late_arrivals", label: "Late arrivals", kind: "count", better: "down" },
  { key: "early_departures", label: "Early departures", kind: "count", better: "down" },
  { key: "worked_minutes", label: "Working hours", kind: "minutes" },
  { key: "overtime_sessions", label: "Overtime sessions", kind: "count" },
  { key: "overtime_minutes", label: "Overtime hours", kind: "minutes" },
  { key: "tasks_assigned", label: "Tasks assigned", kind: "count" },
  { key: "tasks_completed", label: "Tasks completed", kind: "count" },
  { key: "tasks_pending", label: "Tasks pending", kind: "count" },
  { key: "tasks_overdue", label: "Tasks overdue", kind: "count", better: "down" },
  { key: "avg_task_seconds", label: "Average recorded work time per task", kind: "seconds" },
  { key: "avg_turnaround_seconds", label: "Average time from assignment to completion", kind: "seconds" },
];
export const measure = (key: string) => MEASURES.find((m) => m.key === key)!;

export function show(key: keyof Figures, value: number | null | undefined) {
  const kind = measure(key).kind;
  if (kind === "rate") return rate(value);
  if (kind === "minutes") return value === null || value === undefined ? NA : fmtMinutes(value);
  if (kind === "seconds") return duration(value);
  return count(value);
}

/** "+3", "-1h 30m", "no change"; null when there is nothing to compare. */
export function change(key: keyof Figures, value: number | null | undefined) {
  if (value === null || value === undefined) return null;
  if (value === 0) return "no change";
  const kind = measure(key).kind;
  const size = kind === "rate" ? `${Math.abs(value)} points` : show(key, Math.abs(value));
  return `${value > 0 ? "+" : "−"}${size}`;
}
