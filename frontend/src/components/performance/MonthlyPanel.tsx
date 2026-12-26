"use client";

import Link from "next/link";
import { useState } from "react";
import { RefreshCw } from "@/components/ui/icons";
import { Button, buttonClass } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { FilterSelect } from "@/components/ui/Field";
import { ConfirmDialog, Modal, useToast } from "@/components/ui/Overlay";
import { Alert, EmptyState, ErrorState, SkeletonRows } from "@/components/ui/States";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtMinutes, fmtPeriod } from "@/lib/format";
import { useAction, useResource } from "@/lib/hooks";
import { MEASURES, count, show, type MonthlyReport, type MonthlyReports } from "@/lib/performance";
import type { Department, Paginated } from "@/lib/types";
import { DepartmentTable } from "./OverviewPanel";
import { ReportView } from "./ReportView";
import { ExportLinks, MonthPicker, RulesNotice, shiftMonth, thisMonth, type Period } from "./shared";

const MAX_COMPARED = 5;

/** "Monthly Employee Updates": every report of a month, comparison, summaries and files. */
export function MonthlyPanel() {
  const { can } = useAuth();
  const toast = useToast();
  const [period, setPeriod] = useState<Period>(() => shiftMonth(thisMonth(), -1));
  const [department, setDepartment] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [comparing, setComparing] = useState(false);
  const [open, setOpen] = useState<MonthlyReport | null>(null);
  const [confirm, setConfirm] = useState(false);
  const action = useAction();
  const departments = useResource<Paginated<Department>>("/api/departments/", { page_size: 100 });
  const { data, error, loading, reload } = useResource<MonthlyReports>("/api/performance/monthly/", { ...period, department });
  const title = fmtPeriod(period.year, period.month);
  const chosen = data?.results.filter((r) => selected.includes(r.employee.id)) ?? [];
  const provisional = data?.finished && data.results.some((r) => r.status === "PROVISIONAL");

  async function recalculate() {
    const done = await action.run(() => api<{ employees: number }>("/api/performance/monthly/recalculate/", { body: period }));
    setConfirm(false);
    if (done) {
      toast(`${done.employees} report(s) recalculated.`);
      reload();
    }
  }

  return (
    <div className="space-y-6">
      <Card className="flex flex-wrap items-center gap-3 p-4">
        <MonthPicker value={period} onChange={(p) => { setPeriod(p); setSelected([]); }} />
        <FilterSelect label="Department" value={department} onChange={(e) => { setDepartment(e.target.value); setSelected([]); }}>
          <option value="">All departments</option>
          {departments.data?.results.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </FilterSelect>
        <div className="flex flex-wrap gap-2 sm:ml-auto">
          <ExportLinks path="/api/performance/monthly/" params={{ ...period, department }} disabled={!data?.results.length} />
          {can("performance.manage") && data?.finished && data.results.length > 0 && (
            <Button size="sm" variant="secondary" icon={<RefreshCw className="h-4 w-4" />} onClick={() => setConfirm(true)}>
              Recalculate
            </Button>
          )}
        </div>
      </Card>
      {action.error && <Alert>{action.error.message}</Alert>}

      {error ? (
        <Card><ErrorState error={error} onRetry={reload} /></Card>
      ) : !data ? (
        <Card><SkeletonRows /></Card>
      ) : !data.results.length ? (
        <Card><EmptyState title={`No reports for ${title}`} description="Nobody in your scope was employed then, or the month has not started." /></Card>
      ) : (
        <div className={`space-y-6 transition-opacity ${loading ? "opacity-50" : ""}`} aria-busy={loading}>
          {!data.finished && <Alert tone="info">{title} is still running. These figures are provisional; final reports and badges are created after the month ends.</Alert>}
          {provisional && <Alert tone="info">Reports marked provisional have not been stored yet. The scheduled job stores them within a few minutes.</Alert>}
          <RulesNotice rules={data.results[0].rules} />
          <Card>
            <CardHeader
              title={`Employee reports, ${title}`}
              description={`Select up to ${MAX_COMPARED} employees to compare them.`}
              actions={<Button size="sm" disabled={chosen.length < 2} onClick={() => setComparing(true)}>Compare ({chosen.length})</Button>}
            />
            <Table>
              <THead>
                <Th><span className="sr-only">Compare</span></Th>
                <Th>Employee</Th>
                <Th>Department</Th>
                {["Score", "Present", "Absent", "Leave", "Late", "Hours", "Overtime", "Done", "Overdue", "Streak"].map((h) => <Th key={h} className="text-right">{h}</Th>)}
                <Th>Badges</Th>
                <Th>Status</Th>
              </THead>
              <TBody>
                {data.results.map((r) => {
                  const { employee, figures: f } = r;
                  const checked = selected.includes(employee.id);
                  return (
                    <tr key={employee.id}>
                      <Td>
                        <input
                          type="checkbox"
                          aria-label={`Compare ${employee.full_name}`}
                          className="h-4 w-4"
                          checked={checked}
                          disabled={!checked && selected.length >= MAX_COMPARED}
                          onChange={() => setSelected((s) => (checked ? s.filter((i) => i !== employee.id) : [...s, employee.id]))}
                        />
                      </Td>
                      <Td>
                        <button className="font-medium text-primary hover:underline" onClick={() => setOpen(r)}>{employee.full_name}</button>
                        <span className="ml-2 font-code-mono text-code-mono text-outline">{employee.employee_code}</span>
                      </Td>
                      <Td>{employee.department?.name ?? "—"}</Td>
                      {[count(f.score), f.present_days, count(f.absent_days), f.leave_days, count(f.late_arrivals), fmtMinutes(f.worked_minutes), fmtMinutes(f.overtime_minutes), f.tasks_completed, f.tasks_overdue, r.rules.working_days ? r.streak.current : "n/a"].map((v, i) => <Td key={i} className="text-right">{v}</Td>)}
                      <Td><span className="flex gap-1">{r.badges.length ? r.badges.map((b) => <Badge key={b.code} tone="green">{b.name}</Badge>) : "—"}</span></Td>
                      <Td><Badge tone={r.status === "FINAL" ? "neutral" : "amber"}>{r.status === "FINAL" ? "Final" : "Provisional"}</Badge></Td>
                    </tr>
                  );
                })}
              </TBody>
            </Table>
          </Card>
          <Card>
            <CardHeader title="Department summaries" />
            <DepartmentTable rows={data.departments} />
          </Card>
        </div>
      )}

      <Modal
        open={open !== null}
        size="lg"
        title={open ? `${open.employee.full_name}, ${fmtPeriod(open.year, open.month)}` : "Report"}
        onClose={() => setOpen(null)}
        footer={
          open && (
            <>
              <ExportLinks path={`/api/performance/employees/${open.employee.id}/report/`} params={{ year: open.year, month: open.month }} />
              <Link href={`/performance/employees/${open.employee.id}?year=${open.year}&month=${open.month}`} className={buttonClass("primary", "sm")}>
                Open monitoring sheet
              </Link>
            </>
          )
        }
      >
        {open && <ReportView report={open} />}
      </Modal>
      <Modal open={comparing} size="lg" title={`Compare employees, ${title}`} description="Scores and rates compare results. Hours are information only." onClose={() => setComparing(false)}>
        <Table>
          <THead>
            <Th>Figure</Th>
            {chosen.map((r) => <Th key={r.employee.id} className="text-right">{r.employee.full_name}</Th>)}
          </THead>
          <TBody>
            {MEASURES.map((m) => (
              <tr key={m.key}>
                <Td className="!whitespace-normal">{m.label}</Td>
                {chosen.map((r) => <Td key={r.employee.id} className="text-right">{show(m.key, r.figures[m.key])}</Td>)}
              </tr>
            ))}
          </TBody>
        </Table>
      </Modal>
      <ConfirmDialog
        open={confirm}
        title={`Recalculate ${title}?`}
        message="All final reports and badges of this month (every department) are rebuilt from the current records. Use this after attendance, leave, tasks or company settings were corrected. It is written to the audit log."
        confirmLabel="Recalculate"
        pending={action.pending}
        onClose={() => setConfirm(false)}
        onConfirm={() => void recalculate()}
      />
    </div>
  );
}
