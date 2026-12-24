import { describe, expect, it } from "vitest";
import { currentSubscription, pushAvailability, urlBase64ToUint8Array } from "./push";

describe("web push helpers", () => {
  it("decodes a base64url VAPID key into the raw bytes the Push API expects", () => {
    // "hello" in base64url is aGVsbG8 (no padding, no + or /).
    expect(Array.from(urlBase64ToUint8Array("aGVsbG8"))).toEqual([104, 101, 108, 108, 111]);
  });

  it("decodes base64url characters that differ from standard base64", () => {
    // 0xFB 0xFF encodes as "-_8" in base64url and "+/8=" in base64.
    expect(Array.from(urlBase64ToUint8Array("-_8"))).toEqual([251, 255]);
  });

  it("requires a secure context", () => {
    expect(pushAvailability({ serviceWorker: {}, PushManager: {}, isSecureContext: false })).toBe("insecure");
  });

  it("requires the Push API", () => {
    expect(pushAvailability({ serviceWorker: {}, isSecureContext: true })).toBe("unsupported");
    expect(pushAvailability({ PushManager: {}, isSecureContext: true })).toBe("unsupported");
  });

  it("reports a denied permission instead of offering the button", () => {
    const availability = pushAvailability({
      serviceWorker: {},
      PushManager: {},
      isSecureContext: true,
      Notification: { permission: "denied" },
    });
    expect(availability).toBe("permission-denied");
  });

  it("reports no subscription when the browser has no service worker", async () => {
    expect(await currentSubscription()).toBeNull();
  });

  it("is supported with a secure context, a worker and the Push API", () => {
    const availability = pushAvailability({
      serviceWorker: {},
      PushManager: {},
      isSecureContext: true,
      Notification: { permission: "default" },
    });
    expect(availability).toBe("supported");
  });
});
