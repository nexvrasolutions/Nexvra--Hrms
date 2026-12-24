// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { Providers, mockFetch } from "@/test/utils";
import type { PushState } from "@/lib/push";
import { PushNotificationsCard } from "./PushNotificationsCard";

const STATE: PushState = {
  enabled: true,
  public_key: "BPublicKeyExample",
  subscribed: 1,
  push_enabled: true,
  muted_types: [],
  muteable_types: ["TASK_RESPONSE", "TASK_REMINDER", "PASSWORD_CHANGED"],
  always_pushed: ["PASSWORD_CHANGED"],
};

afterEach(cleanup);

describe("push notifications settings", () => {
  it("says push is unavailable when the server has no VAPID keys", async () => {
    mockFetch((url) =>
      url === "/api/notifications/push/"
        ? { body: { ...STATE, enabled: false, public_key: "", subscribed: 0 } }
        : undefined,
    );

    render(<Providers><PushNotificationsCard /></Providers>);

    expect(await screen.findByText(/not configured on this server/i)).toBeTruthy();
    expect(screen.getByText("Unavailable")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /turn on/i })).toBeNull();
  });

  it("explains that this browser cannot receive push", async () => {
    mockFetch((url) => (url === "/api/notifications/push/" ? { body: { ...STATE, subscribed: 0 } } : undefined));

    render(<Providers><PushNotificationsCard /></Providers>);

    expect(await screen.findByText(/This browser cannot receive push notifications/i)).toBeTruthy();
  });

  it("shows the mute list once the device is subscribed, without offering security alerts", async () => {
    mockFetch((url) => (url === "/api/notifications/push/" ? { body: STATE } : undefined));

    render(<Providers><PushNotificationsCard /></Providers>);

    expect(await screen.findByText("Mute categories")).toBeTruthy();
    expect(screen.getByLabelText(/Tasks assigned|Task responses/i)).toBeTruthy();
    expect(screen.queryByLabelText(/Password/i)).toBeNull();
    expect(screen.getByText(/Security alerts are always pushed/i)).toBeTruthy();
  });

  it("saves a muted category", async () => {
    const { calls } = mockFetch((url) => {
      if (url === "/api/notifications/preferences/") return { body: { ...STATE, muted_types: ["TASK_RESPONSE"] } };
      if (url === "/api/notifications/push/") return { body: STATE };
      return undefined;
    });

    render(<Providers><PushNotificationsCard /></Providers>);
    const checkbox = (await screen.findByLabelText(/Task responses/i)) as HTMLInputElement;
    fireEvent.click(checkbox);

    await waitFor(() => expect(calls.some((call) => call.url === "/api/notifications/preferences/")).toBe(true));
    const patch = calls.find((call) => call.url === "/api/notifications/preferences/");
    expect(patch?.init?.method).toBe("PATCH");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ muted_types: ["TASK_RESPONSE"] });
  });

  it("pauses every push without touching the in-app list", async () => {
    const { calls } = mockFetch((url) => {
      if (url === "/api/notifications/preferences/") return { body: { ...STATE, push_enabled: false } };
      if (url === "/api/notifications/push/") return { body: STATE };
      return undefined;
    });

    render(<Providers><PushNotificationsCard /></Providers>);
    const toggle = (await screen.findByRole("checkbox", { name: /^On$/ })) as HTMLInputElement;
    fireEvent.click(toggle);

    await waitFor(() => expect(calls.some((call) => call.url === "/api/notifications/preferences/")).toBe(true));
    const patch = calls.find((call) => call.url === "/api/notifications/preferences/");
    expect(JSON.parse(String(patch?.init?.body))).toEqual({ push_enabled: false });
  });
});
