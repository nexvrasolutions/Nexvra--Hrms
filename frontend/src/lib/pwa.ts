/**
 * Progressive Web App helpers.
 *
 * Kept free of React and of module-level browser access so the rules can be unit tested in Node
 * (see pwa.test.ts). Components in components/pwa/ use them.
 */

export const SERVICE_WORKER_URL = "/sw.js";
/** Storage key + snooze window for the install hint ("Not now" hides it for 30 days). */
export const INSTALL_HINT_KEY = "nexvra.pwa.install-hint.v1";
export const INSTALL_SNOOZE_MS = 30 * 24 * 60 * 60 * 1000;

/** Chromium-only event; not in the DOM typings yet. */
export interface BeforeInstallPromptEvent extends Event {
  readonly platforms?: string[];
  prompt: () => Promise<void>;
  readonly userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform?: string }>;
}

type StorageLike = Pick<Storage, "getItem" | "setItem"> | null | undefined;

/** Already launched from the home screen / installed window? */
export function isStandalone(): boolean {
  if (typeof window === "undefined") return false;
  const byMedia = typeof window.matchMedia === "function" && window.matchMedia("(display-mode: standalone)").matches;
  const byIos = (window.navigator as Navigator & { standalone?: boolean }).standalone === true;
  return Boolean(byMedia || byIos);
}

export function isIos(userAgent: string): boolean {
  if (/iPad|iPhone|iPod/.test(userAgent)) return true;
  // iPadOS 13+ reports a desktop Safari user agent.
  return /Macintosh/.test(userAgent) && /Mobile/.test(userAgent);
}

/** Only Safari on iOS can add to the home screen; Chrome/Edge/Firefox on iOS cannot. */
export function isIosSafari(userAgent: string): boolean {
  return isIos(userAgent) && !/CriOS|FxiOS|EdgiOS|OPiOS|OPT\//.test(userAgent);
}

/** Web Push is unavailable on iOS before 16.4 and on any browser without PushManager. */
export function pushSupported(): boolean {
  if (typeof window === "undefined") return false;
  return (
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    typeof window.Notification === "function" &&
    typeof window.isSecureContext === "boolean" &&
    window.isSecureContext
  );
}

export function readSnooze(storage: StorageLike, key = INSTALL_HINT_KEY): number {
  try {
    const raw = storage?.getItem(key);
    const value = raw ? Number(raw) : 0;
    return Number.isFinite(value) && value > 0 ? value : 0;
  } catch {
    return 0;
  }
}

export function snoozeInstallHint(storage: StorageLike, now = Date.now(), key = INSTALL_HINT_KEY): void {
  try {
    storage?.setItem(key, String(now));
  } catch {
    // Storage blocked (private mode): the hint simply shows again next time.
  }
}

export function clearSnooze(storage: StorageLike, key = INSTALL_HINT_KEY): void {
  try {
    storage?.setItem(key, "0");
  } catch {
    // ignore
  }
}

/** True while the user has asked not to be shown the install hint again. */
export function installHintSnoozed(
  storage: StorageLike,
  now = Date.now(),
  key = INSTALL_HINT_KEY,
  windowMs = INSTALL_SNOOZE_MS,
): boolean {
  const at = readSnooze(storage, key);
  return at > 0 && now - at < windowMs;
}

/** Should the iOS "Add to Home Screen" instructions be offered? */
export function shouldShowIosHint(userAgent: string, standalone: boolean, snoozed: boolean): boolean {
  return !standalone && !snoozed && isIosSafari(userAgent);
}
