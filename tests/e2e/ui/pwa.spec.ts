import { expect, test } from "@playwright/test";
import { DEMO } from "../support/api";
import { uiLoginToDashboard } from "./helpers";

/**
 * Installability and service-worker behaviour, checked against the running app.
 *
 * The manifest, icons and worker must be reachable while signed out, or the browser can never
 * offer the install prompt. Everything private (HTML navigations, /api/*) must stay out of the
 * cache so a shared device never serves one person's HR data to another.
 */

type ManifestIcon = { src: string; sizes: string; type?: string; purpose?: string };

async function controller(page: import("@playwright/test").Page) {
  await page.waitForFunction(() => Boolean(navigator.serviceWorker?.controller), undefined, { timeout: 30_000 });
}

test("manifest and icons are installable and reachable while signed out", async ({ playwright, baseURL }) => {
  const anon = await playwright.request.newContext({ baseURL });
  try {
    const response = await anon.get("/manifest.json");
    expect(response.status()).toBe(200);
    expect(response.headers()["content-type"]).toContain("json");
    const manifest = await response.json();

    expect(manifest.name).toBe("Nexvra HRMS");
    expect(manifest.short_name).toBeTruthy();
    expect(manifest.short_name.length).toBeLessThanOrEqual(12); // launcher labels truncate
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
    expect(manifest.display).toBe("standalone");
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/i);

    const icons: ManifestIcon[] = manifest.icons;
    const sizesFor = (purpose: string) =>
      icons.filter((icon) => (icon.purpose || "any").includes(purpose)).map((icon) => icon.sizes);
    // Chromium requires a 192 and a 512 icon; Android masks the "maskable" pair.
    expect(sizesFor("any")).toEqual(expect.arrayContaining(["192x192", "512x512"]));
    expect(sizesFor("maskable")).toEqual(expect.arrayContaining(["192x192", "512x512"]));

    for (const icon of icons) {
      const asset = await anon.get(icon.src);
      expect(asset.status(), icon.src).toBe(200);
      expect(asset.headers()["content-type"], icon.src).toContain("image/png");
      const png = await asset.body();
      // Real pixels: read the IHDR width/height rather than trusting the manifest.
      expect(`${png.readUInt32BE(16)}x${png.readUInt32BE(20)}`, icon.src).toBe(icon.sizes);
    }

    const worker = await anon.get("/sw.js");
    expect(worker.status()).toBe(200);
    expect(worker.headers()["content-type"]).toContain("javascript");
    const code = await worker.text();
    expect(code).toContain('self.addEventListener("fetch"');
    expect(code).toContain('self.addEventListener("push"');
    expect(code).toContain('self.addEventListener("notificationclick"');

    // The offline fallback is public too: it is what an offline navigation shows.
    const offline = await anon.get("/offline");
    expect(offline.status()).toBe(200);
  } finally {
    await anon.dispose();
  }
});

test("the worker controls the app but never caches pages or API data", async ({ page, context }) => {
  await uiLoginToDashboard(page, DEMO.employee);
  await controller(page);

  const registration = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.getRegistration();
    return reg ? { scope: reg.scope, active: reg.active?.state ?? null } : null;
  });
  expect(registration).not.toBeNull();
  expect(registration!.scope).toBe(new URL("/", page.url()).href);
  expect(registration!.active).toBe("activated");

  // Visit a couple of authenticated screens so the worker sees HTML and API traffic.
  await page.goto("/leave");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  const cache = await page.evaluate(async () => {
    const names = await caches.keys();
    const urls: string[] = [];
    for (const name of names) {
      const store = await caches.open(name);
      for (const request of await store.keys()) urls.push(request.url);
    }
    return {
      names,
      apiEntries: urls.filter((url) => new URL(url).pathname.startsWith("/api/")),
      pageCached: Boolean(await caches.match(window.location.href)),
      hasShell: urls.some((url) => new URL(url).pathname === "/offline"),
    };
  });
  expect(cache.apiEntries).toEqual([]); // no HR data in Cache Storage
  expect(cache.pageCached).toBe(false); // signed-in HTML is never stored
  expect(cache.hasShell).toBe(true); // the offline fallback is precached

  // Offline: a navigation falls back to the static page, and API calls fail instead of
  // being answered from a cache.
  await context.setOffline(true);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "You are offline" })).toBeVisible();
  const servedStaleData = await page.evaluate(async () => {
    try {
      const response = await fetch("/api/leaves/balances/mine/");
      return response.ok;
    } catch {
      return false;
    }
  });
  expect(servedStaleData).toBe(false);

  await context.setOffline(false);
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/^Good (morning|afternoon|evening), /);
});

test("the running session is never swapped out from under the user", async ({ page, context }) => {
  await uiLoginToDashboard(page, DEMO.employee);
  await controller(page);

  const code = await (await context.request.get("/sw.js")).text();
  // A worker that calls skipWaiting() while installing takes over instantly and can mix old
  // page code with new chunks. Ours only swaps on the explicit message the banner sends.
  expect(code.match(/skipWaiting/g)).toHaveLength(2); // the function definition and the message
  expect(code).toContain('if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();');

  const state = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.getRegistration();
    if (!reg) return null;
    await reg.update(); // the same build: nothing new to install
    return { installing: Boolean(reg.installing), waiting: Boolean(reg.waiting), active: reg.active?.state ?? null };
  });
  expect(state).toEqual({ installing: false, waiting: false, active: "activated" });
  await expect(page.getByTestId("sw-update-banner")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/^Good (morning|afternoon|evening), /);
});
