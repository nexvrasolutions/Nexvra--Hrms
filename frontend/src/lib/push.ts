import { api } from "./api";

/** Server view of this user's push setup. Never contains endpoints or key material. */
export interface PushState {
  enabled: boolean;
  public_key: string;
  subscribed: number;
  push_enabled: boolean;
  muted_types: string[];
  muteable_types: string[];
  always_pushed: string[];
}

export type PushAvailability = "supported" | "unsupported" | "insecure" | "permission-denied";

/** VAPID keys travel as base64url; the Push API wants raw bytes. */
export function urlBase64ToUint8Array(base64: string): Uint8Array {
  const padding = "=".repeat((4 - (base64.length % 4)) % 4);
  const normalized = (base64 + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(normalized);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

/** Push needs a service worker, the Push API and a secure context (https or localhost). */
export function pushAvailability(scope: {
  serviceWorker?: unknown;
  PushManager?: unknown;
  Notification?: { permission: NotificationPermission };
  isSecureContext?: boolean;
}): PushAvailability {
  if (scope.isSecureContext === false) return "insecure";
  if (!scope.serviceWorker || !scope.PushManager) return "unsupported";
  if (scope.Notification?.permission === "denied") return "permission-denied";
  return "supported";
}

export function pushAvailabilityHere(): PushAvailability {
  if (typeof window === "undefined") return "unsupported";
  return pushAvailability({
    serviceWorker: "serviceWorker" in navigator,
    PushManager: "PushManager" in window,
    Notification: "Notification" in window ? window.Notification : undefined,
    isSecureContext: window.isSecureContext,
  });
}

/** The active worker, or null. `ready` never settles when nothing is registered (e.g. `next dev`,
 * where registration is skipped), so it is raced against a short timeout instead of hanging. */
async function registration(timeoutMs = 8000): Promise<ServiceWorkerRegistration | null> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return null;
  const timeout = new Promise<null>((resolve) => setTimeout(() => resolve(null), timeoutMs));
  return await Promise.race([navigator.serviceWorker.ready, timeout]);
}

export async function currentSubscription(): Promise<PushSubscription | null> {
  const reg = await registration();
  if (!reg) return null;
  return reg.pushManager.getSubscription();
}

/**
 * Ask for notification permission, subscribe this browser and register it with the server.
 * Returns the new server state. Throws with a readable message when the browser refuses.
 */
export async function enablePush(publicKey: string): Promise<PushState> {
  if (!publicKey) throw new Error("Browser push is not configured on this server.");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") throw new Error("Notifications are blocked for this site in your browser settings.");

  const reg = await registration();
  if (!reg) {
    throw new Error("The app is still installing its offline support. Reload the page and try again.");
  }

  const existing = await reg.pushManager.getSubscription();
  const subscription =
    existing ??
    (await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(publicKey) as BufferSource,
    }));

  const json = subscription.toJSON() as { endpoint?: string; keys?: { p256dh?: string; auth?: string } };
  return api<PushState>("/api/notifications/push/subscribe/", {
    method: "POST",
    body: { endpoint: json.endpoint, keys: { p256dh: json.keys?.p256dh, auth: json.keys?.auth } },
  });
}

/** Stop push on this device (the browser subscription is dropped too). */
export async function disablePush(): Promise<PushState> {
  const subscription = await currentSubscription();
  const endpoint = subscription?.endpoint;
  if (subscription) await subscription.unsubscribe();
  return api<PushState>("/api/notifications/push/unsubscribe/", { method: "POST", body: { endpoint } });
}
