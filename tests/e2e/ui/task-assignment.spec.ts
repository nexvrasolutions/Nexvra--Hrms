import { expect, test } from "@playwright/test";
import { DEMO } from "../support/api";
import { uiLoginToDashboard } from "./helpers";

const STAMP = Date.now().toString(36);

test("an employee gives several tasks to people in other departments, by keyboard, in one go", async ({ browser }) => {
  test.setTimeout(180_000);
  const assigner = await (await browser.newContext()).newPage();
  await uiLoginToDashboard(assigner, DEMO.employee); // Engineering
  await assigner.goto("/tasks");
  await assigner.getByRole("button", { name: "Assign tasks" }).click();
  const dialog = assigner.getByRole("dialog", { name: "Assign tasks" });
  const search = dialog.getByRole("combobox", { name: "Employee" });

  // Name, Employee ID and department all find people; the outsider works in another department.
  await search.fill("demo-006");
  await expect(dialog.getByTestId("employee-search-option")).toHaveCount(1);
  await search.fill("OUTSID");
  await expect(dialog.getByTestId("employee-search-option").first()).toContainText("DEMO-006");
  await search.press("ArrowDown");
  await search.press("Enter");
  await expect(dialog.getByTestId("assignee")).toContainText("DEMO-006");

  const row = (n: number) => dialog.getByTestId("task-row").nth(n - 1);
  await row(1).getByLabel(/^Title/).fill(`Bulk one ${STAMP}`);
  await row(1).getByLabel("Priority").selectOption("URGENT");
  await row(1).getByLabel("Deadline", { exact: true }).fill("2099-05-01");
  await dialog.getByRole("button", { name: "Add task" }).click();
  await row(2).getByLabel(/^Title/).fill(`Bulk one ${STAMP}`);
  await row(2).getByLabel("Deadline", { exact: true }).fill("2099-05-01");
  await dialog.getByRole("button", { name: "Add task" }).click();
  await row(3).getByLabel(/^Title/).fill("Not needed");
  await dialog.getByRole("button", { name: "Remove task 3" }).click();

  // The repeated task stops the whole batch and is marked.
  await dialog.getByRole("button", { name: "Assign all (2)" }).click();
  await expect(dialog.getByText("Nothing was assigned. Please correct task 2.")).toBeVisible();
  await expect(row(2)).toContainText("Same title and deadline as task 1.");
  await assigner.screenshot({ path: "test-results/assign-error.png" });
  await row(2).getByLabel(/^Title/).fill(`Bulk two ${STAMP}`);
  await dialog.getByRole("button", { name: "Assign all (2)" }).click();
  await expect(dialog.getByTestId("assigned-batch")).toContainText("2 tasks assigned to");

  // The next employee follows without starting again.
  await dialog.getByRole("button", { name: "Same tasks, another employee" }).click();
  await search.fill("DEMO-005");
  await dialog.getByTestId("employee-search-option").first().click();
  await dialog.getByRole("button", { name: "Assign all (2)" }).click();
  await expect(dialog.getByTestId("assigned-batch")).toHaveCount(2);
  await expect(dialog.getByRole("button", { name: "Assign another employee" })).toBeVisible();
  await assigner.screenshot({ path: "test-results/assign-done.png", animations: "disabled" });
  await dialog.getByRole("button", { name: "Done" }).click();

  await assigner.getByRole("tab", { name: "Assigned by me" }).click();
  await expect(assigner.getByRole("button", { name: `Bulk one ${STAMP}` })).toHaveCount(2);
  await assigner.screenshot({ path: "test-results/assigned-tab.png", fullPage: true });
  await assigner.getByRole("button", { name: `Bulk two ${STAMP}` }).first().click();
  const detail = assigner.getByRole("dialog", { name: `Bulk two ${STAMP}` });
  await detail.getByRole("button", { name: "Show history" }).click();
  await expect(detail.getByRole("region", { name: "History" })).toContainText("Assigned by");
  await assigner.context().close();

  // The outsider was told, sees the tasks, and can work on them.
  const assignee = await (await browser.newContext()).newPage();
  await uiLoginToDashboard(assignee, DEMO.outsider);
  await assignee.goto("/notifications");
  await expect(assignee.getByText(/assigned you 2 new tasks/).first()).toBeVisible();
  await assignee.goto("/tasks");
  await assignee.getByRole("button", { name: `Bulk one ${STAMP}` }).click();
  const task = assignee.getByRole("dialog", { name: `Bulk one ${STAMP}` });
  await expect(task.getByRole("button", { name: "Edit" })).toHaveCount(0);
  await task.getByRole("button", { name: /Acknowledge/ }).click();
  await expect(task).toContainText("In progress");
  await assignee.context().close();
});
