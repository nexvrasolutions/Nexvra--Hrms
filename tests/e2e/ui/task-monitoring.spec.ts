import { expect, test, type Browser, type Page } from "@playwright/test";
import { DEMO, PASSWORD, json, login } from "../support/api";
import { browserPost, freshEmployee, hrSession } from "../support/people";
import { uiLoginToDashboard } from "./helpers";

const STAMP = Date.now().toString(36);
const TITLE = `Stock count ${STAMP}`;
const today = () => new Date(Date.now() + 5.5 * 3600_000).toISOString().slice(0, 10);

async function open(browser: Browser, email: string, password = PASSWORD): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await uiLoginToDashboard(page, email, password);
  return page;
}

test("a paused task is found by every filter, reassigned by the manager, and both histories stay complete", async ({ browser }) => {
  test.setTimeout(300_000);
  const hr = await hrSession();
  const alice = await freshEmployee(hr, { managerCode: "DEMO-003", firstName: "Alice" });
  const bob = await freshEmployee(hr, { managerCode: "DEMO-003", firstName: "Bob" });
  const carol = await freshEmployee(hr, { firstName: "Carol" }); // not in the manager's team
  const task = await json(await hr.post("/api/tasks/", { employee_id: alice.id, title: TITLE, due_date: `${today()}T18:29:00Z`, requires_response: false }), 201);
  const other = await json(await hr.post("/api/tasks/", { employee_id: alice.id, title: `Second ${STAMP}`, requires_response: false }), 201);
  const aliceApi = await login(alice.email, alice.password);
  await json(await aliceApi.post("/api/attendance/check-in/"), 201);
  await json(await aliceApi.post(`/api/tasks/${task.id}/start/`), 200);
  await json(await aliceApi.post(`/api/tasks/${task.id}/pause/`), 200);
  await json(await aliceApi.post(`/api/tasks/${other.id}/start/`), 200);
  await json(await aliceApi.post("/api/attendance/check-out/"), 200); // stops the second task by itself

  // HR: every filter on its own page, on the real screen.
  const hrPage = await open(browser, DEMO.hr);
  await hrPage.goto("/tasks");
  const row = hrPage.getByRole("row").filter({ hasText: TITLE });
  await hrPage.getByLabel("Search tasks or people").fill(alice.employeeCode);
  await expect(row).toContainText("Paused");
  await expect(hrPage.getByRole("row").filter({ hasText: `Second ${STAMP}` })).toBeVisible();
  await hrPage.getByLabel("Date type").selectOption("due");
  await hrPage.getByLabel("From", { exact: true }).fill(today());
  await hrPage.getByLabel("To", { exact: true }).fill(today()); // the deadline is on the last day of the range
  await expect(hrPage.getByRole("row").filter({ hasText: `Second ${STAMP}` })).toHaveCount(0);
  await expect(row).toBeVisible();
  await hrPage.getByRole("button", { name: "Clear filters" }).click();
  await hrPage.getByRole("combobox", { name: "Employee" }).fill(alice.employeeCode);
  await hrPage.getByTestId("employee-search-option").first().click();
  await hrPage.getByLabel("Status", { exact: true }).selectOption("PAUSED");
  await hrPage.getByLabel("Assigned by").fill("Demo HR");
  await expect(row).toBeVisible();
  await hrPage.getByLabel("Assigned by").fill("nobody-like-this");
  await expect(hrPage.getByText("No tasks match these filters.")).toBeVisible();
  await hrPage.getByLabel("Assigned by").fill("");
  await hrPage.getByLabel("Department").selectOption("none");
  await hrPage.getByLabel("Totals").selectOption("department");
  await expect(hrPage.getByRole("region", { name: "Totals by department" }).getByRole("row").filter({ hasText: "No department" })).toBeVisible();
  await expect(row).toBeVisible();
  await hrPage.screenshot({ path: "test-results/monitoring-filters.png", fullPage: true });

  // The check-out that stopped the second task is in its history.
  await hrPage.goto(`/tasks?task=${other.id}`);
  let dialog = hrPage.getByRole("dialog", { name: `Second ${STAMP}` });
  await expect(dialog.getByRole("region", { name: "Work periods" })).toContainText("Checked out, or overtime ended");
  await dialog.getByRole("button", { name: "Show history" }).click();
  await expect(dialog.getByRole("region", { name: "History" })).toContainText("Paused automatically");

  // Manager: only the own team can be chosen, and a reason is needed.
  const manager = await open(browser, DEMO.manager);
  await manager.goto(`/tasks?tab=team&task=${task.id}`);
  dialog = manager.getByRole("dialog", { name: TITLE });
  await dialog.getByRole("button", { name: "Reassign", exact: true }).click();
  const search = dialog.getByRole("combobox", { name: "New employee" });
  await search.fill(carol.employeeCode);
  await expect(dialog.getByText("No employee found that you may give this task to.")).toBeVisible();
  await search.fill(bob.employeeCode);
  await dialog.getByTestId("employee-search-option").first().click();
  await expect(dialog.getByRole("button", { name: "Reassign task" })).toBeDisabled();
  await dialog.getByLabel(/^Reason/).fill("Alice is on leave next week");
  await manager.screenshot({ path: "test-results/reassign.png" });
  await dialog.getByRole("button", { name: "Reassign task" }).click();
  await expect(manager.getByText(`Task given to ${bob.fullName}.`)).toBeVisible();
  await expect(dialog.getByRole("region", { name: "Reassignments" })).toContainText(`${alice.fullName} → ${bob.fullName}`);
  await expect(dialog.getByRole("region", { name: "Work periods" })).toContainText(alice.fullName);
  await expect(dialog).toContainText("Not started"); // Bob did not get Alice's time
  const outside = await browserPost(manager, manager.context(), `/api/tasks/${task.id}/reassign/`, { employee_id: carol.id, reason: "Not my team" });
  expect(outside.status()).toBe(403);
  await manager.context().close();

  // New employee: told about it, starts from zero, does not see Alice's working time, cannot reassign.
  const bobPage = await open(browser, bob.email, bob.password);
  await bobPage.goto("/tasks");
  await bobPage.getByRole("button", { name: TITLE }).click();
  dialog = bobPage.getByRole("dialog", { name: TITLE });
  await expect(dialog).toContainText("Alice is on leave next week");
  await expect(dialog).toContainText("Pending");
  await expect(dialog.getByRole("region", { name: "Work periods" })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Reassign" })).toHaveCount(0);
  const refused = await browserPost(bobPage, bobPage.context(), `/api/tasks/${task.id}/reassign/`, { employee_id: alice.id, reason: "Do it yourself" });
  expect(refused.status()).toBe(403);
  await bobPage.context().close();

  // Earlier employee: told with the reason; the task is no longer theirs to open.
  const alicePage = await open(browser, alice.email, alice.password);
  await alicePage.goto("/notifications");
  await expect(alicePage.getByText(/Alice is on leave next week/).first()).toBeVisible();
  expect((await aliceApi.get(`/api/tasks/${task.id}/`)).status()).toBe(404);
  await alicePage.context().close();

  // HR: the task is in both employees' complete history, and on Alice's performance sheet.
  await hrPage.goto(`/performance/employees/${alice.id}`);
  await hrPage.getByRole("tab", { name: "Tasks" }).click();
  await expect(hrPage.getByRole("row").filter({ hasText: TITLE })).toContainText(`Before: ${alice.fullName}`);
  await hrPage.getByLabel("From", { exact: true }).fill("2020-01-01");
  await hrPage.getByLabel("To", { exact: true }).fill("2020-01-31");
  await expect(hrPage.getByText("No tasks match these filters.")).toBeVisible();
  await hrPage.context().close();

  // Super Admin: finds the task by its title in the audit log, opens it and may give it to anybody.
  const admin = await open(browser, DEMO.superAdmin);
  await admin.goto("/admin/audit");
  await admin.getByLabel("Search person, task or action").fill(TITLE);
  const entry = admin.getByRole("row").filter({ hasText: "Task reassigned" });
  await expect(entry).toContainText(bob.fullName);
  await expect(entry).toContainText("Now with");
  await expect(admin.getByRole("row").filter({ hasText: "Employee created" })).toHaveCount(0); // only this task is left
  await expect(admin.getByRole("row").filter({ hasText: "Task paused" })).toContainText(alice.fullName);
  await admin.screenshot({ path: "test-results/audit-task.png", fullPage: true });
  await entry.getByRole("link", { name: TITLE }).click();
  dialog = admin.getByRole("dialog", { name: TITLE });
  await dialog.getByRole("button", { name: "Reassign", exact: true }).click();
  await dialog.getByRole("combobox", { name: "New employee" }).fill(carol.employeeCode);
  await dialog.getByTestId("employee-search-option").first().click();
  await dialog.getByLabel(/^Reason/).fill("Another department takes over");
  await dialog.getByRole("button", { name: "Reassign task" }).click();
  await expect(admin.getByText(`Task given to ${carol.fullName}.`)).toBeVisible();
  await expect(dialog.getByRole("region", { name: "Reassignments" })).toContainText(`${bob.fullName} → ${carol.fullName}`);
  await dialog.getByRole("region", { name: "Reassignments" }).scrollIntoViewIfNeeded();
  await admin.screenshot({ path: "test-results/reassigned.png" });
  await admin.context().close();
  await aliceApi.dispose();
  await hr.dispose();
});
