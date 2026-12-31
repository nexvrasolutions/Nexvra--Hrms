"use client";

import { useState } from "react";
import { EmployeeSearch } from "@/components/employees/EmployeeSearch";
import { Button } from "@/components/ui/Button";
import { TextAreaField, TextField, TimeField12 } from "@/components/ui/Field";
import { useToast } from "@/components/ui/Overlay";
import { Alert } from "@/components/ui/States";
import { api } from "@/lib/api";
import { fmtDateTime, istToISO, todayISO } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import type { Colleague, Task } from "@/lib/types";

const PERMS = ["tasks.manage", "tasks.approve_team"];

/** Gives an open task to somebody else. The server checks who may do this and to whom. */
export function ReassignTask({ task, onClose, onDone }: { task: Task; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const { run, pending, error } = useAction();
  const [query, setQuery] = useState("");
  const [person, setPerson] = useState<Colleague | null>(null);
  const [reason, setReason] = useState("");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("18:00");
  const fields = error?.fields ?? {};

  async function save() {
    if (!person) return;
    const due = date ? istToISO(date, time) : null;
    const result = await run(() =>
      api<Task>(`/api/tasks/${task.id}/reassign/`, {
        method: "POST",
        body: { employee_id: person.id, reason: reason.trim(), current_employee_id: task.assigned_to?.id, ...(due && { due_date: due }) },
      }),
    );
    if (!result) return;
    toast(`Task given to ${result.assigned_to?.full_name ?? person.full_name}.`);
    onDone();
  }

  return (
    <section aria-label="Reassign task" className="space-y-4 rounded-lg bg-surface-container p-4">
      <p className="text-sm text-on-surface">
        The new employee starts the task from the beginning. Work time already recorded stays with {task.assigned_to?.full_name ?? "the earlier employee"}.
      </p>
      {error && <Alert>{Object.values(fields).flat()[0] ?? error.message}</Alert>}
      <div>
        <p className="mb-1.5 font-label-sm text-label-sm uppercase text-on-surface-variant">
          New employee<span className="ml-0.5 text-error">*</span>
        </p>
        {person ? (
          <div className="flex items-center justify-between gap-3 rounded-lg border border-primary-container/30 bg-primary-container/10 px-4 py-3 text-sm" data-testid="new-assignee">
            <div className="min-w-0">
              <p className="font-medium text-primary">{person.full_name}</p>
              <p className="text-on-surface-variant">{person.employee_code} · {person.department?.name ?? "No department"}</p>
            </div>
            <Button size="sm" variant="secondary" disabled={pending} onClick={() => { setPerson(null); setQuery(""); }}>
              Change
            </Button>
          </div>
        ) : (
          <EmployeeSearch
            autoFocus
            label="New employee"
            placeholder="Name, Employee ID or department"
            endpoint="/api/tasks/assignees/?reassign=1"
            perms={PERMS}
            emptyText="No employee found that you may give this task to."
            taken={task.assigned_to ? [task.assigned_to.id] : []}
            takenText="Has this task"
            value={query}
            onChange={setQuery}
            onSelect={setPerson}
          />
        )}
      </div>
      <TextAreaField label="Reason" required maxLength={500} rows={2} hint="Both employees see this reason." value={reason} onChange={(e) => setReason(e.target.value)} error={fields.reason} />
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField
          label="New deadline"
          type="date"
          required={task.is_overdue}
          min={todayISO()}
          hint={task.is_overdue ? "The old deadline has passed, so a new one is needed." : `Leave empty to keep ${task.due_date ? fmtDateTime(task.due_date) : "it without a deadline"}.`}
          value={date}
          onChange={(e) => setDate(e.target.value)}
          error={fields.due_date}
        />
        {date && <TimeField12 label="Deadline time" value={time} onChange={setTime} required />}
      </div>
      <div className="flex gap-2">
        <Button size="sm" loading={pending} disabled={!person || !reason.trim() || (task.is_overdue && !date)} onClick={() => void save()}>
          Reassign task
        </Button>
        <Button size="sm" variant="secondary" disabled={pending} onClick={onClose}>
          Keep as it is
        </Button>
      </div>
    </section>
  );
}
