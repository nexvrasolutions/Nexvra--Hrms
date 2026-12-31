// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/components/layout/AppShell";
import { ME, Providers, mockFetch, type MockReply } from "@/test/utils";
import { api } from "./api";
import { useAuth } from "./auth";

const replace = vi.fn();
const router = { replace, push: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/tasks" }));

const UNAUTHENTICATED: MockReply = { status: 401, body: { error: { code: "not_authenticated", message: "No", fields: {} } } };
const DOWN: MockReply = { status: 503, body: { error: { code: "backend_unavailable", message: "Down", fields: {} } } };
const SIGNED_OUT: MockReply = { body: { authenticated: false, user: null } };

let auth: ReturnType<typeof useAuth>;
function Probe() {
  auth = useAuth();
  return <p>{auth.loading ? "loading" : (auth.me?.email ?? "signed out")}</p>;
}

async function signedIn(route: (url: string) => MockReply | undefined) {
  const mock = mockFetch(route);
  render(
    <Providers>
      <Probe />
    </Providers>,
  );
  await screen.findByText(ME.email);
  return mock;
}

beforeEach(() => replace.mockClear());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("session in the browser", () => {
  it("restores the user from the session after a page refresh", async () => {
    await signedIn(() => undefined);
    cleanup();
    await signedIn(() => undefined);
  });

  it("has no timer that signs the user out", async () => {
    await signedIn(() => undefined);
    vi.useFakeTimers();
    await act(() => vi.advanceTimersByTimeAsync(3 * 60 * 60 * 1000));
    expect(auth.me?.email).toBe(ME.email);
  });

  it("keeps the user when a request gets 401 but the session is valid", async () => {
    const { calls } = await signedIn((url) => (url === "/api/x/" ? UNAUTHENTICATED : undefined));
    const before = calls.length;
    await act(async () => void (await api("/api/x/").catch(() => undefined)));
    await waitFor(() => expect(calls.slice(before).some((c) => c.url === "/api/auth/session/")).toBe(true));
    expect(auth.me?.email).toBe(ME.email);
  });

  it.each([403, 500, 503])("ignores a %i answer: it says nothing about the session", async (status) => {
    const { calls } = await signedIn((url) => (url === "/api/x/" ? { status, body: {} } : undefined));
    const before = calls.length;
    await act(async () => void (await api("/api/x/").catch(() => undefined)));
    expect(calls.length).toBe(before + 1);
    expect(auth.me?.email).toBe(ME.email);
  });

  it("signs out locally when the server confirms the session has ended, asking only once", async () => {
    let ended = false;
    const { calls } = await signedIn((url) => {
      if (url === "/api/x/") return UNAUTHENTICATED;
      return ended && url === "/api/auth/session/" ? SIGNED_OUT : undefined;
    });
    ended = true;
    const before = calls.length;
    await act(async () => void (await Promise.allSettled([api("/api/x/"), api("/api/x/"), api("/api/x/")])));
    await screen.findByText("signed out");
    expect(calls.slice(before).filter((c) => c.url === "/api/auth/session/")).toHaveLength(1);
  });

  it("keeps the user when the server is down while the session is checked", async () => {
    let down = false;
    await signedIn((url) => (down && url === "/api/auth/session/" ? DOWN : undefined));
    down = true;
    await act(() => auth.refresh());
    expect(auth.me?.email).toBe(ME.email);
    expect(auth.error).toBeNull();
  });

  it("ignores a late 'signed out' answer that was asked for before signing in", async () => {
    let answer!: (r: MockReply) => void;
    mockFetch((url) => {
      if (url === "/api/auth/session/") return new Promise<MockReply>((resolve) => (answer = resolve));
      if (url === "/api/auth/csrf/") return { body: {} };
      return url === "/api/auth/login/" ? { body: ME } : undefined;
    });
    render(
      <Providers>
        <Probe />
      </Providers>,
    );
    await act(async () => void (await auth.login("a@example.test", "x")));
    await act(async () => answer(SIGNED_OUT));
    await screen.findByText(ME.email);
  });
});

describe("explicit sign out", () => {
  it.each([
    ["ends the session", { status: 204 }],
    ["accepts a session that had already ended", UNAUTHENTICATED],
  ])("%s", async (_name, reply) => {
    await signedIn((url) => (url === "/api/auth/logout/" ? reply : undefined));
    await act(() => auth.logout());
    expect(auth.me).toBeNull();
  });

  it("does not pretend to be signed out when the server could not end the session", async () => {
    await signedIn((url) => (url === "/api/auth/logout/" ? DOWN : undefined));
    await act(async () => void (await expect(auth.logout()).rejects.toMatchObject({ status: 503 })));
    expect(auth.me?.email).toBe(ME.email);
  });

  it("the Sign out button explains a failure, then leaves once it works", async () => {
    let up = false;
    mockFetch((url) => (url === "/api/auth/logout/" ? (up ? { status: 204 } : DOWN) : undefined));
    render(
      <Providers>
        <AppShell>
          <p>page</p>
        </AppShell>
      </Providers>,
    );
    const button = await screen.findByRole("button", { name: "Sign out" });
    await act(async () => button.click());
    await screen.findByText(/still signed in/);
    expect(replace).not.toHaveBeenCalled();
    up = true;
    await act(async () => button.click());
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/login"));
  });
});
