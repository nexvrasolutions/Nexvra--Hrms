// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Providers, mockFetch } from "@/test/utils";
import { TaskDetailModal } from "./TaskDetailModal";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const BASE_TASK = {
  id: 112,
  title: "Review quarterly report",
  description: "Please review the Q3 numbers.",
  priority: "HIGH",
  start_date: null,
  due_date: null,
  status: "PENDING",
  display_status: "PENDING",
  is_overdue: false,
  requires_response: true,
  assigned_to: { id: 9, employee_code: "EMP-009", full_name: "Assigned Person", username: "assigned" },
  assigned_by: null,
  acknowledged_at: null,
  response: "",
  responded_at: null,
  completed_at: null,
  cancelled_at: null,
  cancel_reason: "",
  created_at: "2026-10-01T09:00:00Z",
  updated_at: "2026-10-01T09:00:00Z",
  is_blocking: false,
  is_assignee: true,
  can_manage: false,
};

function mockTask(body: unknown) {
  mockFetch((url) => {
    if (url === "/api/tasks/112/") return { body };
  });
}

describe("TaskDetailModal (regression: /tasks?task=112)", () => {
  it("renders a valid task and its assignee without crashing", async () => {
    mockTask(BASE_TASK);
    render(
      <Providers>
        <TaskDetailModal taskId={112} onClose={() => undefined} onChanged={() => undefined} />
      </Providers>,
    );
    await waitFor(() => expect(screen.getByText("Review quarterly report")).toBeTruthy());
    await waitFor(() =>
      expect(screen.getByText("Assigned Person (EMP-009 · @assigned)")).toBeTruthy(),
    );
  });

  it("shows Unassigned instead of crashing when assigned_to is null (task 112 scenario)", async () => {
    mockTask({ ...BASE_TASK, assigned_to: null });
    render(
      <Providers>
        <TaskDetailModal taskId={112} onClose={() => undefined} onChanged={() => undefined} />
      </Providers>,
    );
    await waitFor(() => expect(screen.getByText("Review quarterly report")).toBeTruthy());
    await waitFor(() => expect(screen.getByText("Unassigned")).toBeTruthy());
    expect(screen.queryByText(/Assigned Person/)).toBeNull();
  });

  it("shows an error state when the task API fails", async () => {
    mockFetch((url) => {
      if (url === "/api/tasks/112/") return { status: 404, body: { error: { code: "not_found", message: "Not found.", fields: {} } } };
    });
    render(
      <Providers>
        <TaskDetailModal taskId={112} onClose={() => undefined} onChanged={() => undefined} />
      </Providers>,
    );
    await waitFor(() => expect(screen.getByText(/not found/i)).toBeTruthy());
  });
});

describe("work time and quality review", () => {
  const time = { status: "RECORDED", seconds: 5400, started_at: "2026-10-01T09:00:00Z", running: true };
  const show = (task: object) => {
    const mock = mockFetch((url) => (url.startsWith("/api/tasks/112/") ? { body: { ...BASE_TASK, ...task } } : undefined));
    render(<Providers><TaskDetailModal taskId={112} onClose={() => undefined} onChanged={() => undefined} /></Providers>);
    return mock;
  };

  it("pauses a running task and resumes a paused one", async () => {
    const open = { status: "IN_PROGRESS", display_status: "IN_PROGRESS" };
    const { calls } = show({ ...open, work_time: time });
    expect(await screen.findByText("1h 30m")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause work" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/tasks/112/pause/" && c.init?.method === "POST")).toBe(true));
    cleanup();
    show({ ...open, work_time: { ...time, running: false } });
    expect(await screen.findByRole("button", { name: "Resume work" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Pause work" })).toBeNull();
  });

  it("says when no work time was recorded", async () => {
    show({ status: "COMPLETED", display_status: "COMPLETED", work_time: { status: "UNAVAILABLE", seconds: null, started_at: null, running: false } });
    expect(await screen.findByText(/Unavailable \(no work time was recorded\)/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve quality" })).toBeNull();
  });

  it("lets a reviewer judge a completed task", async () => {
    const { calls } = show({ status: "COMPLETED", display_status: "COMPLETED", is_assignee: false, can_review: true, work_time: { ...time, running: false } });
    fireEvent.change(await screen.findByLabelText("Review note"), { target: { value: "Check the totals" } });
    fireEvent.click(screen.getByRole("button", { name: "Needs improvement" }));
    await waitFor(() => expect(JSON.parse(String(calls.find((c) => c.url.endsWith("/review/"))?.init?.body))).toEqual({ outcome: "NEEDS_IMPROVEMENT", note: "Check the totals" }));
  });

  it("asks the reviewer of a colleague's task for the complexity and warns about exchanged tasks", async () => {
    const { calls } = show({
      status: "COMPLETED", display_status: "COMPLETED", is_assignee: false, can_review: true, work_time: { ...time, running: false },
      needs_validation: true, review_status: "", complexity: "HIGH", exchanged_tasks: 3,
    });
    expect(await screen.findByText(/Not counted in performance yet/)).toBeTruthy();
    expect(screen.getByText(/assigned tasks to each other: 3/)).toBeTruthy();
    expect(screen.getByText(/The assigner chose high/)).toBeTruthy();
    const approve = screen.getByRole("button", { name: "Approve quality" }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Complexity"), { target: { value: "LOW" } });
    fireEvent.change(screen.getByLabelText("Review note"), { target: { value: "Checked the file" } });
    fireEvent.click(approve);
    await waitFor(() => expect(JSON.parse(String(calls.find((c) => c.url.endsWith("/review/"))?.init?.body))).toEqual({ outcome: "APPROVED", note: "Checked the file", complexity: "LOW" }));
  });

  it("tells the employee that a colleague's task does not count yet, without review buttons", async () => {
    show({ status: "COMPLETED", display_status: "COMPLETED", needs_validation: true, review_status: "", work_time: { ...time, running: false } });
    expect(await screen.findByText(/Waiting for HR or the manager/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve quality" })).toBeNull();
  });
});
