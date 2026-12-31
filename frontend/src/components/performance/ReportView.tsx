"use client";

import { Badge } from "@/components/ui/Display";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { fmtDateTime, fmtPeriod } from "@/lib/format";
import { MEASURES, change, show, withUnit, type Evidence, type MonthlyReport } from "@/lib/performance";

export function EvidenceList({ evidence }: { evidence: Evidence[] }) {
  return (
    <ul className="mt-1 text-body-sm text-on-surface-variant">
      {evidence.map((e) => (
        <li key={`${e.metric}-${e.op}`}>
          {e.label}: {withUnit(e.actual, e.unit)} (needed {e.op === "min" ? "at least" : "at most"} {withUnit(e.value, e.unit)})
        </li>
      ))}
    </ul>
  );
}

/** One employee's report for one month, next to the month before. */
export function ReportView({ report }: { report: MonthlyReport }) {
  const { figures: f, previous } = report;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={report.status === "FINAL" ? "green" : "amber"}>{report.status === "FINAL" ? "Final report" : "Provisional"}</Badge>
        <span className="text-body-sm text-on-surface-variant">
          {report.status === "FINAL" ? `Created ${fmtDateTime(report.generated_at)}` : "Calculated now; it can still change."}
        </span>
      </div>
      <Table>
        <THead>
          <Th>Figure</Th>
          <Th className="text-right">{fmtPeriod(report.year, report.month)}</Th>
          <Th className="text-right">{previous ? fmtPeriod(previous.year, previous.month) : "Previous month"}</Th>
          <Th className="text-right">Change</Th>
        </THead>
        <TBody>
          {MEASURES.map((m) => {
            const was = previous?.figures[m.key];
            const delta = previous?.changes[m.key];
            const good = m.better && delta ? (delta > 0) === (m.better === "up") : null;
            return (
              <tr key={m.key}>
                <Td className="!whitespace-normal">{m.label}</Td>
                <Td className="text-right font-medium text-primary">{show(m.key, f[m.key])}</Td>
                <Td className="text-right">{previous && was !== undefined ? show(m.key, was) : "—"}</Td>
                <Td className="text-right">
                  {change(m.key, delta) ?? "—"}
                  {good !== null && <span className="ml-1 text-on-surface-variant">({good ? "better" : "worse"})</span>}
                </Td>
              </tr>
            );
          })}
          <tr>
            <Td>Quality reviews</Td>
            <Td className="text-right font-medium text-primary" colSpan={3}>
              {f.tasks_reviewed ? `${f.tasks_approved} approved, ${f.tasks_needing_improvement} need improvement` : "No completed task was reviewed"}
            </Td>
          </tr>
          {/* Reports stored before this rule have no such figure. */}
          {f.tasks_awaiting_validation > 0 && (
            <tr>
              <Td className="!whitespace-normal">Tasks from colleagues waiting for a quality review</Td>
              <Td className="text-right font-medium text-primary" colSpan={3}>{f.tasks_awaiting_validation} (not counted in the score)</Td>
            </tr>
          )}
          <tr>
            <Td className="!whitespace-normal">Attendance streak at the end of the month</Td>
            <Td className="text-right font-medium text-primary" colSpan={3}>
              {report.rules.working_days ? `${report.streak.current} day(s), longest ${report.streak.longest}` : "n/a"}
            </Td>
          </tr>
        </TBody>
      </Table>
      <section aria-label="Badges earned">
        <h3 className="text-sm font-semibold text-primary">Badges earned this month</h3>
        {report.badges.length || report.streak.milestones.length ? (
          <ul className="mt-2 space-y-3">
            {report.badges.map((b) => (
              <li key={b.code} className="rounded-lg bg-surface-container px-4 py-3">
                <Badge tone="lime">{b.name}</Badge>
                <p className="mt-1 text-body-md text-on-surface">{b.description}</p>
                <EvidenceList evidence={b.evidence} />
              </li>
            ))}
            {report.streak.milestones.map((d) => (
              <li key={d}><Badge tone="lime">{d}-day attendance milestone</Badge></li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-body-md text-on-surface-variant">
            {report.status === "FINAL" ? "None." : "None so far. Badges are given when the month is finished."}
          </p>
        )}
      </section>
    </div>
  );
}
