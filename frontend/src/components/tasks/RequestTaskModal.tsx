"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { CheckboxField, SelectField, TextAreaField, TextField, TimeField12 } from "@/components/ui/Field";
import { Modal, useToast } from "@/components/ui/Overlay";
import { Alert, FormError } from "@/components/ui/States";
import { EmployeeSearch } from "@/components/employees/EmployeeSearch";
import { api } from "@/lib/api";
import { humanize, istToISO, todayISO } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import type { Colleague, TaskRequest } from "@/lib/types";
import { PRIORITIES } from "./TaskBadges";

const EMPTY_FORM = {
  title: "",
  description: "",
  priority: "MEDIUM",
  start_date: "",
  start_time: "09:00",
  due_date: "",
  due_time: "17:00",
  requires_response: true,
};

/**
 * Employee A asks colleague B to take on a task.
 *
 * The colleague is chosen from the department-scoped autocomplete. Nothing is assigned here:
 * the request is sent to B's reporting manager, and only their approval creates the task.
 */
export function RequestTaskModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (request: TaskRequest) => void;
}) {
  const toast = useToast();
  const [query, setQuery] = useState("");
  const [colleague, setColleague] = useState<Colleague | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const save = useAction();

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setColleague(null);
    setForm(EMPTY_FORM);
    save.setError(undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!colleague) return;
    const created = await save.run(() =>
      api<TaskRequest>("/api/tasks/requests/", {
        body: {
          employee_id: colleague.id,
          title: form.title,
          description: form.description,
          priority: form.priority,
          start_date: form.start_date ? istToISO(form.start_date, form.start_time) : null,
          due_date: form.due_date ? istToISO(form.due_date, form.due_time) : null,
          requires_response: form.requires_response,
        },
      }),
    );
    if (created) {
      toast(`Request sent. ${colleague.full_name}'s manager must approve it.`);
      onCreated(created);
    }
  }

  const f = save.error?.fields ?? {};

  return (
    <Modal
      open={open}
      size="lg"
      title="Request a task for a colleague"
      description="Your colleague's manager approves the request before it becomes a task."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={save.pending}>
            Cancel
          </Button>
          <Button type="submit" form="request-task-form" loading={save.pending} disabled={!colleague || !form.title.trim()}>
            Send request
          </Button>
        </>
      }
    >
      <form id="request-task-form" onSubmit={onSubmit} className="space-y-4" noValidate>
        <FormError error={save.error} />

        <div className="space-y-1.5">
          <EmployeeSearch
            label="Colleague"
            value={query}
            onChange={(value) => {
              setQuery(value);
              setColleague(null);
            }}
            onSelect={(employee) => {
              setColleague(employee);
              setQuery(employee.full_name);
            }}
          />
          {f.employee_id && <p className="text-body-sm text-error">{f.employee_id[0]}</p>}
        </div>

        {colleague ? (
          <div className="rounded-lg border border-primary-container/30 bg-primary-container/10 px-4 py-3 text-sm" data-testid="request-colleague">
            <p className="font-medium text-primary">{colleague.full_name}</p>
            <p className="text-on-surface-variant">
              {colleague.employee_code}
              {colleague.designation && ` · ${colleague.designation.name}`}
              {colleague.department && ` · ${colleague.department.name}`}
            </p>
          </div>
        ) : (
          <Alert tone="info">
            Only colleagues in your own department are listed. Their reporting manager approves the request.
          </Alert>
        )}

        <TextField
          label="Title"
          value={form.title}
          onChange={(event) => setForm({ ...form, title: event.target.value })}
          error={f.title}
          required
          maxLength={200}
        />
        <TextAreaField
          label="Description"
          value={form.description}
          onChange={(event) => setForm({ ...form, description: event.target.value })}
          error={f.description}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            label="Priority"
            value={form.priority}
            onChange={(event) => setForm({ ...form, priority: event.target.value })}
            error={f.priority}
          >
            {PRIORITIES.map((priority) => (
              <option key={priority} value={priority}>
                {humanize(priority)}
              </option>
            ))}
          </SelectField>
          <div className="space-y-3">
            <div className="space-y-1">
              <TextField
                label="Start date"
                type="date"
                min={todayISO()}
                value={form.start_date}
                onChange={(event) => setForm({ ...form, start_date: event.target.value })}
                error={f.start_date}
              />
              <TimeField12
                label="Start time"
                value={form.start_time}
                onChange={(value) => setForm({ ...form, start_time: value })}
                error={f.start_date}
                required
              />
            </div>
            <div className="space-y-1">
              <TextField
                label="Due date"
                type="date"
                min={todayISO()}
                value={form.due_date}
                onChange={(event) => setForm({ ...form, due_date: event.target.value })}
                error={f.due_date}
              />
              <TimeField12
                label="Due time"
                value={form.due_time}
                onChange={(value) => setForm({ ...form, due_time: value })}
                error={f.due_date}
                required
              />
            </div>
          </div>
        </div>
        <CheckboxField
          label="Response required before checkout"
          hint="Once approved, the colleague must respond to this task before they can check out."
          checked={form.requires_response}
          onChange={(event) => setForm({ ...form, requires_response: event.target.checked })}
        />
      </form>
    </Modal>
  );
}
