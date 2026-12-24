"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { RefreshCw } from "@/components/ui/icons";
import { SERVICE_WORKER_URL } from "@/lib/pwa";

/** How often an open tab looks for a new deployment (and on every return to the tab). */
const UPDATE_CHECK_MS = 60 * 60 * 1000;
/** If the waiting worker does not take over quickly, reload anyway (it will activate on load). */
const RELOAD_FALLBACK_MS = 3000;

/**
 * Registers the service worker and handles updates without breaking the running page.
 *
 * A new worker is never activated behind the user's back: it waits, this component shows a
 * "new version" bar, and only the explicit reload swaps the worker. That way the page never
 * mixes old JavaScript chunks (which a new deployment no longer serves) with a new worker.
 *
 * Registration is skipped outside production so `next dev` is never served stale, unhashed
 * development chunks. Set NEXT_PUBLIC_PWA_DEV=1 to exercise the worker with `next dev`.
 */
export function ServiceWorkerRegistrar() {
  const [waiting, setWaiting] = useState<ServiceWorker | null>(null);
  const [reloading, setReloading] = useState(false);
  const reloadStarted = useRef(false);

  useEffect(() => {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
    const enabled = process.env.NODE_ENV === "production" || process.env.NEXT_PUBLIC_PWA_DEV === "1";
    if (!enabled) return;

    let registration: ServiceWorkerRegistration | null = null;
    let timer: number | undefined;

    const offerUpdate = (worker: ServiceWorker | null) => {
      // `controller` is null on the very first install: nothing to reload, the new worker just
      // takes control. Only an update over an existing worker needs the prompt.
      if (worker && navigator.serviceWorker.controller) setWaiting(worker);
    };

    const onControllerChange = () => {
      if (!reloadStarted.current) return;
      window.location.reload();
    };

    navigator.serviceWorker.addEventListener("controllerchange", onControllerChange);

    navigator.serviceWorker
      .register(SERVICE_WORKER_URL, { scope: "/" })
      .then((reg) => {
        registration = reg;
        offerUpdate(reg.waiting);
        reg.addEventListener("updatefound", () => {
          const installing = reg.installing;
          if (!installing) return;
          installing.addEventListener("statechange", () => {
            if (installing.state === "installed") offerUpdate(installing);
          });
        });
        timer = window.setInterval(() => {
          void reg.update().catch(() => undefined);
        }, UPDATE_CHECK_MS);
      })
      .catch(() => {
        // A blocked or failed registration must never break the app; it simply runs online-only.
      });

    const onVisible = () => {
      if (document.visibilityState === "visible" && registration) {
        void registration.update().catch(() => undefined);
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      navigator.serviceWorker.removeEventListener("controllerchange", onControllerChange);
      document.removeEventListener("visibilitychange", onVisible);
      if (timer) window.clearInterval(timer);
    };
  }, []);

  function reload() {
    if (!waiting) return;
    setReloading(true);
    reloadStarted.current = true;
    waiting.postMessage({ type: "SKIP_WAITING" });
    // The new worker normally fires `controllerchange` and the page reloads at once.
    window.setTimeout(() => window.location.reload(), RELOAD_FALLBACK_MS);
  }

  if (!waiting) return null;

  return (
    <div
      role="status"
      data-testid="sw-update-banner"
      className="fixed inset-x-0 bottom-4 z-50 mx-auto flex w-[min(30rem,calc(100vw-2rem))] items-center gap-space-sm rounded-xl border border-surface-container-high bg-surface-container-highest px-space-md py-space-sm"
    >
      <RefreshCw className="h-4 w-4 shrink-0 text-primary-fixed" />
      <p className="flex-1 text-body-sm text-on-surface">A new version of Nexvra HRMS is available.</p>
      <Button size="sm" onClick={reload} loading={reloading} data-testid="sw-update-reload">
        Reload
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setWaiting(null)} data-testid="sw-update-later">
        Later
      </Button>
    </div>
  );
}
