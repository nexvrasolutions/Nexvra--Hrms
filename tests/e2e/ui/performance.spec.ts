import { expect, test, type Page } from "@playwright/test";
import { DEMO, json, login } from "../support/api";
import { browserPost, expectToast, freshEmployee, hrSession } from "../support/people";
import { lastMonth, recordDays, withOfficeRules } from "../support/performance";
import { nav, uiLogin, uiLoginToDashboard } from "./helpers";

const isDark = (page: Page) => page.evaluate(() => document.documentElement.classList.contains("dark"));
const shot = (page: Page, name: string) => (process.env.SHOTS ? page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true }) : undefined);

test("Super Admin monitors, closes and exports a month; the employee sees only their own", async ({ browser }) => {
  test.setTimeout(240_000);
  const hr = await hrSession();
  const person = await freshEmployee(hr, { firstName: "Perf" });
  const other = await freshEmployee(hr);
  const { year, month, weekdays } = lastMonth();
  await withOfficeRules(hr, async () => {
    await recordDays(hr, person, weekdays);

    const admin = await browser.newPage();
    await uiLoginToDashboard(admin, DEMO.superAdmin);
    await nav(admin).getByRole("link", { name: "Performance" }).click();
    await expect(admin.getByRole("heading", { level: 1, name: "Employee performance" })).toBeVisible();
    await admin.getByRole("button", { name: "Previous month" }).click();
    await expect(admin.getByLabel("Year")).toHaveValue(String(year));
    await admin.getByLabel("Employee", { exact: true }).selectOption(String(person.id));
    const hours = `${weekdays.length * 9}h 00m`;
    await expect(admin.getByText(hours).first()).toBeVisible();
    await admin.getByLabel("Employee", { exact: true }).selectOption("");
    await expect(admin.getByRole("link", { name: person.fullName })).toBeVisible();
    await shot(admin, "dashboard");

    await admin.getByRole("tab", { name: "Monthly Employee Updates" }).click();
    await expect(admin.getByRole("button", { name: person.fullName })).toBeVisible();
    await admin.getByRole("button", { name: "Recalculate" }).click();
    await admin.getByRole("dialog").getByRole("button", { name: "Recalculate" }).click();
    await expectToast(admin, /report\(s\) recalculated/);
    const row = admin.getByRole("row", { name: new RegExp(person.fullName) });
    await expect(row.getByText("Punctual Employee")).toBeVisible();
    await expect(row.getByText("Final", { exact: true })).toBeVisible();
    await shot(admin, "monthly");
    for (const [kind, ext] of [["PDF", "pdf"], ["Excel", "xlsx"]]) {
      const download = admin.waitForEvent("download");
      await admin.getByRole("link", { name: `Export ${kind}` }).click();
      expect((await download).suggestedFilename()).toBe(`performance_${year}-${String(month).padStart(2, "0")}.${ext}`);
    }
    await admin.getByRole("button", { name: person.fullName }).click();
    await shot(admin, "report");
    const table = admin.getByRole("dialog").getByRole("table");
    await expect(table.getByRole("columnheader", { name: "Change" })).toBeVisible();
    expect(await table.evaluate((t) => t.scrollWidth - t.parentElement!.clientWidth)).toBeLessThanOrEqual(0);
    await admin.getByRole("link", { name: "Open monitoring sheet" }).click();
    await expect(admin.getByRole("heading", { level: 1, name: person.fullName })).toBeVisible();
    await expect(admin.getByText("9:00 AM").first()).toBeVisible();
    await shot(admin, "sheet");
    await admin.getByLabel("Open a date").fill(weekdays[0]);
    await expect(admin.getByRole("dialog").getByText("6:00 PM")).toBeVisible();
    await admin.getByRole("button", { name: "Close" }).click();
    await admin.goto("/performance");
    await admin.getByRole("tab", { name: "Badges and criteria" }).click();
    await expect(admin.getByTestId("badge-top-performer")).toBeVisible();
    await shot(admin, "badges");
    await admin.close();

    const page = await browser.newPage();
    await uiLoginToDashboard(page, person.email, person.password);
    await expect(nav(page).getByRole("link", { name: "Performance" })).toHaveCount(0);
    await page.goto("/profile");
    await expect(page.getByText(/^Punctual Employee · /)).toBeVisible();
    await page.getByRole("button", { name: "Previous month" }).click();
    await expect(page.getByRole("list", { name: /^Attendance in / }).getByText(/: Present$/)).toHaveCount(weekdays.length);
    await shot(page, "profile");
    await page.goto(`/performance/employees/${other.id}`);
    await expect(page.getByText("Not found")).toBeVisible();
    await page.goto("/performance");
    await expect(page.getByText("You don't have access to this")).toBeVisible();
    await page.goto(`/performance/employees/${person.id}?year=${year}&month=${month}`);
    await expect(page.getByText(hours).first()).toBeVisible();
    await page.getByRole("tab", { name: "Streak and badges" }).click();
    await shot(page, "sheet-badges");
    await page.close();
  });
});

