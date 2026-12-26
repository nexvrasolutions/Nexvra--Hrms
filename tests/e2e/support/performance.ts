import { DEMO, json, login, type Session } from "./api";
import type { FreshPerson } from "./people";

const pad = (n: number) => String(n).padStart(2, "0");

/** The month before the current one (company time), and its weekdays. */
export function lastMonth() {
  const [year, month] = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date()).split("-").map(Number);
  const y = month === 1 ? year - 1 : year;
  const m = month === 1 ? 12 : month - 1;
  const days = Array.from({ length: new Date(Date.UTC(y, m, 0)).getUTCDate() }, (_, i) => new Date(Date.UTC(y, m - 1, i + 1)));
  return {
    year: y,
    month: m,
    weekdays: days.filter((d) => d.getUTCDay() % 6 !== 0).map((d) => `${y}-${pad(m)}-${pad(d.getUTCDate())}`),
  };
}

/** Standard office rules for the test, then exactly what was there before. */
export async function withOfficeRules(hr: Session, body: () => Promise<void>) {
  const rules = { working_days: [0, 1, 2, 3, 4], work_start_time: "09:00", work_end_time: "18:00", late_grace_minutes: 10 };
  const before = await json(await hr.get("/api/settings/"), 200);
  await json(await hr.patch("/api/settings/", rules), 200);
  try {
    await body();
  } finally {
    await json(await hr.patch("/api/settings/", Object.fromEntries(Object.keys(rules).map((k) => [k, before[k]]))), 200);
  }
}

/** HR records 9:00 AM to 6:00 PM for each day. */
export async function recordDays(hr: Session, person: FreshPerson, days: string[], from = "09:00") {
  for (const date of days) {
    await json(
      await hr.post("/api/attendance/", { employee: person.id, date, check_in: `${date}T${from}:00+05:30`, check_out: `${date}T18:00:00+05:30`, status: "PRESENT", remarks: "" }),
      201,
    );
  }
}

export const superAdmin = () => login(DEMO.superAdmin);
