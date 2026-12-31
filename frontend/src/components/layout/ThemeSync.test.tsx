// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppearanceCard } from "@/components/employees/AppearanceCard";
import { ToastProvider } from "@/components/ui/Overlay";
import { AuthProvider, useAuth } from "@/lib/auth";
import { ThemeProvider } from "@/lib/theme";
import { THEME_KEY } from "@/lib/theme-script";
import type { Me } from "@/lib/types";
import { ME, mockFetch, type Route } from "@/test/utils";
import { ThemeSync } from "./ThemeSync";

const isDark = () => document.documentElement.classList.contains("dark");
const stored = () => window.localStorage.getItem(THEME_KEY);
const radio = (name: RegExp) => screen.getByRole("radio", { name }) as HTMLInputElement;
let auth: ReturnType<typeof useAuth>;
let deviceDark = false;

function Probe() {
  auth = useAuth();
  return <p>{auth.me ? auth.me.email : auth.loading ? "loading" : "signed out"}</p>;
}

function start(me: Me | null, route: Route = () => undefined) {
  const mock = mockFetch((url, init) => {
    const own = route(url, init);
    if (own) return own;
    if (url === "/api/auth/session/") return { body: { authenticated: me !== null, user: me } };
    if (url === "/api/auth/logout/" || url === "/api/auth/csrf/") return { status: 204 };
    if (url === "/api/auth/preferences/") return { body: JSON.parse(String(init?.body)) };
  });
  render(
    <ThemeProvider>
      <AuthProvider>
        <ToastProvider>
          <ThemeSync />
          <Probe />
          <AppearanceCard />
        </ToastProvider>
      </AuthProvider>
    </ThemeProvider>,
  );
  return mock;
}
const saves = (calls: { url: string; init?: RequestInit }[]) =>
  calls.filter((c) => c.url === "/api/auth/preferences/").map((c) => JSON.parse(String(c.init?.body)).theme);

beforeEach(() => {
  window.localStorage.clear();
  document.documentElement.className = "";
  deviceDark = false;
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: () => ({ matches: deviceDark, addEventListener: vi.fn(), removeEventListener: vi.fn() }),
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("theme on the account", () => {
  it("applies the account's theme after sign-in, not what another person left in the browser", async () => {
    window.localStorage.setItem(THEME_KEY, "light");
    const { calls } = start({ ...ME, theme: "dark" });
    await waitFor(() => expect(isDark()).toBe(true));
    await waitFor(() => expect(radio(/Dark/).checked).toBe(true));
    expect(saves(calls)).toEqual([]);
  });

  it("saves Light, Dark and System default from the profile", async () => {
    const { calls } = start({ ...ME, theme: "system" });
    await screen.findByText(ME.email);
    fireEvent.click(radio(/Dark/));
    expect(isDark()).toBe(true);
    await waitFor(() => expect(saves(calls)).toEqual(["dark"]));
    fireEvent.click(radio(/Light/));
    expect(isDark()).toBe(false);
    await waitFor(() => expect(saves(calls)).toEqual(["dark", "light"]));
    deviceDark = true;
    fireEvent.click(radio(/System default/));
    expect(isDark()).toBe(true);
    await waitFor(() => expect(saves(calls)).toEqual(["dark", "light", "system"]));
  });

  it("stores the last of several quick choices last", async () => {
    let release = () => undefined as void;
    const gate = new Promise<void>((r) => (release = r));
    const { calls } = start({ ...ME, theme: "system" }, (url) =>
      url === "/api/auth/preferences/" && saves(calls).length === 1 ? gate.then(() => ({ body: {} })) : undefined);
    await screen.findByText(ME.email);
    fireEvent.click(radio(/Dark/));
    fireEvent.click(radio(/System default/));
    fireEvent.click(radio(/Light/));
    expect(saves(calls)).toEqual(["dark"]);
    await act(async () => release());
    await waitFor(() => expect(saves(calls)).toEqual(["dark", "light"]));
  });

  it("forgets the theme on sign-out and gives the next person their own", async () => {
    const next = { ...ME, id: 8, email: "next@example.test", theme: "light" as const };
    start({ ...ME, theme: "dark" }, (url) => (url === "/api/auth/login/" ? { body: next } : undefined));
    await waitFor(() => expect(isDark()).toBe(true));
    await act(() => auth.logout());
    expect(stored()).toBeNull();
    expect(isDark()).toBe(false);
    deviceDark = true;
    await act(async () => void (await auth.login("next@example.test", "x")));
    expect(isDark()).toBe(false);
    expect(stored()).toBe("light");
  });

  it("keeps the choice on screen and says so when it cannot be saved", async () => {
    start({ ...ME, theme: "light" }, (url) => (url === "/api/auth/preferences/" ? { status: 503, body: {} } : undefined));
    await screen.findByText(ME.email);
    fireEvent.click(radio(/Dark/));
    expect(await screen.findByText(/could not be saved to your account/)).toBeTruthy();
    expect(isDark()).toBe(true);
  });

  it("keeps the saved theme when the server is unreachable", async () => {
    window.localStorage.setItem(THEME_KEY, "dark");
    start(null, (url) => (url === "/api/auth/session/" ? { status: 503, body: {} } : undefined));
    await screen.findByText("signed out");
    expect(stored()).toBe("dark");
    expect(isDark()).toBe(true);
  });

  it("follows a change made in another tab", async () => {
    start({ ...ME, theme: "light" });
    await screen.findByText(ME.email);
    window.localStorage.setItem(THEME_KEY, "dark");
    act(() => void window.dispatchEvent(new StorageEvent("storage", { key: THEME_KEY })));
    expect(isDark()).toBe(true);
  });
});
