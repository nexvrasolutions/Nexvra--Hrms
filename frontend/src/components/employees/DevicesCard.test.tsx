// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Providers, mockFetch } from "@/test/utils";
import { DeviceList, DevicesCard } from "./DevicesCard";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const device = (id: number, label: string, extra = {}) => ({
  id, label, ip_address: "192.0.2.1", created_at: "2026-10-01T04:00:00Z", last_used_at: "2026-10-06T04:00:00Z",
  remembered: false, expires_at: null, is_current: false, ...extra,
});

describe("signed-in devices", () => {
  it("shows last use, marks this device, and signs another one out", async () => {
    let rows = [device(1, "Chrome on Windows", { is_current: true, remembered: true, expires_at: "2027-10-01T04:00:00Z" }), device(2, "Safari on iPhone")];
    const { calls } = mockFetch((url) => {
      if (url === "/api/auth/devices/2/revoke/") {
        rows = rows.slice(0, 1);
        return { status: 204 };
      }
      if (url === "/api/auth/devices/") return { body: rows };
    });
    render(<Providers><DevicesCard /></Providers>);
    const items = await screen.findAllByTestId("login-device");
    expect(items[0].textContent).toMatch(/This device.*Remembered.*Last used 06 Oct 2026|This device.*Remembered.*Last used/);
    expect(items[0].textContent).toContain("remembered until");
    fireEvent.click(screen.getByRole("button", { name: "Sign out Safari on iPhone" }));
    await vi.waitFor(() => expect(screen.getAllByTestId("login-device")).toHaveLength(1));
    expect(calls.some((c) => c.url === "/api/auth/devices/2/revoke/" && c.init?.method === "POST")).toBe(true);
    expect(screen.queryByRole("button", { name: "Sign out all other devices" })).toBeNull();
  });

  it("lets an administrator use another person's list", async () => {
    const { calls } = mockFetch((url) => {
      if (url === "/api/users/8/devices/") return { body: [device(5, "Edge on Windows"), device(6, "Chrome on Android")] };
      if (url === "/api/users/8/devices/5/revoke/") return { status: 204 };
    });
    render(<Providers><DeviceList path="/api/users/8/devices/" /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out Edge on Windows" }));
    await vi.waitFor(() => expect(calls.some((c) => c.url === "/api/users/8/devices/5/revoke/")).toBe(true));
    expect(screen.queryByRole("button", { name: "Sign out all other devices" })).toBeNull();
  });
});
