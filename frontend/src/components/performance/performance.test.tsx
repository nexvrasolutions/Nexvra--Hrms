// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import PerformancePage from "@/app/(app)/performance/page";
import { change, duration, show, type Figures, type MonthlyReport, type Sheet } from "@/lib/performance";
import { visibleNav } from "@/lib/nav";
import { ME, Providers, mockFetch, type MockReply } from "@/test/utils";
import { niceMax } from "./Charts";
import { EmployeeSheet } from "./EmployeeSheet";
import { StreakCard } from "./StreakCard";
import { shiftMonth } from "./shared";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }), usePathname: () => "/performance", useSearchParams: () => new URLSearchParams() }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const F: Figures = {
  score: 88.5, scheduled_days: 21, present_days: 19, half_days: 0, absent_days: 1, leave_days: 1, late_arrivals: 2,
  early_departures: 0, missing_check_outs: 0, worked_minutes: 9120, overtime_sessions: 2, overtime_minutes: 150,
  attendance_rate: 95, punctuality_rate: 90, tasks_assigned: 6, tasks_completed: 5, tasks_pending: 1, tasks_overdue: 0,
  tasks_completed_late: 0, tasks_awaiting_validation: 2, tasks_reviewed: 3, tasks_approved: 3, tasks_needing_improvement: 0, tasks_timed: 0, task_minutes: 0,
  avg_task_seconds: null, avg_turnaround_seconds: 7200, completion_rate: 100, on_time_rate: 100, quality_rate: 100,
};
const RULES = { working_days: true, late: true, early: true };
const ENG = { id: 1, name: "Engineering" };
const person = (id: number, full_name: string) => ({ id, employee_code: `EMP-${id}`, full_name, department: ENG, designation: null });
const evidence = [{ metric: "score", op: "min" as const, value: 80, label: "Overall score", unit: "points", actual: 88.5, met: true }];
const report = (id: number, name: string): MonthlyReport => ({
  employee: person(id, name), year: 2026, month: 9, figures: F, streak: { current: 12, longest: 15, milestones: [7] },
  badges: [{ code: "top-performer", name: "Top Performer", description: "Excellent results", evidence }],
  previous: { year: 2026, month: 8, figures: { ...F, late_arrivals: 5 }, changes: { late_arrivals: -3, score: 0 } },
  rules: RULES, status: "FINAL", generated_at: "2026-10-01T00:02:00Z",
});
const DEPT = [{ department: ENG, employees: 2, ...F }];
const OVERVIEW = {
  date_from: "2026-09-01", date_to: "2026-09-30", employees: 2, totals: F, departments: DEPT, categories: [],
  attendance: [{ start: "2026-09-01", present: 2, absent: 1, on_leave: 0, late: 1, early: 0, worked_minutes: 960, overtime_minutes: 0 }],
  results: [{ employee: person(4, "Asha Rao"), figures: F, badges: ["Top Performer"] }, { employee: person(5, "Ben Lee"), figures: F, badges: [] }],
  rules: RULES,
};
const STREAK = {
  current: 12, longest: 15, current_since: "2026-09-10",
  milestones: [7, 15, 30, 60, 100].map((days) => ({ days, achieved_on: days <= 15 ? "2026-09-20" : null })), next_milestone: 30,
};
const day = (date: string, status: string, extra = {}) => ({
  date, status, scheduled: true, attended: status === "PRESENT", late: false, leave: null, holiday: null, check_in: null, check_out: null,
  checkout_reason: "", mode: null, missing_check_out: false, worked_minutes: null, early_minutes: null, overtime_sessions: 0, overtime_seconds: 0, ...extra,
});

