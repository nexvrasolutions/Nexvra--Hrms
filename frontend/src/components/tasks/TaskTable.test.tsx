// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ME, Providers, mockFetch } from "@/test/utils";
import { TaskTable } from "./TaskTable";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const HR = { ...ME, permissions: ["tasks.view_all", "tasks.manage"] };
const TASK = {
  id: 5, title: "Write report", description: "", priority: "HIGH", start_date: null, due_date: null, status: "IN_PROGRESS",
  display_status: "PAUSED", is_paused: true, assigned_to: { id: 9, employee_code: "E-9", full_name: "Bob Ray", department: "Sales" },
  previous_assignees: [{ id: 8, employee_code: "E-8", full_name: "Alice Fox" }], assigned_by: { id: 1, full_name: "Hana HR", username: "hana" },
  response: "", completed_at: null, created_at: "2026-10-01T09:00:00Z", assigned_at: "2026-10-03T09:00:00Z", updated_at: "2026-10-03T09:00:00Z", is_blocking: false,
};
const totals = { PENDING: 0, IN_PROGRESS: 0, PAUSED: 1, COMPLETED: 0, CANCELLED: 0, OVERDUE: 0 };

function show(props: Partial<Parameters<typeof TaskTable>[0]> = {}, results: unknown[] = [TASK]) {
  const onOpen = vi.fn();
  const { calls } = mockFetch((url) => {
    if (url.startsWith("/api/tasks/summary/"))
      return { body: { group: "department", results: [{ id: 3, name: "Sales", employee_code: null, total: 1, ...totals }, { id: null, name: null, employee_code: null, total: 2, ...totals }] } };
    if (url.startsWith("/api/tasks/people/")) return { body: { count: 1, limit: 20, results: [{ id: 8, employee_code: "E-8", full_name: "Alice Fox", username: "alice", department: null, designation: null, has_photo: false, photo_version: null }] } };
    if (url.startsWith("/api/tasks/")) return { body: { count: results.length, next: null, previous: null, results } };
    if (url.startsWith("/api/departments/")) return { body: { count: 1, results: [{ id: 3, name: "Sales" }] } };
  }, HR);
  render(<Providers><TaskTable title="All tasks" monitor onOpen={onOpen} {...props} /></Providers>);
  const last = () => new URL(calls.filter((c) => c.url.startsWith("/api/tasks/?")).at(-1)!.url, "http://x").searchParams;
  return { calls, last, onOpen };
}
const pick = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("TaskTable", () => {
  it("shows a paused task, its earlier employee and opens it", async () => {
    const { onOpen } = show();
    fireEvent.click(await screen.findByRole("button", { name: "Write report" }));
    expect(onOpen).toHaveBeenCalledWith(5);
    const row = screen.getByRole("button", { name: "Write report" }).closest("tr")!;
    expect(within(row).getByText("Paused")).toBeTruthy();
    expect(within(row).getByText("Before: Alice Fox")).toBeTruthy();
  });

  it("sends every filter, and clears them", async () => {
    const { last } = show();
    await screen.findByText("Write report");
    await screen.findByRole("option", { name: "Sales" });
    pick("Search tasks or people", "report");
    pick("Assigned by", "hana");
    pick("Status", "PAUSED");
    pick("Department", "3");
    pick("Date type", "due");
    pick("From", "2026-10-01");
    pick("To", "2026-10-31");
    await waitFor(() => expect(last().get("assigner")).toBe("hana"));
    expect(Object.fromEntries(["search", "status", "department", "due_from", "due_to", "assigned_from"].map((k) => [k, last().get(k)]))).toEqual({
      search: "report", status: "PAUSED", department: "3", due_from: "2026-10-01", due_to: "2026-10-31", assigned_from: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(last().get("status")).toBeNull());
    await waitFor(() => expect(last().get("assigner")).toBeNull());
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
  });

  it("filters by a chosen employee", async () => {
    const { last } = show();
    fireEvent.change(await screen.findByLabelText("Employee"), { target: { value: "ali" } });
    fireEvent.click(await screen.findByTestId("employee-search-option"));
    await waitFor(() => expect(last().get("employee")).toBe("8"));
    fireEvent.click(screen.getByRole("button", { name: "Remove employee filter" }));
    await waitFor(() => expect(last().get("employee")).toBeNull());
  });

  it("shows totals and opens a department, also the one without a name", async () => {
    const { last } = show();
    await screen.findByText("Write report");
    pick("Totals", "department");
    const section = await screen.findByRole("region", { name: "Totals by department" });
    fireEvent.click(within(section).getByRole("button", { name: "No department" }));
    await waitFor(() => expect(last().get("department")).toBe("none"));
    fireEvent.click(within(section).getByRole("button", { name: "Sales" }));
    await waitFor(() => expect(last().get("department")).toBe("3"));
  });

  it("keeps a person's own list to that person", async () => {
    const { last } = show({ monitor: false, scope: { mine: true } });
    await screen.findByText("Write report");
    expect(last().get("mine")).toBe("true");
    expect(screen.queryByLabelText("Department")).toBeNull();
    expect(screen.queryByLabelText("Employee")).toBeNull();
    expect(screen.queryByText("Bob Ray")).toBeNull();
  });
});
