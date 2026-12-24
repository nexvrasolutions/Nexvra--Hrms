"use client";

import { Download, Home, X } from "@/components/ui/icons";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import {
  INSTALL_HINT_KEY,
  installHintSnoozed,
  isStandalone,
  shouldShowIosHint,
  snoozeInstallHint,
  type BeforeInstallPromptEvent,
} from "@/lib/pwa";

/**
 * Install affordance for the PWA.
 *
 * - Chromium/Edge/Android: uses the browser's `beforeinstallprompt` event and its native prompt.
 * - iOS Safari: browsers there never fire that event, so the standard Share → "Add to Home
 *   Screen" steps are shown instead.
 * - Hidden when the app is already running standalone, or after "Not now" (30 days).
 *
 * Placement: bottom-left, because toasts occupy the bottom-right corner (components/ui/Overlay).
 */
export function InstallPrompt() {
  const [deferred, setDeferred] = useState<BeforeInstallPromptEvent | null>(null);
  const [iosHint, setIosHint] = useState(false);
  const [hidden, setHidden] = useState(true);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (isStandalone()) return;

    let snoozed = false;
    try {
      snoozed = installHintSnoozed(window.localStorage);
    } catch {
      snoozed = false;
    }
    if (snoozed) return;

    const onBeforeInstall = (event: Event) => {
      // Suppress the browser's mini-infobar so the app can offer its own, dismissible control.
      event.preventDefault();
      setDeferred(event as BeforeInstallPromptEvent);
      setHidden(false);
    };
    const onInstalled = () => {
      setDeferred(null);
      setHidden(true);
    };

    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onInstalled);

    if (shouldShowIosHint(window.navigator.userAgent, false, false)) {
      setIosHint(true);
      setHidden(false);
    }

    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  function dismiss() {
    try {
      snoozeInstallHint(window.localStorage, Date.now(), INSTALL_HINT_KEY);
    } catch {
      // Storage blocked: just hide for this page view.
    }
    setHidden(true);
  }

  async function install() {
    if (!deferred) return;
    try {
      await deferred.prompt();
      const choice = await deferred.userChoice;
      if (choice.outcome !== "accepted") dismiss();
    } catch {
      dismiss();
    } finally {
      setDeferred(null);
      setHidden(true);
    }
  }

  if (hidden || (!deferred && !iosHint)) return null;

  return (
    <aside
      aria-label="Install Nexvra HRMS"
      data-testid="install-prompt"
      className="fixed bottom-4 left-4 z-40 w-[min(22rem,calc(100vw-2rem))] rounded-xl border border-surface-container-high bg-surface-container-low p-space-md shadow-lg"
    >
      <div className="flex items-start gap-space-sm">
        <span className="mt-0.5 rounded-lg bg-primary-container/15 p-2 text-primary-fixed" aria-hidden="true">
          {iosHint ? <Home className="h-4 w-4" /> : <Download className="h-4 w-4" />}
        </span>
        <div className="min-w-0 flex-1 space-y-1">
          <p className="font-label-lg text-label-lg font-semibold text-primary">Install Nexvra HRMS</p>
          {iosHint ? (
            <ol className="list-inside list-decimal space-y-0.5 text-body-sm text-on-surface-variant">
              <li>Tap the Share button in Safari.</li>
              <li>Choose “Add to Home Screen”.</li>
              <li>Tap “Add” to finish.</li>
            </ol>
          ) : (
            <p className="text-body-sm text-on-surface-variant">
              Add the app to your device for faster access and offline support.
            </p>
          )}
          <div className="flex flex-wrap items-center gap-space-xs pt-1">
            {!iosHint && (
              <Button size="sm" onClick={() => void install()} data-testid="install-prompt-accept">
                Install
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={dismiss} data-testid="install-prompt-dismiss">
              {iosHint ? "Got it" : "Not now"}
            </Button>
          </div>
        </div>
        <button
          type="button"
          onClick={dismiss}
          aria-label="Dismiss install prompt"
          className="rounded p-1 text-on-surface-variant hover:text-on-surface"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    </aside>
  );
}
