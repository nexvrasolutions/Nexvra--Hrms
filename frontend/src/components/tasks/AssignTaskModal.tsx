"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { EmployeeSearch } from "@/components/employees/EmployeeSearch";
import { Button } from "@/components/ui/Button";
import { CheckboxField, SelectField, TextAreaField, TextField, TimeField12 } from "@/components/ui/Field";
import { CheckCircle2, Plus, Trash2 } from "@/components/ui/icons";
import { Modal } from "@/components/ui/Overlay";
import { Alert } from "@/components/ui/States";
import { api } from "@/lib/api";
import { fmtDateTime, humanize, istToISO, todayISO } from "@/lib/format";
import { useAction, useResource } from "@/lib/hooks";
import type { Assignee, Paginated, Task, TaskCategory } from "@/lib/types";
import { COMPLEXITIES, PRIORITIES } from "./TaskBadges";

/** Same limit as the server (MAX_TASKS_PER_BATCH). */
const MAX_TASKS = 25;
const SEARCH_PERMS = ["tasks.assign", "tasks.manage"];

const EMPTY = {
  title: "",
  description: "",
  category: "",
  complexity: "",
  priority: "MEDIUM",
  start_date: "",
  start_time: "09:00",
  due_date: "",
  due_time: "17:00",
  requires_response: true,
};
type Row = typeof EMPTY & { key: number };
type RowErrors = Record<string, string[]>;

export function taskBody(row: typeof EMPTY, canRequireResponse: boolean) {
  return {
    title: row.title,
    description: row.description,
    category: row.category ? Number(row.category) : null,
    complexity: row.complexity,
    priority: row.priority,
    start_date: row.start_date ? istToISO(row.start_date, row.start_time) : null,
    due_date: row.due_date ? istToISO(row.due_date, row.due_time) : null,
    ...(canRequireResponse ? { requires_response: row.requires_response } : {}),
  };
}

/**
 * Give one employee one or more tasks. "Assign all" saves every task or none of them; afterwards
 * the dialog stays open, so the next employee can follow without starting again.
 */
