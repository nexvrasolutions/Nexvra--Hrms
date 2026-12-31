import { expect, test } from "@playwright/test";
import { DEMO } from "../support/api";
import { uiLoginToDashboard } from "./helpers";

/**
 * Login persistence in a real browser. The page clock is moved forward, so any client-side
 * logout timer would fire; server-side expiry is covered by accounts/tests/test_session_persistence.py.
 */
for (const [role, email] of Object.entries({ "Super Admin": DEMO.superAdmin, HR: DEMO.hr, Employee: DEMO.employee })) {
  test(`${role} stays signed in past 30 minutes and a refresh, until signing out`, async ({ page, context }) => {
    await page.clock.install();
    await uiLoginToDashboard(page, email);

    const cookie = (await context.cookies()).find((c) => c.name === "nexvra_session");
    expect(cookie?.httpOnly).toBe(true);
    expect(cookie!.expires - Date.now() / 1000).toBeGreaterThan(8 * 60 * 60);

    for (let i = 0; i < 3; i++) {
      await page.clock.fastForward("31:00");
      await expect(page).toHaveURL(/\/dashboard$/);
    }
    await page.getByRole("link", { name: /^Notifications/ }).first().click();
    await expect(page).toHaveURL(/\/notifications$/);
    await page.reload();
    await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
    await expect(page).toHaveURL(/\/notifications$/);

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login/);
    // The old cookie no longer opens anything.
    await context.addCookies([cookie!]);
    expect((await page.request.get("/api/auth/me/")).status()).toBe(401);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login/);
  });
}
