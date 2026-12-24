import { expect, test } from "@playwright/test";
import { DEMO, json, login } from "../support/api";

const LIST = "/api/tasks/requests/";

type Session = Awaited<ReturnType<typeof login>>;

// Each run uses its own titles: a pending request for the same colleague and title is refused.
const STAMP = Date.now().toString(36);

/** Colleagues come from the department-scoped autocomplete, exactly like the UI. */
async function lookupEmployeeCode(session: Session, code: string) {
  const found = await json(await session.get("/api/employees/search/", { q: code }), 200);
  return found.results.find((row: { employee_code: string }) => row.employee_code === code);
}

let employee: Session;
let manager: Session;
let employee2: Session;

test.beforeAll(async () => {
  employee = await login(DEMO.employee);
  manager = await login(DEMO.manager);
  employee2 = await login(DEMO.employee2);
});

test.afterAll(async () => {
  for (const session of [employee, manager, employee2]) await session?.dispose();
});

test.describe.configure({ mode: "serial" });

test("a colleague request needs the manager's approval before it becomes a task", async () => {
  const bob = await lookupEmployeeCode(employee, "DEMO-005");
  expect(bob, "employee2 must be visible in the shared department").toBeTruthy();

  const created = await json(
    await employee.post(LIST, { employee_id: bob.id, title: `E2E peer task ${STAMP}`, priority: "HIGH" }),
    201,
  );
  expect(created.status).toBe("PENDING");
  expect(created.task_id).toBeNull();
  expect(created.approver.username).toBe("demo.manager");

  // Nothing is assigned and nothing blocks the colleague yet.
  const before = await json(await employee2.get("/api/tasks/blocking/"), 200);
  expect(before.results.some((task: { title: string }) => task.title === `E2E peer task ${STAMP}`)).toBe(false);

  // A peer and the requester cannot approve it.
  expect((await employee2.post(`${LIST}${created.id}/approve/`)).status()).toBeGreaterThanOrEqual(403);
  expect((await employee.post(`${LIST}${created.id}/approve/`)).status()).toBeGreaterThanOrEqual(403);

  const approved = await json(await manager.post(`${LIST}${created.id}/approve/`), 200);
  expect(approved.status).toBe("APPROVED");
  expect(approved.task_id).toBeTruthy();

  const task = await json(await employee2.get(`/api/tasks/${approved.task_id}/`), 200);
  expect(task.title).toBe(`E2E peer task ${STAMP}`);
  expect(task.assigned_to.employee_code).toBe("DEMO-005");

  // Now it is a normal task, so it can block a check-out until it is answered.
  const blocking = await json(await employee2.get("/api/tasks/blocking/"), 200);
  expect(blocking.results.some((row: { id: number }) => row.id === approved.task_id)).toBe(true);

  await json(await employee2.post(`/api/tasks/${approved.task_id}/respond/`, { message: "Done today" }), 200);
});

test("a request for another department is refused like an unknown id", async () => {
  const outsider = await lookupEmployeeCode(employee, "DEMO-006");

  // The outsider is in People Ops, so they are not even returned by the department search.
  expect(outsider).toBeFalsy();

  const other = await json(await employee.get("/api/employees/search/", { q: "Outsider" }), 200);
  expect(other.results).toHaveLength(0);

  const unknown = await employee.post(LIST, { employee_id: 999_999, title: "Probe" });
  expect(unknown.status()).toBe(400);
});

test("rejection carries a reason and never creates a task", async () => {
  const bob = await lookupEmployeeCode(employee, "DEMO-005");

  const created = await json(await employee.post(LIST, { employee_id: bob.id, title: `E2E reject me ${STAMP}` }), 201);

  expect((await manager.post(`${LIST}${created.id}/reject/`, { reason: "" })).status()).toBe(400);

  const rejected = await json(
    await manager.post(`${LIST}${created.id}/reject/`, { reason: "Not this sprint." }),
    200,
  );
  expect(rejected.status).toBe("REJECTED");
  expect(rejected.decision_note).toBe("Not this sprint.");
  expect(rejected.task_id).toBeNull();
  expect((await manager.post(`${LIST}${created.id}/approve/`)).status()).toBe(409);
});

test("browser push can be registered and removed without exposing keys", async () => {
  const state = await json(await employee.get("/api/notifications/push/"), 200);
  expect(state.enabled).toBe(true);
  expect(state.public_key.length).toBeGreaterThan(20);
  expect(JSON.stringify(state)).not.toContain("private");
  expect(state.muteable_types).not.toContain("PASSWORD_CHANGED");

  const endpoint = "https://fcm.googleapis.com/fcm/send/e2e-demo-token";
  const subscribed = await json(
    await employee.post("/api/notifications/push/subscribe/", {
      endpoint,
      keys: { p256dh: "BOrn0examplekey", auth: "authsecret" },
    }),
    201,
  );
  expect(subscribed.subscribed).toBe(1);
  expect(JSON.stringify(subscribed)).not.toContain("fcm.googleapis.com");

  // The server refuses to be used as a proxy to arbitrary addresses.
  const blocked = await employee.post("/api/notifications/push/subscribe/", {
    endpoint: "https://169.254.169.254/latest/meta-data/",
    keys: { p256dh: "x", auth: "y" },
  });
  expect(blocked.status()).toBe(400);

  const unsubscribed = await json(await employee.post("/api/notifications/push/unsubscribe/", { endpoint }), 200);
  expect(unsubscribed.subscribed).toBe(0);
});