export function AssignTaskModal({ open, onClose, onAssigned }: { open: boolean; onClose: () => void; onAssigned: () => void }) {
  const nextKey = useRef(1);
  const newRow = (): Row => ({ ...EMPTY, key: nextKey.current++ });
  const [query, setQuery] = useState("");
  const [person, setPerson] = useState<Assignee | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [done, setDone] = useState<{ person: Assignee; tasks: Task[] }[]>([]);
  /** True right after a success: the next step is to choose another employee, or to finish. */
  const [finished, setFinished] = useState(false);
  const categories = useResource<Paginated<TaskCategory>>(open ? "/api/tasks/categories/" : null, { page_size: 100 });
  const save = useAction();

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setPerson(null);
    setRows([newRow()]);
    setDone([]);
    setFinished(false);
    save.setError(undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const errors = (save.error?.fields as unknown as { tasks?: RowErrors[] } | undefined)?.tasks;
  const rowErrors = Array.isArray(errors) ? errors : [];

  function change(key: number, values: Partial<Row>) {
    setRows((all) => all.map((row) => (row.key === key ? { ...row, ...values } : row)));
  }

  function remove(index: number) {
    setRows((all) => all.filter((_, i) => i !== index));
    save.setError(undefined); // the errors are numbered by position
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!person || save.pending) return;
    const result = await save.run(() =>
      api<{ tasks: Task[] }>("/api/tasks/bulk/", {
        body: { employee_id: person.id, tasks: rows.map((row) => taskBody(row, person.can_require_response)) },
      }),
    );
    if (!result) return;
    setDone((all) => [...all, { person, tasks: result.tasks }]);
    setFinished(true);
    onAssigned();
  }

  function another(keepTasks: boolean) {
    setPerson(null);
    setQuery("");
    if (!keepTasks) setRows([newRow()]);
    setFinished(false);
  }

  const ready = !!person && rows.length > 0 && rows.every((row) => row.title.trim());

  return (
    <Modal
      open={open}
      size="lg"
      title="Assign tasks"
      description="Choose an employee, add one or more tasks, then assign them all at once."
      onClose={onClose}
      footer={
        finished ? (
          <>
            <Button variant="secondary" onClick={() => another(true)}>
              Same tasks, another employee
            </Button>
            {/* Keyed: otherwise the "Assign all" button becomes this one, and a double click lands on it. */}
            <Button key="another" variant="secondary" onClick={() => another(false)}>
              Assign another employee
            </Button>
            <Button onClick={onClose}>Done</Button>
          </>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose} disabled={save.pending}>
              {done.length ? "Done" : "Cancel"}
            </Button>
            <Button key="submit" type="submit" form="assign-task-form" loading={save.pending} disabled={!ready}>
              {rows.length > 1 ? `Assign all (${rows.length})` : "Assign all"}
            </Button>
          </>
        )
      }
    >
      <div className="space-y-4">
        {done.length > 0 && (
          <section aria-label="Assigned" className="space-y-2">
            {done.map((batch, i) => (
              <div key={i} data-testid="assigned-batch" className="flex items-start gap-3 rounded-lg border border-primary-container/30 bg-primary-container/10 px-4 py-3 text-sm">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-primary-fixed" />
                <div className="min-w-0">
                  <p className="font-medium text-primary">
                    {batch.tasks.length === 1 ? "1 task" : `${batch.tasks.length} tasks`} assigned to {batch.person.full_name} ({batch.person.employee_code})
                  </p>
                  <ul className="mt-1 list-disc pl-4 text-on-surface-variant">
                    {batch.tasks.map((task) => (
                      <li key={task.id} className="break-words">
                        {task.title}
                        {task.due_date && ` · due ${fmtDateTime(task.due_date)}`}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            ))}
          </section>
        )}

        {!finished && (
          <form id="assign-task-form" onSubmit={onSubmit} className="space-y-4" noValidate>
            {save.error && <Alert>{rowErrors.length ? save.error.message : `Nothing was assigned. ${save.error.message}`}</Alert>}
            {/* Room for the suggestions, which open inside the scrolling dialog. */}
            <div className={person ? "" : "min-h-[22rem]"}>
              <p className="mb-1.5 font-label-sm text-label-sm uppercase text-on-surface-variant">
                Employee<span className="ml-0.5 text-error">*</span>
              </p>
              {person ? (
                <div className="flex items-center justify-between gap-3 rounded-lg border border-primary-container/30 bg-primary-container/10 px-4 py-3 text-sm" data-testid="assignee">
                  <div className="min-w-0">
                    <p className="font-medium text-primary">{person.full_name}</p>
                    <p className="text-on-surface-variant">
                      {person.employee_code} · {person.department?.name ?? "No department"}
                      {person.designation && ` · ${person.designation.name}`}
                    </p>
                  </div>
                  <Button size="sm" variant="secondary" disabled={save.pending} onClick={() => { setPerson(null); setQuery(""); save.setError(undefined); }}>
                    Change
                  </Button>
                </div>
              ) : (
                <EmployeeSearch<Assignee>
                  autoFocus
                  label="Employee"
                  placeholder="Name, Employee ID or department"
                  endpoint="/api/tasks/assignees/"
                  perms={SEARCH_PERMS}
                  emptyText="No employee found."
                  taken={done.map((batch) => batch.person.id)}
                  value={query}
                  onChange={setQuery}
                  onSelect={setPerson}
                />
              )}
            </div>

            {person && (
              <>
                {rows.map((row, index) => {
                  const f = rowErrors[index] ?? {};
                  const failed = Object.keys(f).length > 0;
                  return (
                    <fieldset key={row.key} data-testid="task-row" className={`space-y-4 rounded-lg border p-4 ${failed ? "border-error" : "border-surface-container-high"}`}>
                      <legend className="px-1 text-sm font-semibold text-primary">Task {index + 1}</legend>
                      <div className="flex items-start gap-2">
                        <TextField className="flex-1" label="Title" value={row.title} onChange={(e) => change(row.key, { title: e.target.value })} error={f.title} required maxLength={200} />
                        {rows.length > 1 && (
                          <Button size="sm" variant="secondary" className="mt-6" icon={<Trash2 className="h-4 w-4" />} aria-label={`Remove task ${index + 1}`} disabled={save.pending} onClick={() => remove(index)}>
                            Remove
                          </Button>
                        )}
                      </div>
                      <TextAreaField label="Description" value={row.description} onChange={(e) => change(row.key, { description: e.target.value })} error={f.description} rows={2} />
                      <div className="grid gap-4 sm:grid-cols-3">
                        <SelectField label="Category" value={row.category} onChange={(e) => change(row.key, { category: e.target.value })} error={f.category}>
                          <option value="">No category</option>
                          {categories.data?.results.filter((c) => c.is_active).map((c) => (
                            <option key={c.id} value={c.id}>{c.name}</option>
                          ))}
                        </SelectField>
                        <SelectField label="Complexity" value={row.complexity} onChange={(e) => change(row.key, { complexity: e.target.value })} error={f.complexity}>
                          <option value="">Not set</option>
                          {COMPLEXITIES.map((c) => (
                            <option key={c} value={c}>{humanize(c)}</option>
                          ))}
                        </SelectField>
                        <SelectField label="Priority" value={row.priority} onChange={(e) => change(row.key, { priority: e.target.value })} error={f.priority}>
                          {PRIORITIES.map((p) => (
                            <option key={p} value={p}>{humanize(p)}</option>
                          ))}
                        </SelectField>
                      </div>
                      <div className="grid gap-4 sm:grid-cols-2">
                        <div className="space-y-2">
                          <TextField label="Start date" type="date" min={todayISO()} value={row.start_date} onChange={(e) => change(row.key, { start_date: e.target.value })} error={f.start_date} />
                          {row.start_date && <TimeField12 label="Start time" value={row.start_time} onChange={(v) => change(row.key, { start_time: v })} required />}
                        </div>
                        <div className="space-y-2">
                          <TextField label="Deadline" type="date" min={todayISO()} value={row.due_date} onChange={(e) => change(row.key, { due_date: e.target.value })} error={f.due_date} />
                          {row.due_date && <TimeField12 label="Deadline time" value={row.due_time} onChange={(v) => change(row.key, { due_time: v })} required />}
                        </div>
                      </div>
                      {person.can_require_response && (
                        <CheckboxField
                          label="Response required before checkout"
                          hint="The employee must respond to this task before they can check out."
                          checked={row.requires_response}
                          onChange={(e) => change(row.key, { requires_response: e.target.checked })}
                        />
                      )}
                    </fieldset>
                  );
                })}
                <Button variant="secondary" icon={<Plus className="h-4 w-4" />} disabled={save.pending || rows.length >= MAX_TASKS} onClick={() => setRows((all) => [...all, newRow()])}>
                  Add task
                </Button>
                {rows.length >= MAX_TASKS && <p className="text-body-sm text-on-surface-variant">You can assign {MAX_TASKS} tasks at a time.</p>}
              </>
            )}
          </form>
        )}
      </div>
    </Modal>
  );
}
