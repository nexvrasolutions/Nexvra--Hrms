import { expect, test, type Page } from "@playwright/test";
import { DEMO } from "../support/api";
import { nav, uiLoginToDashboard } from "./helpers";

const STAMP = Date.now().toString(36);

async function openTaskRequests(page: Page) {
  await page.goto("/tasks?tab=requests");
  await expect(page.getByRole("heading", { name: "Tasks", level: 1 })).toBeVisible({ timeout: 30_000 });
}

test("an employee requests a task, the manager approves it, the colleague receives it", async ({ browser }) => {
  test.setTimeout(180_000);
  const title = `UI peer task ${STAMP}`;

  // --- the requester -------------------------------------------------------------------
  const requesterContext = await browser.newContext();
  const requester = await requesterContext.newPage();
  await uiLoginToDashboard(requester, DEMO.employee);
  await openTaskRequests(requester);

  await requester.getByRole("button", { name: "Request a task" }).click();
  const dialog = requester.getByRole("dialog");
  await expect(dialog.getByText(/Only colleagues in your own department/i)).toBeVisible();

  await dialog.getByRole("combobox", { name: "Colleague" }).fill("Employee Two");
  await dialog.getByTestId("employee-search-option").first().click();
  await expect(dialog.getByTestId("request-colleague")).toContainText("DEMO-005");

  await dialog.getByLabel(/^Title/).fill(title);
  await dialog.getByRole("button", { name: "Send request" }).click();

  // Creating a request switches the panel to "Sent", where it waits for the manager.
  const ownRow = requester.getByTestId("task-request-row").filter({ hasText: title });
  await expect(ownRow).toBeVisible({ timeout: 20_000 });
  await expect(ownRow).toContainText("Pending");

  // --- the manager ---------------------------------------------------------------------
  const managerContext = await browser.newContext();
  const manager = await managerContext.newPage();
  await uiLoginToDashboard(manager, DEMO.manager);
  await openTaskRequests(manager);

  const row = manager.getByTestId("task-request-row").filter({ hasText: title });
  await expect(row).toBeVisible({ timeout: 20_000 });
  await row.getByRole("button", { name: "Approve" }).click();
  await expect(manager.getByText(/Approved\. The task is now assigned to/i)).toBeVisible({ timeout: 20_000 });

  // --- the colleague receives the task -------------------------------------------------
  const colleagueContext = await browser.newContext();
  const colleague = await colleagueContext.newPage();
  await uiLoginToDashboard(colleague, DEMO.employee2);
  await colleague.goto("/tasks");
  await expect(colleague.getByText(title)).toBeVisible({ timeout: 30_000 });

  await requesterContext.close();
  await managerContext.close();
  await colleagueContext.close();
});

test("a manager must give a reason to reject", async ({ browser }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext();
  const page = await context.newPage();

  await uiLoginToDashboard(page, DEMO.manager);
  await openTaskRequests(page);

  const row = page.getByTestId("task-request-row").first();
  if (await row.count()) {
    await row.getByRole("button", { name: "Reject" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("button", { name: "Reject request" })).toBeDisabled();
    await dialog.getByLabel(/Reason/).fill("Not this sprint.");
    await expect(dialog.getByRole("button", { name: "Reject request" })).toBeEnabled();
  }

  await context.close();
});

test("the colleague search only offers people from the requester's department", async ({ browser }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext();
  const page = await context.newPage();

  // DEMO-004 sits in Engineering; DEMO-006 (Outsider) sits in HR.
  await uiLoginToDashboard(page, DEMO.employee);
  await openTaskRequests(page);
  await page.getByRole("button", { name: "Request a task" }).click();
  const dialog = page.getByRole("dialog");
  const search = dialog.getByRole("combobox", { name: "Colleague" });
  const results = dialog.getByTestId("employee-search-results");

  await search.fill("Outsider");
  await expect(results).toContainText("No colleagues found in your department.");
  await expect(dialog.getByTestId("employee-search-option")).toHaveCount(0);

  await search.fill("Employee Two");
  const option = dialog.getByTestId("employee-search-option").first();
  await expect(option).toContainText("DEMO-005");
  await option.click();
  await expect(dialog.getByTestId("request-colleague")).toContainText("Employee Two");

  await context.close();
});

test("the notifications page explains the push settings", async ({ browser }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext();
  const page = await context.newPage();

  await uiLoginToDashboard(page, DEMO.employee);
  await nav(page).getByRole("link", { name: "Notifications" }).click();
  await expect(page.getByRole("heading", { name: "Notifications", level: 1 })).toBeVisible({ timeout: 30_000 });
  const card = page.getByText("Browser notifications");
  await expect(card).toBeVisible();
  // Whatever this browser supports, the card must render a state - never the failure fallback.
  await expect(page.getByText(/Push settings are unavailable right now/i)).toHaveCount(0);

  await context.close();
});
