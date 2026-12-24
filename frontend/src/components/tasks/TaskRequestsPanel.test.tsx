// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ME, Providers, mockFetch } from "@/test/utils";
import type { TaskRequest } from "@/lib/types";
import { TaskRequestsPanel } from "./TaskRequestsPanel";

// A manager has tasks.approve_team; an employee has tasks.assign_peer.
const MANAGER = { ...ME, permissions: [...ME.permissions, "tasks.approve_team"] };

const PENDING: TaskRequest = {
  id: 4,
  status: "PENDING",
  title: "Prepare the quarterly deck",
  description: "",
  priority: "MEDIUM",
  start_date: null,
  due_date: null,
  requires_response: true,
  requested_by: { id: 9, full_name: "Alice Anderson", username: "alice" },
  requested_for: {
    id: 11,
    employee_code: "EMP-BOB",
    full_name: "Bob Brown",
    username: "bob",
    department: "Engineering",
    designation: "Engineer",
  },
  approver: { id: 7, full_name: "Demo Employee", username: "demo.employee" },
  decided_by: null,
  decided_at: null,
  decision_note: "",
  task_id: null,
  is_requester: false,
  can_decide: true,
  can_cancel: false,
  created_at: "2026-01-01T09:00:00Z",
  updated_at: "2026-01-01T09:00:00Z",
};

function page(results: TaskRequest[]) {
  return { body: { count: results.length, next: null, previous: null, results } };
}

afterEach(cleanup);

describe("task requests panel", () => {
  it("lists requests waiting for the caller's decision", async () => {
    mockFetch((url) => (url.startsWith("/api/tasks/requests/") ? page([PENDING]) : undefined), MANAGER);

    render(<Providers><TaskRequestsPanel version={0} focusId={null} view="to_approve" onViewChange={vi.fn()} onOpenTask={vi.fn()} onChanged={vi.fn()} /></Providers>);

    expect(await screen.findByTestId("task-request-row")).toBeTruthy();
    expect(screen.getByText("Prepare the quarterly deck")).toBeTruthy();
    expect(screen.getByText(/Alice Anderson → Bob Brown/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /approve/i })).toBeTruthy();
  });

  it("approves through the API and refreshes", async () => {
    const { calls } = mockFetch((url) => {
      if (url.endsWith("/approve/")) return { body: { ...PENDING, status: "APPROVED", task_id: 77 } };
      if (url.startsWith("/api/tasks/requests/")) return page([PENDING]);
      return undefined;
    }, MANAGER);
    const onChanged = vi.fn();

    render(<Providers><TaskRequestsPanel version={0} focusId={null} view="to_approve" onViewChange={vi.fn()} onOpenTask={vi.fn()} onChanged={onChanged} /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: /approve/i }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const approveCall = calls.find((call) => call.url.endsWith("/approve/"));
    expect(approveCall?.init?.method).toBe("POST");
  });

  it("requires a reason before rejecting, then sends it", async () => {
    const { calls } = mockFetch((url) => {
      if (url.endsWith("/reject/")) return { body: { ...PENDING, status: "REJECTED", decision_note: "No capacity" } };
      if (url.startsWith("/api/tasks/requests/")) return page([PENDING]);
      return undefined;
    }, MANAGER);

    render(<Providers><TaskRequestsPanel version={0} focusId={null} view="to_approve" onViewChange={vi.fn()} onOpenTask={vi.fn()} onChanged={vi.fn()} /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: /reject/i }));

    const submit = screen.getByRole("button", { name: /reject request/i }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true); // no reason yet

    fireEvent.change(screen.getByLabelText(/reason/i), { target: { value: "No capacity this week" } });
    fireEvent.click(submit);

    await waitFor(() => expect(calls.some((call) => call.url.endsWith("/reject/"))).toBe(true));
    const rejectCall = calls.find((call) => call.url.endsWith("/reject/"));
    expect(JSON.parse(String(rejectCall?.init?.body))).toEqual({ reason: "No capacity this week" });
  });

  it("shows the decision note and the linked task once decided", async () => {
    mockFetch(
      (url) =>
        url.startsWith("/api/tasks/requests/")
          ? page([{ ...PENDING, status: "APPROVED", can_decide: false, task_id: 77, decision_note: "Approved" }])
          : undefined,
      MANAGER,
    );
    const onOpenTask = vi.fn();

    render(<Providers><TaskRequestsPanel version={0} focusId={null} view="to_approve" onViewChange={vi.fn()} onOpenTask={onOpenTask} onChanged={vi.fn()} /></Providers>);

    expect(await screen.findByText("Decision:")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^approve$/i })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /open task/i }));
    expect(onOpenTask).toHaveBeenCalledWith(77);
  });
});
