// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/lib/api";
import { Providers, mockFetch } from "@/test/utils";
import { ReauthDialog } from "./ReauthDialog";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function setup() {
  let confirmed = false;
  const { calls } = mockFetch((url, init) => {
    if (url === "/api/auth/reauthenticate/") {
      if (JSON.parse(String(init?.body)).password !== "right")
        return { status: 400, body: { error: { code: "validation_error", message: "The password is incorrect.", fields: { password: ["The password is incorrect."] } } } };
      confirmed = true;
      return { body: { detail: "ok" } };
    }
    if (url === "/api/roles/4/")
      return confirmed ? { body: { id: 4 } } : { status: 403, body: { error: { code: "reauthentication_required", message: "Confirm your password to continue.", fields: {} } } };
  });
  render(<Providers><ReauthDialog /></Providers>);
  return calls;
}

const save = () => api("/api/roles/4/", { method: "PATCH", body: { permissions: [] } });

describe("password confirmation before sensitive changes", () => {
  it("asks, shows a wrong password, then repeats the request by itself", async () => {
    const calls = setup();
    const result = save();
    const input = await screen.findByLabelText(/Your password/);
    fireEvent.change(input, { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("The password is incorrect.")).toBeTruthy();
    fireEvent.change(input, { target: { value: "right" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await expect(result).resolves.toEqual({ id: 4 });
    expect(calls.filter((c) => c.url === "/api/roles/4/")).toHaveLength(2);
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("changes nothing when it is cancelled", async () => {
    const calls = setup();
    const result = save().catch((e: ApiError) => e.code);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await expect(result).resolves.toBe("reauthentication_required");
    expect(calls.filter((c) => c.url === "/api/roles/4/")).toHaveLength(1);
  });
});