function api(url: string, extra?: (url: string, init?: RequestInit) => MockReply | undefined, init?: RequestInit): MockReply | undefined {
  const own = extra?.(url, init);
  if (own) return own;
  if (url.startsWith("/api/performance/overview/")) return { body: OVERVIEW };
  if (url.startsWith("/api/performance/trends/")) return { body: { results: [{ year: 2026, month: 9, employees: 2, ...F }] } };
  if (url.startsWith("/api/performance/monthly/")) return { body: { year: 2026, month: 9, finished: true, departments: DEPT, results: [report(4, "Asha Rao"), report(5, "Ben Lee")] } };
  if (url.startsWith("/api/departments/") || url.startsWith("/api/designations/") || url.startsWith("/api/tasks/categories/"))
    return { body: { count: 1, next: null, previous: null, results: [{ id: 1, name: url.startsWith("/api/dep") ? "Engineering" : "Support", is_active: true }] } };
}

const as = (...permissions: string[]) => ({ ...ME, permissions: [...ME.permissions, ...permissions] });
const page = () => render(<Providers><PerformancePage /></Providers>);

describe("performance figures", () => {
  it("never shows an unknown figure as zero", () => {
    expect(show("absent_days", null)).toBe("n/a");
    expect(show("absent_days", 0)).toBe("0");
    expect(duration(null)).toBe("n/a");
    expect(duration(0)).toBe("0h 00m");
    expect(duration(30)).toBe("< 1m");
    expect(show("worked_minutes", 90)).toBe("1h 30m");
  });
  it("describes changes and month steps", () => {
    expect(change("late_arrivals", -3)).toBe("−3");
    expect(change("quality_rate", 5)).toBe("+5 points");
    expect(change("score", 0)).toBe("no change");
    expect(change("score", null)).toBeNull();
    expect(shiftMonth({ year: 2026, month: 1 }, -1)).toEqual({ year: 2025, month: 12 });
    expect(shiftMonth({ year: 2026, month: 12 }, 1)).toEqual({ year: 2027, month: 1 });
    expect([0, 1, 3, 7, 12, 90].map(niceMax)).toEqual([1, 1, 5, 10, 20, 100]);
  });
});

