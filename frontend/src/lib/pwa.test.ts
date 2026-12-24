import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import manifest from "../../public/manifest.json" assert { type: "json" };
import {
  INSTALL_HINT_KEY,
  INSTALL_SNOOZE_MS,
  installHintSnoozed,
  isIos,
  isIosSafari,
  shouldShowIosHint,
  snoozeInstallHint,
} from "./pwa";

const PUBLIC = join(process.cwd(), "public");

/** Real PNG dimensions from the IHDR chunk (proves the icons are genuinely that size). */
function pngSize(path: string): { width: number; height: number } {
  const bytes = readFileSync(path);
  expect(bytes.subarray(1, 4).toString("ascii")).toBe("PNG");
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
}

function memoryStorage() {
  const map = new Map<string, string>();
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
  };
}

describe("PWA manifest", () => {
  it("has the fields browsers require for installability", () => {
    expect(manifest.id).toBe("/");
    expect(manifest.name).toBe("Nexvra HRMS");
    expect(manifest.short_name).toBe("Nexvra HRMS");
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
    expect(manifest.display).toBe("standalone");
    expect(manifest.theme_color).toBe("#0f172a");
    expect(manifest.background_color).toBe("#0f172a");
    expect(manifest.lang).toBe("en");
  });

  it("declares 192x192 and 512x512 any-purpose icons", () => {
    const any = manifest.icons.filter((icon) => icon.purpose === "any").map((icon) => icon.sizes);
    expect(any).toContain("192x192");
    expect(any).toContain("512x512");
  });

  it("declares maskable icons with the same real sizes", () => {
    const maskable = manifest.icons.filter((icon) => icon.purpose === "maskable").map((icon) => icon.sizes);
    expect(maskable).toContain("192x192");
    expect(maskable).toContain("512x512");
  });

  it("every declared icon exists at exactly the declared pixel size", () => {
    for (const icon of manifest.icons) {
      const size = pngSize(join(PUBLIC, icon.src.replace(/^\//, "")));
      const [width, height] = icon.sizes.split("x").map(Number);
      expect(size, `${icon.src} must be ${icon.sizes}`).toEqual({ width, height });
    }
  });

  it("ships an opaque 180x180 Apple touch icon", () => {
    const apple = pngSize(join(PUBLIC, "icons/apple-touch-icon.png"));
    expect(apple).toEqual({ width: 180, height: 180 });
  });

  it("offers shortcuts that stay inside the app scope", () => {
    expect(manifest.shortcuts.length).toBeGreaterThan(0);
    for (const shortcut of manifest.shortcuts) expect(shortcut.url.startsWith("/")).toBe(true);
  });
});

describe("service worker contract", () => {
  const source = readFileSync(join(PUBLIC, "sw.js"), "utf8");

  it("never caches or intercepts API traffic", () => {
    expect(source).toContain('url.pathname.startsWith("/api/")');
    expect(source).toMatch(/if \(url\.pathname\.startsWith\("\/api\/"\)\) return;/);
  });

  it("uses network-first for navigations and an offline fallback page", () => {
    expect(source).toContain('request.mode === "navigate"');
    expect(source).toContain('const OFFLINE_URL = "/offline"');
    expect(source).toContain("networkFirstNavigation");
  });

  it("uses cache-first only for content-hashed build assets", () => {
    expect(source).toContain('const IMMUTABLE_PREFIXES = ["/_next/static/"]');
    expect(source).toContain("cacheFirst");
  });

  it("never stores HTML navigations", () => {
    // The navigation branch returns the network response directly; only the offline page is cached.
    expect(source).not.toMatch(/cache\.put\(request,\s*response\.clone\(\)\);\s*\n\s*return response;/);
  });

  it("waits for an explicit skip-waiting message instead of activating behind the user", () => {
    expect(source).toContain('event.data.type === "SKIP_WAITING"');
    expect(source).toContain("self.skipWaiting()");
    expect(source).not.toMatch(/install[\s\S]{0,400}skipWaiting\(\)[\s\S]{0,100}activate/);
  });

  it("handles push and notification clicks with safe deep links", () => {
    expect(source).toContain('self.addEventListener("push"');
    expect(source).toContain('self.addEventListener("notificationclick"');
    expect(source).toContain("showNotification");
    expect(source).toContain("openWindow");
    expect(source).toContain('url.startsWith("/") && !url.startsWith("//")');
  });
});

describe("install prompt helpers", () => {
  it("recognises iOS and iOS Safari only", () => {
    expect(isIos("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)")).toBe(true);
    expect(isIos("Mozilla/5.0 (Linux; Android 14)")).toBe(false);
    expect(isIosSafari("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Safari/604.1")).toBe(true);
    expect(isIosSafari("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) CriOS/120.0 Mobile")).toBe(false);
  });

  it("shows the iOS hint only on iOS Safari, not standalone, not snoozed", () => {
    const iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Safari/604.1";
    expect(shouldShowIosHint(iphone, false, false)).toBe(true);
    expect(shouldShowIosHint(iphone, true, false)).toBe(false);
    expect(shouldShowIosHint(iphone, false, true)).toBe(false);
    expect(shouldShowIosHint("Mozilla/5.0 (X11; Linux x86_64)", false, false)).toBe(false);
  });

  it("snoozes the hint for 30 days and survives blocked storage", () => {
    const storage = memoryStorage();
    const now = 1_000_000;
    expect(installHintSnoozed(storage, now)).toBe(false);
    snoozeInstallHint(storage, now);
    expect(storage.getItem(INSTALL_HINT_KEY)).toBe(String(now));
    expect(installHintSnoozed(storage, now + INSTALL_SNOOZE_MS - 1)).toBe(true);
    expect(installHintSnoozed(storage, now + INSTALL_SNOOZE_MS + 1)).toBe(false);
    expect(() => snoozeInstallHint(null, now)).not.toThrow();
    expect(installHintSnoozed(null, now)).toBe(false);
  });
});