test("each person's theme survives refresh and sign-in, and never reaches anyone else", async ({ page, browser }) => {
  test.setTimeout(180_000);
  await page.emulateMedia({ colorScheme: "light" });
  const hr = await hrSession();
  const one = await freshEmployee(hr);
  const two = await freshEmployee(hr);
  await uiLoginToDashboard(page, one.email, one.password);
  expect(await isDark(page)).toBe(false);

  await page.goto("/profile");
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/auth/preferences/") && r.ok());
  await page.getByRole("radio", { name: /^Dark/ }).check();
  await saved;
  expect(await isDark(page)).toBe(true);
  await shot(page, "profile-dark");
  for (const path of ["/attendance", "/tasks", "/leave", "/dashboard"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(await isDark(page), path).toBe(true);
  }

  // The next person on the same computer starts with their own theme.
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  await expect.poll(() => isDark(page)).toBe(false);
  await uiLogin(page, two.email, two.password);
  await expect(page).toHaveURL(/\/dashboard$/, { timeout: 30_000 });
  await page.goto("/profile");
  await expect(page.getByRole("radio", { name: /^System default/ })).toBeChecked();
  expect(await isDark(page)).toBe(false);
  await page.emulateMedia({ colorScheme: "dark" }); // System default follows the device at once.
  await expect.poll(() => isDark(page)).toBe(true);

  // The first person gets dark back on another device that prefers light.
  const elsewhere = await browser.newPage({ colorScheme: "light" });
  await uiLoginToDashboard(elsewhere, one.email, one.password);
  await expect.poll(() => isDark(elsewhere)).toBe(true);
  await elsewhere.close();
});

test("task time comes from start, pause, resume and completion, then the work is reviewed", async ({ page, context, browser }) => {
  test.setTimeout(180_000);
  const hr = await hrSession();
  const person = await freshEmployee(hr);
  const name = `Support ${person.username}`;
  const category = await json(await hr.post("/api/tasks/categories/", { name }), 201);
  const task = await json(
    await hr.post("/api/tasks/", { employee_code: person.employeeCode, title: "Timed work", category: category.id, complexity: "HIGH", requires_response: false }),
    201,
  );
  await uiLoginToDashboard(page, person.email, person.password);
  await page.goto(`/tasks?task=${task.id}`);
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Acknowledge & start" }).click();
  // Not checked in: work cannot be timed.
  await dialog.getByRole("button", { name: "Resume work" }).click();
  await expect(dialog.getByText(/Check in first/)).toBeVisible();
  expect((await browserPost(page, context, "/api/attendance/check-in/", {})).status()).toBe(201);
  await dialog.getByRole("button", { name: "Resume work" }).click();
  await expect(dialog.getByText("Timer running")).toBeVisible();
  await page.waitForTimeout(1500);
  await dialog.getByRole("button", { name: "Pause work" }).click();
  await expect(dialog.getByRole("definition").filter({ hasText: "< 1m" })).toBeVisible(); // the total
  await expect(dialog.getByRole("region", { name: "Work periods" })).toContainText("< 1m");
  await expect(dialog.getByText("Timer running")).toHaveCount(0);

  // Signing out of the app is not a check-out.
  const self = await login(person.email, person.password);
  await self.post("/api/auth/logout/");
  const today = await json(await (await login(person.email, person.password)).get("/api/attendance/today/"), 200);
  expect(today.record.check_out).toBeNull();

  await dialog.getByRole("button", { name: "Mark completed" }).click();
  await expect(dialog.getByRole("button", { name: "Pause work" })).toHaveCount(0);

  const hrPage = await browser.newPage();
  await uiLoginToDashboard(hrPage, DEMO.hr);
  await hrPage.goto(`/tasks?task=${task.id}`);
  await hrPage.getByRole("button", { name: "Approve quality" }).click();
  await expect(hrPage.getByText(/^Approved by /)).toBeVisible();
  await shot(hrPage, "task");
  await hrPage.close();
});

test("a colleague's task counts only after an independent review", async ({ browser }) => {
  test.setTimeout(180_000);
  const hr = await hrSession();
  const giver = await freshEmployee(hr, { firstName: "Giver" });
  const taker = await freshEmployee(hr, { firstName: "Taker" });
  const [a, b] = [await login(giver.email, giver.password), await login(taker.email, taker.password)];
  const swap = async (from: typeof a, to: typeof giver, by: typeof a) => {
    const task = await json(await from.post("/api/tasks/", { employee_id: to.id, title: `Favour for ${to.username}`, complexity: "HIGH" }), 201);
    await json(await by.post(`/api/tasks/${task.id}/complete/`, { message: "Done" }), 200);
    return task;
  };
  await swap(b, giver, a);
  const task = await swap(a, taker, b);
  const counted = async () => (await json(await b.get("/api/performance/me/"), 200)).figures;
  expect(await counted()).toMatchObject({ tasks_completed: 1, tasks_counted: 0, tasks_awaiting_validation: 1, completion_rate: null });
  expect((await a.post(`/api/tasks/${task.id}/review/`, { outcome: "APPROVED", complexity: "HIGH", note: "x" })).status()).toBe(403);

  const page = await browser.newPage();
  await uiLoginToDashboard(page, DEMO.hr);
  await page.goto("/tasks");
  await page.getByLabel("Status").selectOption({ label: "Waiting for my quality review" });
  await page.getByRole("button", { name: `Favour for ${taker.username}` }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText(/assigned tasks to each other: 1/)).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Approve quality" })).toBeDisabled();
  await dialog.getByLabel("Complexity").selectOption("LOW");
  await dialog.getByRole("button", { name: "Approve quality" }).click();
  await expect(dialog.getByText(/Explain the approval/).first()).toBeVisible();
  await dialog.getByLabel("Review note").scrollIntoViewIfNeeded();
  await shot(page, "validate");
  await dialog.getByLabel("Review note").fill("I checked the result");
  await dialog.getByRole("button", { name: "Approve quality" }).click();
  await expect(dialog.getByText(/^Approved by /)).toBeVisible();
  await page.close();
  expect(await counted()).toMatchObject({ tasks_counted: 1, tasks_awaiting_validation: 0, completion_rate: 100 });
});

test("an employee who leaves is signed out and cannot sign in again; the records stay", async ({ browser }) => {
  test.setTimeout(180_000);
  const hr = await hrSession();
  const person = await freshEmployee(hr);
  const context = await browser.newContext();
  const page = await context.newPage();
  await uiLoginToDashboard(page, person.email, person.password);
  const settings = await browser.newPage();
  await uiLoginToDashboard(settings, DEMO.superAdmin);
  await settings.goto("/settings");
  await expect(settings.getByLabel("Disable sign-in when an employee exits (recommended)")).toBeChecked();
  await settings.close();

  const today = new Date().toISOString().slice(0, 10);
  await json(await hr.patch(`/api/employees/${person.id}/`, { employment_status: "EXITED", exit_date: today }), 200);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login/);
  await uiLogin(page, person.email, person.password);
  await expect(page.getByRole("alert").first()).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
  const kept = await json(await hr.get(`/api/employees/${person.id}/`), 200);
  expect(kept).toMatchObject({ employment_status: "EXITED", is_active: false });
  await context.close();
});
