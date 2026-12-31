import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { DEMO, PASSWORD, json } from "../support/api";
import { browserPost, freshEmployee, hrSession, type FreshPerson } from "../support/people";
import { uiLoginToDashboard } from "./helpers";

const cookie = async (context: BrowserContext, name: string) => (await context.cookies()).find((c) => c.name === name);

async function signInRemembered(page: Page, person: FreshPerson) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(person.email);
  await page.getByRole("textbox", { name: /^Password/ }).fill(person.password);
  await page.getByLabel("Remember this device").check();
  await expect(page.getByText("Only do this on your own device.")).toBeVisible();
  await page.screenshot({ path: "test-results/login-remember.png" });
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
}

test.describe.serial("remembered devices", () => {
  let person: FreshPerson;

  test.beforeAll(async () => {
    const hr = await hrSession();
    person = await freshEmployee(hr);
    await hr.dispose();
  });

  test("a browser restart after the session has ended does not ask for the password", async ({ browser }) => {
    const first = await browser.newContext();
    const page = await first.newPage();
    await signInRemembered(page, person);
    const device = await cookie(first, "nexvra_device");
    expect(device).toMatchObject({ httpOnly: true, sameSite: "Lax" });
    expect(device!.expires - Date.now() / 1000).toBeGreaterThan(80 * 24 * 60 * 60);
    // JavaScript sees neither cookie, and nothing is kept in browser storage.
    const visible = await page.evaluate(() => document.cookie + JSON.stringify({ ...localStorage, ...sessionStorage }));
    expect(visible).not.toContain("nexvra_device");
    expect(visible).not.toContain("nexvra_session");
    expect(visible).not.toContain(device!.value.split(".")[1]);
    await first.close();

    // A new browser that only has the remembered cookie (the session is gone).
    const second = await browser.newContext();
    await second.addCookies([device!]);
    const reopened = await second.newPage();
    await reopened.goto("/tasks");
    await expect(reopened.getByRole("heading", { level: 1, name: "Tasks" })).toBeVisible({ timeout: 30_000 });
    const renewed = await cookie(second, "nexvra_device");
    expect(renewed!.value).not.toBe(device!.value);

    // Sign out ends it for good, also for a copy of the cookie.
    await reopened.getByRole("button", { name: "Sign out" }).click();
    await expect(reopened).toHaveURL(/\/login/);
    expect(await cookie(second, "nexvra_device")).toBeUndefined();
    await second.addCookies([renewed!]);
    await reopened.goto("/dashboard");
    await expect(reopened).toHaveURL(/\/login/, { timeout: 30_000 });
    await second.close();
  });

  test("another device is signed out from the profile page", async ({ browser }) => {
    const [laptop, phone] = [await browser.newContext(), await browser.newContext()];
    const [here, there] = [await laptop.newPage(), await phone.newPage()];
    await signInRemembered(there, person);
    await signInRemembered(here, person);
    await here.goto("/profile");
    // The sign-in that prepared this person is listed too, but it was not remembered.
    const remembered = here.getByTestId("login-device").filter({ hasText: "Remembered" });
    await expect(remembered).toHaveCount(2, { timeout: 20_000 });
    await remembered.first().scrollIntoViewIfNeeded();
    await here.screenshot({ path: "test-results/devices.png", fullPage: true });
    await remembered.filter({ hasNotText: "This device" }).getByRole("button").click();
    await expect(remembered).toHaveCount(1);
    await expect(remembered).toContainText("This device");
    await there.goto("/tasks");
    await expect(there).toHaveURL(/\/login/, { timeout: 30_000 });
    await expect(here.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
    await laptop.close();
    await phone.close();
  });

  test("an administrator confirms the password, then suspends the account: signed out at once", async ({ browser }) => {
    test.setTimeout(120_000);
    const [userContext, adminContext] = [await browser.newContext(), await browser.newContext()];
    const [user, admin] = [await userContext.newPage(), await adminContext.newPage()];
    await signInRemembered(user, person);
    // An administrator whose session was opened by the remembered cookie, not by a password.
    await uiLoginToDashboard(admin, DEMO.superAdmin);
    await admin.context().clearCookies();
    await admin.goto("/login");
    await admin.getByLabel("Email").fill(DEMO.superAdmin);
    await admin.getByRole("textbox", { name: /^Password/ }).fill(PASSWORD);
    await admin.getByLabel("Remember this device").check();
    await admin.getByRole("button", { name: "Sign in" }).click();
    await expect(admin).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
    await adminContext.clearCookies({ name: "nexvra_session" });

    await admin.goto("/admin/users");
    await admin.getByLabel("Search name, email or username").fill(person.email);
    await admin.getByRole("button", { name: `Devices of ${person.email}` }).click();
    await expect(admin.getByRole("dialog").getByTestId("login-device").first()).toBeVisible();
    await admin.getByRole("dialog").getByRole("button", { name: "Close" }).click();

    await admin.getByRole("button", { name: `Edit ${person.email}` }).click();
    await admin.getByLabel("Account active").uncheck();
    await admin.getByRole("button", { name: "Save", exact: true }).click();
    const confirm = admin.getByRole("dialog", { name: "Confirm your password" });
    await confirm.getByLabel(/Your password/).fill("wrong");
    await confirm.getByRole("button", { name: "Confirm" }).click();
    await expect(confirm).toContainText("The password is incorrect.");
    await admin.screenshot({ path: "test-results/reauth.png" });
    await confirm.getByLabel(/Your password/).fill(PASSWORD);
    await confirm.getByRole("button", { name: "Confirm" }).click();
    await expect(admin.getByText("User updated.")).toBeVisible({ timeout: 20_000 });

    await user.goto("/dashboard");
    await expect(user).toHaveURL(/\/login/, { timeout: 30_000 });
    expect((await browserPost(user, userContext, "/api/auth/login/", { email: person.email, password: person.password })).status()).toBe(400);
    await json(await admin.request.get("/api/auth/me/"), 200);
    await userContext.close();
    await adminContext.close();
  });
});