describe("performance page", () => {
  it("is offered and opened only with a monitoring permission", async () => {
    const hrefs = (me: typeof ME) => visibleNav(me).flatMap((s) => s.items.map((i) => i.href));
    expect(hrefs(ME)).not.toContain("/performance");
    expect(hrefs(as("performance.view_team"))).toContain("/performance");
    const { calls } = mockFetch((url) => api(url));
    page();
    await screen.findByText("You don't have access to this");
    expect(calls.some((c) => c.url.includes("/performance/"))).toBe(false);
  });

  it("shows company totals, charts and employees, and sends the filters", async () => {
    const { calls } = mockFetch((url) => api(url), as("performance.view_all"));
    page();
    expect(await screen.findByText("Total working hours")).toBeTruthy();
    expect(screen.getAllByText("152h 00m").length).toBeGreaterThan(0);
    expect(screen.getByLabelText("01 Sept 2026: 2 present, 0 on approved leave, 1 absent")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Asha Rao" }).getAttribute("href")).toBe("/performance/employees/4");
    fireEvent.change(await screen.findByLabelText("Department"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Attendance by"), { target: { value: "week" } });
    await waitFor(() => expect(calls.some((c) => c.url.includes("overview/") && c.url.includes("department=1") && c.url.includes("granularity=week"))).toBe(true));
    fireEvent.change(screen.getByLabelText("Employee"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Task category"), { target: { value: "1" } });
    await waitFor(() => expect(calls.some((c) => c.url.includes("employee=4") && c.url.includes("category=1"))).toBe(true));
  });

  it("asks for both dates of a range and explains missing company settings", async () => {
    const { calls } = mockFetch(
      (url) => api(url, (u) => (u.includes("overview/") ? { body: { ...OVERVIEW, totals: { ...F, late_arrivals: null }, rules: { working_days: false, late: false, early: false } } } : undefined)),
      as("performance.view_all", "settings.manage"),
    );
    page();
    expect((await screen.findByRole("link", { name: "Open settings" })).getAttribute("href")).toBe("/settings");
    fireEvent.change(screen.getByLabelText("Period"), { target: { value: "range" } });
    expect(await screen.findByText("Choose both dates")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-09-01" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-09-10" } });
    await waitFor(() => expect(calls.some((c) => c.url.includes("date_from=2026-09-01&date_to=2026-09-10") && !c.url.includes("year="))).toBe(true));
  });

  it("lists monthly reports, compares employees and links the files", async () => {
    mockFetch((url) => api(url), as("performance.view_all"));
    page();
    fireEvent.click(await screen.findByRole("tab", { name: "Monthly Employee Updates" }));
    fireEvent.click(await screen.findByLabelText("Compare Asha Rao"));
    fireEvent.click(screen.getByLabelText("Compare Ben Lee"));
    fireEvent.click(screen.getByRole("button", { name: "Compare (2)" }));
    expect(within(screen.getByRole("dialog")).getByText("Ben Lee")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.getByRole("link", { name: /Export Excel/ }).getAttribute("href")).toMatch(/^\/api\/performance\/monthly\/\?export=xlsx&year=\d+&month=\d+$/);
    expect(screen.queryByRole("button", { name: "Recalculate" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Asha Rao" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Final report")).toBeTruthy();
    expect(within(dialog).getByText(/−3/).textContent).toContain("better");
    expect(within(dialog).getByRole("link", { name: /Export PDF/ }).getAttribute("href")).toContain("/api/performance/employees/4/report/?export=pdf");
  });

  it("lets only a performance manager recalculate, after confirming", async () => {
    const { calls } = mockFetch((url, init) => api(url, (u) => (u.endsWith("recalculate/") ? { body: { employees: 2 } } : undefined), init), as("performance.view_all", "performance.manage"));
    page();
    fireEvent.click(await screen.findByRole("tab", { name: "Monthly Employee Updates" }));
    fireEvent.click(await screen.findByRole("button", { name: "Recalculate" }));
    expect(calls.some((c) => c.url.endsWith("recalculate/"))).toBe(false);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Recalculate" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("recalculate/"))?.init?.method).toBe("POST"));
  });

  it("shows criteria to HR and edits them only for a performance manager", async () => {
    const CATEGORIES = {
      results: [{ id: 3, code: "top-performer", name: "Top Performer", description: "Excellent", is_active: true, criteria: [{ metric: "score", op: "min", value: 90 }] }],
      metrics: [{ key: "score", label: "Overall score", unit: "points" }], score_weights: { completion_rate: 25 },
    };
    const refuse = { status: 400, body: { error: { code: "invalid", message: "Check the form.", fields: { criteria: ["Overall score: enter a number."] } } } };
    const route = (url: string, init?: RequestInit) =>
      api(url, (u) => (u.startsWith("/api/performance/categories/") ? (init?.method === "PATCH" ? refuse : { body: CATEGORIES }) : undefined), init);
    mockFetch(route, as("performance.view_all"));
    page();
    fireEvent.click(await screen.findByRole("tab", { name: "Badges and criteria" }));
    expect(await screen.findByText("Overall score: at least 90 points")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit Top Performer" })).toBeNull();
    cleanup();
    const { calls } = mockFetch(route, as("performance.view_all", "performance.manage"));
    page();
    fireEvent.click(await screen.findByRole("tab", { name: "Badges and criteria" }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit Top Performer" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Overall score: enter a number.")).toBeTruthy();
    // An empty value is sent as "no value", never as 0.
    expect(JSON.parse(String(calls.find((c) => c.init?.method === "PATCH")?.init?.body)).criteria[0].value).toBeNull();
  });
});

describe("streak card", () => {
  const body = (configured = true) => ({
    employee: 4,
    streak: { ...STREAK, working_days_configured: configured, year: 2026, month: 9, today: "2026-09-30", calendar: [day("2026-09-01", "PRESENT", { late: true }), day("2026-09-02", "ON_LEAVE"), day("2026-09-03", "ABSENT")] },
    badges: [{ id: 1, category: "Top Performer", code: "top-performer", description: "", year: 2026, month: 8, awarded_at: "", revoked_at: null, evidence }],
  });
  const card = () => render(<Providers><StreakCard employeeId={4} /></Providers>);

  it("shows the streak, milestones, calendar and badges", async () => {
    mockFetch((url) => (url.includes("/streak/") ? { body: body() } : undefined));
    card();
    expect((await screen.findByTestId("current-streak")).textContent).toBe("12 days");
    expect(screen.getByText("01 Sept 2026: Present, late")).toBeTruthy();
    expect(screen.getByText("02 Sept 2026: Approved leave")).toBeTruthy();
    expect(screen.getByText("30 days · not yet")).toBeTruthy();
    expect(screen.getByText("Top Performer · August 2026")).toBeTruthy();
  });

  it("explains a missing working-day setting instead of showing zero", async () => {
    mockFetch((url) => (url.includes("/streak/") ? { body: body(false) } : undefined));
    card();
    expect(await screen.findByText(/streak is not available yet/)).toBeTruthy();
    expect(screen.queryByTestId("current-streak")).toBeNull();
  });

  it("stays hidden when the person is outside the viewer's scope", async () => {
    const { calls } = mockFetch((url) => (url.includes("/streak/") ? { status: 404, body: { error: { code: "not_found", message: "Not found", fields: {} } } } : undefined));
    card();
    await waitFor(() => expect(calls.some((c) => c.url.includes("/streak/"))).toBe(true));
    await waitFor(() => expect(screen.queryByText("Attendance streak and badges")).toBeNull());
  });
});

describe("monitoring sheet", () => {
  const SHEET = {
    employee: { ...person(4, "Asha Rao"), joining_date: "2024-01-01", has_photo: false, photo_version: null },
    year: 2026, month: 9, today: "2026-09-30", tracking_since: "2026-01-01", figures: F, report: report(4, "Asha Rao"),
    days: [day("2026-09-01", "PRESENT", { check_in: "2026-09-01T03:30:00Z", check_out: "2026-09-01T12:30:00Z", worked_minutes: 480, checkout_reason: "ADMIN" }), day("2026-09-02", "PRESENT", { check_in: "2026-09-02T03:30:00Z", missing_check_out: true })],
    tasks: [
      { id: 1, title: "Old task", category: null, complexity: "", priority: "LOW", status: "COMPLETED", assigned_at: "2026-09-01T03:30:00Z", due_date: null, started_at: null, completed_at: "2026-09-01T05:30:00Z", time_status: "UNAVAILABLE", recorded_seconds: null, completed_late: false, review_status: "", awaits_validation: true },
      { id: 2, title: "New task", category: "Support", complexity: "HIGH", priority: "LOW", status: "COMPLETED", assigned_at: "2026-09-01T03:30:00Z", due_date: null, started_at: "2026-09-01T04:30:00Z", completed_at: "2026-09-01T06:00:00Z", time_status: "RECORDED", recorded_seconds: 5400, completed_late: false, review_status: "APPROVED", awaits_validation: false },
    ],
    overtime: [], streak: STREAK, badges: [],
  } as unknown as Sheet;

  it("shows attendance times, says what is missing and never invents task time", async () => {
    const { calls } = mockFetch((url) => (url.includes("/day/") ? { body: { date: "2026-09-01", day: SHEET.days[0], events: [{ kind: "TASK", started_at: "2026-09-01T04:30:00Z", ended_at: null, label: "New task" }] } } : url.includes("/employees/4/") ? { body: SHEET } : undefined));
    render(<Providers><EmployeeSheet employeeId={4} initial={{ year: 2026, month: 9 }} /></Providers>);
    expect(await screen.findByText("Missing")).toBeTruthy();
    expect(screen.getByText(/Signing out of the app is never counted/)).toBeTruthy();
    expect(screen.getByText("6:00 PM")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Tasks" }));
    expect(within(screen.getByText("Old task").closest("tr")!).getAllByText("Unavailable")).toHaveLength(2);
    expect(within(screen.getByText("New task").closest("tr")!).getByText("1h 30m")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Open a date"), { target: { value: "2026-09-01" } });
    expect(await screen.findByText("Task: New task")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous month" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/employees/4/?year=2026&month=8"))).toBe(true));
  });
});
