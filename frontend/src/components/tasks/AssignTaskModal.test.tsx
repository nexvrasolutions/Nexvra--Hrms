// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ME, Providers, mockFetch, type MockReply } from "@/test/utils";
import { AssignTaskModal } from "./AssignTaskModal";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const person = (id: number, full_name: string, can_require_response = false) => ({
  id, full_name, employee_code: `EMP-${id}`, username: null, department: { id: 2, name: "Sales" }, designation: null,
  has_photo: false, photo_version: null, can_require_response,
});
const VISHAK = person(4, "Vishak Nair");
const ARUN = person(5, "Arun Kumar");
const ASSIGNER = { ...ME, permissions: [...ME.permissions, "tasks.assign"] };

function setup(people = [VISHAK, ARUN], bulk?: (body: { employee_id: number; tasks: Record<string, unknown>[] }) => MockReply) {
  const onAssigned = vi.fn();
  const onClose = vi.fn();
  const sent: { employee_id: number; tasks: Record<string, unknown>[] }[] = [];
  const { calls } = mockFetch((url, init) => {
    if (url.startsWith("/api/tasks/categories/")) return { body: { count: 1, results: [{ id: 9, name: "Design", is_active: true }] } };
    if (url.startsWith("/api/tasks/assignees/")) return { body: { count: people.length, limit: 20, results: people } };
    if (url === "/api/tasks/bulk/") {
      const body = JSON.parse(String(init?.body));
      sent.push(body);
      return bulk?.(body) ?? { status: 201, body: { count: body.tasks.length, tasks: body.tasks.map((t: object, i: number) => ({ ...t, id: i + 1 })) } };
    }
  }, ASSIGNER);
  render(<Providers><AssignTaskModal open onClose={onClose} onAssigned={onAssigned} /></Providers>);
  return { onAssigned, onClose, sent, calls };
}

async function choose(name: string) {
  fireEvent.change(await screen.findByRole("combobox", { name: "Employee" }), { target: { value: name.slice(0, 3) } });
  fireEvent.click(await screen.findByRole("option", { name: new RegExp(name) }));
}

const row = (n: number) => within(screen.getAllByTestId("task-row")[n - 1]);
const title = (n: number, value: string) => fireEvent.change(row(n).getByLabelText(/^Title/), { target: { value } });
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;

describe("AssignTaskModal", () => {
  it("finds people company-wide by typing and shows name, ID and department", async () => {
    const { calls } = setup();
    fireEvent.change(await screen.findByRole("combobox", { name: "Employee" }), { target: { value: "Vishak" } });
    const option = await screen.findByRole("option", { name: /Vishak Nair/ });
    expect(option.textContent).toContain("EMP-4");
    expect(option.textContent).toContain("Sales");
    expect(calls.some((c) => c.url === "/api/tasks/assignees/?q=Vishak")).toBe(true);
    expect(button("Assign all").disabled).toBe(true);
  });

  it("sends several tasks with their own values in one request", async () => {
    const { sent, onAssigned, onClose } = setup();
    await choose("Vishak Nair");
    title(1, "Login page");
    fireEvent.change(row(1).getByLabelText("Category"), { target: { value: "9" } });
    fireEvent.change(row(1).getByLabelText("Complexity"), { target: { value: "HIGH" } });
    fireEvent.change(row(1).getByLabelText("Priority"), { target: { value: "URGENT" } });
    fireEvent.change(row(1).getByLabelText("Deadline"), { target: { value: "2099-01-05" } });
    fireEvent.click(button("Add task"));
    fireEvent.click(button("Add task"));
    title(2, "Wrong one");
    title(3, "Release notes");
    fireEvent.click(button("Remove task 2"));
    title(2, "Release notes v2"); // still editable
    fireEvent.click(button("Assign all (2)"));

    expect((await screen.findByTestId("assigned-batch")).textContent).toContain("2 tasks assigned to Vishak Nair (EMP-4)");
    expect(sent).toHaveLength(1);
    expect(sent[0].employee_id).toBe(4);
    expect(sent[0].tasks).toMatchObject([
      { title: "Login page", category: 9, complexity: "HIGH", priority: "URGENT", due_date: "2099-01-05T11:30:00.000Z" },
      { title: "Release notes v2", category: null, complexity: "", priority: "MEDIUM", due_date: null },
    ]);
    // A colleague cannot make a task block the check-out, so it is not offered or sent.
    expect("requires_response" in sent[0].tasks[0]).toBe(false);
    expect(onAssigned).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("offers the check-out rule only when the server allows it for this person", async () => {
    const { sent } = setup([person(6, "Bob Brown", true)]);
    await choose("Bob Brown");
    title(1, "Report");
    expect((row(1).getByLabelText(/Response required/) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(button("Assign all"));
    await screen.findByTestId("assigned-batch");
    expect(sent[0].tasks[0].requires_response).toBe(true);
  });

  it("marks the failed task, keeps everything typed, and says nothing was assigned", async () => {
    let first = true;
    setup(undefined, (body) => {
      if (!first) return { status: 201, body: { tasks: body.tasks } };
      first = false;
      return { status: 400, body: { error: { code: "validation_error", message: "Nothing was assigned. Please correct task 2.", fields: { tasks: [{}, { title: ["This employee already has an open task with this title and deadline."] }] } } } };
    });
    await choose("Vishak Nair");
    title(1, "A");
    fireEvent.click(button("Add task"));
    title(2, "B");
    fireEvent.click(button("Assign all (2)"));
    expect(await screen.findByText("Nothing was assigned. Please correct task 2.")).toBeTruthy();
    expect(row(2).getByText(/already has an open task/)).toBeTruthy();
    expect(row(1).queryByText(/already has an open task/)).toBeNull();
    expect(screen.queryByTestId("assigned-batch")).toBeNull();
    title(2, "B2");
    fireEvent.click(button("Assign all (2)"));
    expect(await screen.findByTestId("assigned-batch")).toBeTruthy();
  });

  it("continues with another employee, with the same tasks, and never twice with the same person", async () => {
    const { sent } = setup();
    await choose("Vishak Nair");
    title(1, "Safety training");
    fireEvent.click(button("Assign all"));
    fireEvent.click(await screen.findByRole("button", { name: "Same tasks, another employee" }));

    fireEvent.change(screen.getByRole("combobox", { name: "Employee" }), { target: { value: "a" } });
    const taken = await screen.findByRole("option", { name: /Vishak Nair/ });
    expect(taken.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(taken);
    expect(screen.queryByTestId("assignee")).toBeNull();
    fireEvent.click(screen.getByRole("option", { name: /Arun Kumar/ }));
    fireEvent.click(button("Assign all"));
    await vi.waitFor(() => expect(screen.getAllByTestId("assigned-batch")).toHaveLength(2));
    expect(sent.map((s) => [s.employee_id, s.tasks[0].title])).toEqual([[4, "Safety training"], [5, "Safety training"]]);

    fireEvent.click(button("Assign another employee"));
    expect(screen.getByRole("combobox", { name: "Employee" })).toBeTruthy();
  });

  it("works with the keyboard: arrows and Enter choose, Escape closes only the list", async () => {
    const { onClose, sent } = setup();
    const input = await screen.findByRole("combobox", { name: "Employee" });
    fireEvent.change(input, { target: { value: "a" } });
    await screen.findByRole("option", { name: /Arun Kumar/ });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByTestId("employee-search-results")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.focus(input);
    fireEvent.keyDown(input, { key: "Enter" }); // nothing highlighted: nothing happens
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByTestId("assignee").textContent).toContain("Arun Kumar");
    expect(sent).toHaveLength(0);
  });
});
