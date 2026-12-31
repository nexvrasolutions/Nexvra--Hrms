import { expect, test } from "@playwright/test";
import { DEMO, anonymous, json, login } from "../support/api";
import { freshEmployee, hrSession } from "../support/people";
import { lastMonth, recordDays, superAdmin, withOfficeRules } from "../support/performance";

test("performance data stays inside each role's scope", async () => {
  const hr = await hrSession();
  const person = await freshEmployee(hr);
  const other = await freshEmployee(hr);
  const self = await login(person.email, person.password);
  const manager = await login(DEMO.manager);

  for (const path of ["", "streak/", "day/?date=2026-01-05", "report/"]) {
    expect((await self.get(`/api/performance/employees/${person.id}/${path}`)).status()).toBe(200);
    expect((await self.get(`/api/performance/employees/${other.id}/${path}`)).status()).toBe(404);
    expect((await manager.get(`/api/performance/employees/${other.id}/${path}`)).status()).toBe(404);
    expect((await hr.get(`/api/performance/employees/${other.id}/${path}`)).status()).toBe(200);
    expect((await (await anonymous()).get(`/api/performance/employees/${other.id}/${path}`)).status()).toBe(401);
  }
  for (const path of ["overview/", "trends/", "monthly/", "categories/"]) {
    await json(await self.get(`/api/performance/${path}`), 403);
    await json(await manager.get(`/api/performance/${path}`), 200);
  }
  const team = await json(await manager.get("/api/performance/overview/"), 200);
  expect(team.results.map((r: { employee: { id: number } }) => r.employee.id)).not.toContain(other.id);
  const { year, month } = lastMonth();
  for (const s of [self, manager, hr]) await json(await s.post("/api/performance/monthly/recalculate/", { year, month }), 403);
});

test("monthly figures, final reports, files and the audit log come from the real records", async () => {
  test.setTimeout(180_000);
  const hr = await hrSession();
  const admin = await superAdmin();
  const person = await freshEmployee(hr);
  const { year, month, weekdays } = lastMonth();
  await withOfficeRules(hr, async () => {
    await recordDays(hr, person, weekdays.slice(1, -1));
    await recordDays(hr, person, weekdays.slice(-1), "09:30");
    const query = { year, month, employee: person.id };
    const live = await json(await admin.get("/api/performance/monthly/", query), 200);
    const holidays = live.results[0].figures.holidays;
    expect(live.results[0].figures).toMatchObject({
      scheduled_days: weekdays.length - holidays,
      present_days: weekdays.length - 1,
      worked_minutes: (weekdays.length - 2) * 540 + 510,
      late_arrivals: 1,
      early_departures: 0,
    });
    await json(await admin.post("/api/performance/monthly/recalculate/", { year, month, employee: person.id }), 200);
    const stored = await json(await admin.get("/api/performance/monthly/", query), 200);
    expect(stored.results[0].status).toBe("FINAL");
    expect(stored.results[0].figures).toEqual(live.results[0].figures);

    for (const [kind, magic] of [["pdf", "%PDF-"], ["xlsx", "PK"]] as const) {
      const file = await admin.get("/api/performance/monthly/", { year, month, export: kind });
      expect(file.status()).toBe(200);
      expect((await file.body()).subarray(0, magic.length).toString("latin1")).toBe(magic);
    }
    const log = await json(await admin.get("/api/audit-logs/", { action: "PERFORMANCE_REPORTS_RECALCULATED" }), 200);
    expect(log.count).toBeGreaterThan(0);
  });
});
