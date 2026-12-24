import { expect, test } from "@playwright/test";
import { DEMO } from "../support/api";
import { uiLoginToDashboard } from "./helpers";

/**
 * Browser push, end to end in a real browser: the service worker receives a push message from
 * the push service and turns it into a system notification.
 *
 * Chromium's own push service is not reachable from CI, so the message is delivered through the
 * DevTools protocol - the same path a real push takes into the worker. Everything after that
 * (payload parsing, sanitising, showNotification, deep link) is our production code.
 *
 * The notification API is missing from the stripped-down headless shell, so this file runs in the
 * full Chromium build.
 */

test.use({ channel: "chromium" });

type Shown = { title: string; body: string; tag: string; url: string };

test("a push message becomes a notification with a safe deep link", async ({ page, context, baseURL }) => {
  await context.grantPermissions(["notifications"], { origin: baseURL! });
  await uiLoginToDashboard(page, DEMO.employee);
  await page.waitForFunction(() => Boolean(navigator.serviceWorker?.controller), undefined, { timeout: 30_000 });

  const cdp = await context.newCDPSession(page);
  const registrationId = await new Promise<string>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("the service worker was never registered")), 20_000);
    cdp.on("ServiceWorker.workerRegistrationUpdated", (event: { registrations: { scopeURL: string; registrationId: string }[] }) => {
      const registration = event.registrations.find((row) => row.scopeURL === `${baseURL}/`);
      if (registration) {
        clearTimeout(timer);
        resolve(registration.registrationId);
      }
    });
    void cdp.send("ServiceWorker.enable");
  });

  const deliver = async (data: string) => {
    await cdp.send("ServiceWorker.deliverPushMessage", { origin: baseURL!, registrationId, data });
    return expect
      .poll(
        () =>
          page.evaluate(async () => {
            const registration = await navigator.serviceWorker.getRegistration();
            const shown = (await registration!.getNotifications()) as Notification[];
            return shown.map((notification) => ({
              title: notification.title,
              body: notification.body,
              tag: notification.tag,
              url: (notification.data as { url?: string })?.url ?? "",
            }));
          }),
        { timeout: 15_000 },
      )
      .not.toEqual([]);
  };

  const notifications = () =>
    page.evaluate(async () => {
      const registration = await navigator.serviceWorker.getRegistration();
      const shown = (await registration!.getNotifications()) as Notification[];
      return shown.map<Shown>((notification) => ({
        title: notification.title,
        body: notification.body,
        tag: notification.tag,
        url: (notification.data as { url?: string })?.url ?? "",
      }));
    });

  await deliver(
    JSON.stringify({ title: "Task assigned", body: "Priya asked you to review the payroll export.", url: "/tasks?task=42", tag: "task-42" }),
  );
  expect(await notifications()).toEqual([
    { title: "Task assigned", body: "Priya asked you to review the payroll export.", url: "/tasks?task=42", tag: "task-42" },
  ]);

  // A hostile payload cannot inject a script URL or flood the notification centre.
  await page.evaluate(async () => {
    const registration = await navigator.serviceWorker.getRegistration();
    for (const notification of await registration!.getNotifications()) notification.close();
  });
  await deliver(
    JSON.stringify({ title: "T".repeat(500), body: "B".repeat(5000), url: "javascript:alert(1)", tag: "x".repeat(200) }),
  );
  const [hostile] = await notifications();
  expect(hostile.url).toBe("/notifications");
  expect(hostile.title).toHaveLength(120);
  expect(hostile.body).toHaveLength(300);
  expect(hostile.tag).toHaveLength(64);

  // Unreadable payloads fall back to the app defaults instead of throwing inside the worker.
  await page.evaluate(async () => {
    const registration = await navigator.serviceWorker.getRegistration();
    for (const notification of await registration!.getNotifications()) notification.close();
  });
  await deliver("not json at all");
  const [fallback] = await notifications();
  expect(fallback.title).toBe("Nexvra HRMS");
  expect(fallback.url).toBe("/notifications");
});

test("with permission granted the settings card offers to turn push on", async ({ page, context, baseURL }) => {
  await context.grantPermissions(["notifications"], { origin: baseURL! });
  await uiLoginToDashboard(page, DEMO.employee);
  await page.goto("/notifications");

  await expect(page.getByText("Browser notifications")).toBeVisible();
  await expect(page.getByRole("button", { name: "Turn on for this device" })).toBeVisible();
  await expect(page.getByText(/Notifications are blocked for this site/i)).toHaveCount(0);
  await expect(page.getByText(/Browser push is not configured on this server yet/i)).toHaveCount(0);
});
