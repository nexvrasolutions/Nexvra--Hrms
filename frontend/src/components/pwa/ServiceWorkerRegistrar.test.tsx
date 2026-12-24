// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ServiceWorkerRegistrar } from "./ServiceWorkerRegistrar";

class FakeWorker extends EventTarget {
  state = "installing";
  posted: unknown[] = [];
  postMessage(message: unknown) {
    this.posted.push(message);
  }
}

interface FakeRegistration extends EventTarget {
  installing: FakeWorker | null;
  waiting: FakeWorker | null;
  update: () => Promise<void>;
}

function fakeServiceWorker(controller: unknown) {
  const registration = new EventTarget() as FakeRegistration;
  registration.installing = null;
  registration.waiting = null;
  registration.update = vi.fn(async () => undefined);
  const container = new EventTarget() as EventTarget & {
    controller: unknown;
    register: (url: string, options?: { scope?: string }) => Promise<FakeRegistration>;
  };
  container.controller = controller;
  container.register = vi.fn(async () => registration);
  Object.defineProperty(window.navigator, "serviceWorker", { configurable: true, value: container });
  return { registration, container };
}

beforeEach(() => {
  // Registration is production-only unless this flag is set (dev chunks are not content-hashed).
  vi.stubEnv("NEXT_PUBLIC_PWA_DEV", "1");
});
afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

/** jsdom marks `location.reload` as unforgeable, so the whole location object is swapped. */
function stubReload() {
  const original = Object.getOwnPropertyDescriptor(window, "location");
  const reload = vi.fn();
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { ...window.location, reload, href: "http://localhost/" },
  });
  afterEach(() => {
    if (original) Object.defineProperty(window, "location", original);
  });
  return reload;
}

describe("service worker registration", () => {
  it("registers the worker at the app scope", async () => {
    const { container } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() =>
      expect(container.register).toHaveBeenCalledWith("/sw.js", { scope: "/" }),
    );
  });

  it("does not prompt on the very first install (nothing is controlling the page yet)", async () => {
    const { registration, container } = fakeServiceWorker(null);
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(container.register).toHaveBeenCalled());

    const worker = new FakeWorker();
    act(() => {
      registration.installing = worker;
      registration.dispatchEvent(new Event("updatefound"));
      worker.state = "installed";
      worker.dispatchEvent(new Event("statechange"));
    });
    expect(screen.queryByTestId("sw-update-banner")).toBeNull();
  });

  it("offers a reload when a new version takes over from an active worker", async () => {
    const { registration, container } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(container.register).toHaveBeenCalled());

    const worker = new FakeWorker();
    act(() => {
      registration.installing = worker;
      registration.dispatchEvent(new Event("updatefound"));
      worker.state = "installed";
      worker.dispatchEvent(new Event("statechange"));
    });

    expect(screen.getByTestId("sw-update-banner")).toBeTruthy();

    // The page decides when to swap: the worker is told to skip waiting only on "Reload".
    vi.useFakeTimers();
    try {
      act(() => {
        fireEvent.click(screen.getByTestId("sw-update-reload"));
      });
      expect(worker.posted).toEqual([{ type: "SKIP_WAITING" }]);
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it("can be dismissed without forcing an update", async () => {
    const { registration, container } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(container.register).toHaveBeenCalled());

    const worker = new FakeWorker();
    act(() => {
      registration.installing = worker;
      registration.dispatchEvent(new Event("updatefound"));
      worker.state = "installed";
      worker.dispatchEvent(new Event("statechange"));
    });
    fireEvent.click(screen.getByTestId("sw-update-later"));
    expect(screen.queryByTestId("sw-update-banner")).toBeNull();
    expect(worker.posted).toEqual([]);
  });

  it("finds an update that was already waiting when the page loaded", async () => {
    const waiting = new FakeWorker();
    const { registration, container } = fakeServiceWorker({});
    registration.waiting = waiting;
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(screen.getByTestId("sw-update-banner")).toBeTruthy());
    expect(container.register).toHaveBeenCalled();
  });

  it("does not reload the page when the controller changes on its own", async () => {
    // The browser also fires controllerchange when a worker claims the page at first install or
    // when another tab triggers an update. Reloading there would throw away what the user is
    // doing, so the page only reloads after its own "Reload" click.
    const { container } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(container.register).toHaveBeenCalled());
    const reload = stubReload();

    act(() => {
      container.dispatchEvent(new Event("controllerchange"));
    });

    expect(reload).not.toHaveBeenCalled();
  });

  it("reloads once the worker the user asked for takes over", async () => {
    const { registration, container } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(container.register).toHaveBeenCalled());
    const worker = new FakeWorker();
    act(() => {
      registration.installing = worker;
      registration.dispatchEvent(new Event("updatefound"));
      worker.state = "installed";
      worker.dispatchEvent(new Event("statechange"));
    });
    const reload = stubReload();

    act(() => {
      fireEvent.click(screen.getByTestId("sw-update-reload"));
    });
    expect(reload).not.toHaveBeenCalled(); // still waiting for the new worker
    act(() => {
      container.dispatchEvent(new Event("controllerchange"));
    });

    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads anyway when the new worker never reports back", async () => {
    const { registration } = fakeServiceWorker({});
    render(<ServiceWorkerRegistrar />);
    await waitFor(() => expect(registration.update).not.toBeNull());
    const worker = new FakeWorker();
    act(() => {
      registration.installing = worker;
      registration.dispatchEvent(new Event("updatefound"));
      worker.state = "installed";
      worker.dispatchEvent(new Event("statechange"));
    });
    const reload = stubReload();

    vi.useFakeTimers();
    try {
      act(() => {
        fireEvent.click(screen.getByTestId("sw-update-reload"));
      });
      act(() => {
        vi.advanceTimersByTime(3000);
      });
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });
});
