// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { ME, Providers, mockFetch } from "@/test/utils";
import type { Colleague } from "@/lib/types";
import { EmployeeSearch } from "./EmployeeSearch";

const PRIYA: Colleague = {
  id: 11,
  employee_code: "EMP-0002",
  full_name: "Vishak Nair",
  username: "vishak",
  department: { id: 3, name: "Engineering" },
  designation: { id: 5, name: "Engineer" },
  has_photo: false,
  photo_version: null,
};

// The EMPLOYEE role gets employees.view_department by default; the shared ME fixture is
// deliberately minimal, so the tests that need the endpoint opt in explicitly.
const ME_WITH_SEARCH = { ...ME, permissions: [...ME.permissions, "employees.view_department"] };

function Harness({ onSelect = vi.fn() }: { onSelect?: (employee: Colleague) => void }) {
  const [value, setValue] = useState("");
  return <EmployeeSearch value={value} onChange={setValue} onSelect={onSelect} />;
}

afterEach(cleanup);

describe("colleague autocomplete", () => {
  it("searches the department endpoint while typing and shows the suggestions", async () => {
    const { calls } = mockFetch(
      (url) =>
        url.startsWith("/api/employees/search/") ? { body: { count: 1, limit: 20, results: [PRIYA] } } : undefined,
      ME_WITH_SEARCH,
    );

    render(<Providers><Harness /></Providers>);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "vis" } });

    const option = await screen.findByTestId("employee-search-option");
    expect(option.textContent).toContain("Vishak Nair");
    expect(option.textContent).toContain("EMP-0002");

    const search = calls.filter((call) => call.url.startsWith("/api/employees/search/"));
    expect(search).toHaveLength(1);
    expect(search[0].url).toContain("q=vis");
    // The department is never sent by the client: the server decides the scope.
    expect(search[0].url).not.toContain("department");
  });

  it("returns the chosen colleague", async () => {
    mockFetch(
      (url) =>
        url.startsWith("/api/employees/search/") ? { body: { count: 1, limit: 20, results: [PRIYA] } } : undefined,
      ME_WITH_SEARCH,
    );
    const onSelect = vi.fn();

    render(<Providers><Harness onSelect={onSelect} /></Providers>);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "vis" } });
    fireEvent.click(await screen.findByTestId("employee-search-option"));

    expect(onSelect).toHaveBeenCalledWith(PRIYA);
    expect(screen.queryByTestId("employee-search-results")).toBeNull();
  });

  it("supports keyboard selection", async () => {
    mockFetch(
      (url) =>
        url.startsWith("/api/employees/search/") ? { body: { count: 1, limit: 20, results: [PRIYA] } } : undefined,
      ME_WITH_SEARCH,
    );
    const onSelect = vi.fn();

    render(<Providers><Harness onSelect={onSelect} /></Providers>);
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "vis" } });
    await screen.findByTestId("employee-search-option");

    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith(PRIYA);
  });

  it("says so when the department has no match", async () => {
    mockFetch(
      (url) => (url.startsWith("/api/employees/search/") ? { body: { count: 0, limit: 20, results: [] } } : undefined),
      ME_WITH_SEARCH,
    );

    render(<Providers><Harness /></Providers>);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "zzz" } });

    expect(await screen.findByText("No colleagues found in your department.")).toBeTruthy();
  });

  it("does not call the endpoint without the permission", async () => {
    const { calls } = mockFetch(() => undefined, {
      id: 1,
      email: "e@example.test",
      username: "e",
      first_name: "E",
      last_name: "X",
      full_name: "E X",
      role: { id: 4, code: "EMPLOYEE", name: "Employee", level: 10 },
      permissions: ["attendance.self"],
      employee: null,
    });

    render(<Providers><Harness /></Providers>);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "vis" } });

    await waitFor(() => expect(screen.queryByTestId("employee-search-option")).toBeNull());
    expect(calls.some((call) => call.url.startsWith("/api/employees/search/"))).toBe(false);
  });
});
