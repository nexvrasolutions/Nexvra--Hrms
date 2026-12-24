// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ME, Providers, mockFetch } from "@/test/utils";
import { RequestTaskModal } from "./RequestTaskModal";

const ME_WITH_REQUEST = { ...ME, permissions: [...ME.permissions, "employees.view_department", "tasks.assign_peer"] };

const BOB = {
  id: 11,
  employee_code: "EMP-BOB",
  full_name: "Bob Brown",
  username: "bob",
  department: { id: 3, name: "Engineering" },
  designation: { id: 5, name: "Engineer" },
  has_photo: false,
  photo_version: null,
};

afterEach(cleanup);

describe("request a task for a colleague", () => {
  it("sends the request for the selected colleague and says who decides", async () => {
    const { calls } = mockFetch(
      (url) => {
        if (url.startsWith("/api/employees/search/")) return { body: { count: 1, limit: 20, results: [BOB] } };
        if (url === "/api/tasks/requests/") return { status: 201, body: { id: 1, status: "PENDING" } };
        return undefined;
      },
      ME_WITH_REQUEST,
    );
    const onCreated = vi.fn();

    render(<Providers><RequestTaskModal open onClose={vi.fn()} onCreated={onCreated} /></Providers>);

    fireEvent.change(screen.getByRole("combobox", { name: "Colleague" }), { target: { value: "bob" } });
    fireEvent.click(await screen.findByTestId("employee-search-option"));
    expect(screen.getByTestId("request-colleague").textContent).toContain("EMP-BOB");

    fireEvent.change(screen.getByLabelText(/^Title/), { target: { value: "Review the release checklist" } });
    fireEvent.click(screen.getByRole("button", { name: /send request/i }));

    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    const post = calls.find((call) => call.url === "/api/tasks/requests/" && call.init?.method === "POST");
    const body = JSON.parse(String(post?.init?.body));
    expect(body.employee_id).toBe(BOB.id);
    expect(body.title).toBe("Review the release checklist");
    // Nothing is assigned yet: the request carries no assignee, only the target employee id.
    expect(body).not.toHaveProperty("assigned_to");
  });

  it("cannot be submitted before a colleague and a title are chosen", () => {
    mockFetch(() => undefined, ME_WITH_REQUEST);

    render(<Providers><RequestTaskModal open onClose={vi.fn()} onCreated={vi.fn()} /></Providers>);

    expect((screen.getByRole("button", { name: /send request/i }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("explains that the department decides who can be picked", () => {
    mockFetch(() => undefined, ME_WITH_REQUEST);

    render(<Providers><RequestTaskModal open onClose={vi.fn()} onCreated={vi.fn()} /></Providers>);

    expect(screen.getByText(/Only colleagues in your own department are listed/i)).toBeTruthy();
  });
});
