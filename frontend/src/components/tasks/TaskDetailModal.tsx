"use client";

import { Bell, CheckCircle2, Pencil, Play, Users, XCircle } from "@/components/ui/icons";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Badge, DetailList } from "@/components/ui/Display";
import { SelectField, TextAreaField, TextField } from "@/components/ui/Field";
import { ConfirmDialog, Modal, useToast } from "@/components/ui/Overlay";
import { Alert, ErrorState, Loading } from "@/components/ui/States";
import { api } from "@/lib/api";
import { fmtDateTime, fmtTime, humanize, istToISO } from "@/lib/format";
import { useAction, useResource } from "@/lib/hooks";
import { TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { duration } from "@/lib/performance";
import type { Paginated, Task, TaskCategory, TaskHistoryEntry } from "@/lib/types";
import { COMPLEXITIES, PRIORITIES, PriorityBadge, TaskStatusBadge, handleOf } from "./TaskBadges";
import { ReassignTask } from "./ReassignTask";

/** Only recorded events count; a task without them says so instead of showing a guess. */
function workTime(task: Task) {
  const t = task.work_time;
  if (!t || t.status === "UNAVAILABLE") return task.status === "PENDING" ? "Not started" : "Unavailable (no work time was recorded)";
  return `${duration(t.seconds)}${t.status === "PARTIAL" ? " (incomplete record)" : ""}`;
}

function changeText({ field, from, to }: TaskHistoryEntry["changes"][number]) {
  const show = (v: unknown) =>
    v === null || v === "" ? "empty" : typeof v === "boolean" ? (v ? "yes" : "no") : /_date$/.test(field) ? fmtDateTime(String(v)) : field === "priority" || field === "complexity" || field === "review_status" || field === "status" ? humanize(String(v)) : String(v);
  return `${field === "assigned_to" ? "Employee" : humanize(field)}: ${show(from)} → ${show(to)}`;
}

const END_REASON = {
  "": "Still working",
  PAUSED: "Paused",
  COMPLETED: "Completed",
  CANCELLED: "Task cancelled",
  CHECKOUT: "Checked out, or overtime ended",
  DAY_END: "End of the day (no check-out)",
  REASSIGNED: "Given to another employee",
};

function WorkPeriods({ periods }: { periods: NonNullable<Task["work_periods"]> }) {
  if (!periods.length) return null;
  return (
    <section aria-label="Work periods">
      <h3 className="mb-2 text-sm font-semibold text-primary">Work periods</h3>
      <Table>
        <THead><Th>Employee</Th><Th>Period</Th><Th>Counted time</Th><Th>Stopped because</Th></THead>
        <TBody>
          {periods.map((p) => (
            <tr key={p.id}>
              <Td className="!whitespace-normal">{p.employee.full_name}</Td>
              {/* A period never passes midnight: forgotten timers stop at 11:59 PM. */}
              <Td>
                {fmtDateTime(p.started_at)}
                <span className="block text-xs text-on-surface-variant">{p.ended_at ? `to ${fmtTime(p.ended_at)}` : "still running"}</span>
              </Td>
              <Td>{p.seconds === null ? "Unknown (no check-out)" : duration(p.seconds)}</Td>
              <Td className="!whitespace-normal">{END_REASON[p.end_reason]}</Td>
            </tr>
          ))}
        </TBody>
      </Table>
      <p className="mt-1 text-xs text-on-surface-variant">Breaks, meetings and time outside attendance are not counted.</p>
    </section>
  );
}

function Reassignments({ rows }: { rows: NonNullable<Task["reassignments"]> }) {
  if (!rows.length) return null;
  return (
    <section aria-label="Reassignments">
      <h3 className="text-sm font-semibold text-primary">Reassignments</h3>
      <ul className="mt-2 space-y-2">
        {rows.map((r) => (
          <li key={r.id} className="rounded-lg bg-surface-container px-3 py-2 text-sm text-on-surface">
            <p>{r.from?.full_name ?? "—"} → {r.to?.full_name ?? "—"}</p>
            <p className="break-words">Reason: {r.reason}</p>
            <p className="mt-1 text-xs text-on-surface-variant">{r.by ? handleOf(r.by) : "—"} · {fmtDateTime(r.at)}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Who did what with this task, loaded only when somebody wants to see it. */
function TaskHistory({ taskId }: { taskId: number }) {
  const [open, setOpen] = useState(false);
  const { data, error, loading } = useResource<TaskHistoryEntry[]>(open ? `/api/tasks/${taskId}/history/` : null);
  return (
    <section aria-label="History">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="text-sm font-semibold text-primary underline-offset-4 hover:underline">
        {open ? "Hide history" : "Show history"}
      </button>
      {open && error && <p className="mt-1 text-sm text-error">{error.message}</p>}
      {open && loading && <Loading />}
      {open && data && (
        <ol className="mt-2 space-y-2 border-l border-surface-container-high pl-4 text-sm">
          {data.map((entry) => (
            <li key={entry.id}>
              <p className="text-on-surface">
                <span className="font-medium text-primary">{entry.label}</span>
                {entry.by && ` by ${entry.by}`}
              </p>
              {entry.note && <p className="break-words text-xs text-on-surface">{entry.note}</p>}
              {entry.changes.map((change) => (
                <p key={change.field} className="break-words text-xs text-on-surface-variant">{changeText(change)}</p>
              ))}
              <p className="text-xs text-on-surface-variant">{fmtDateTime(entry.at)}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function TaskDetailModal({ taskId, onClose, onChanged }: { taskId: number | null; onClose: () => void; onChanged: () => void }) {
  const toast = useToast();
  const { data: task, error, loading, reload } = useResource<Task>(taskId ? `/api/tasks/${taskId}/` : null);
  const [message, setMessage] = useState("");
  const [editing, setEditing] = useState(false);
  const [edit, setEdit] = useState({ title: "", description: "", priority: "MEDIUM", start_date: "", due_date: "", category: "", complexity: "" });
  const [review, setReview] = useState("");
  const [complexity, setComplexity] = useState("");
  const categories = useResource<Paginated<TaskCategory>>(editing ? "/api/tasks/categories/" : null, { page_size: 100 });
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reassigning, setReassigning] = useState(false);
  const [reason, setReason] = useState("");
  const action = useAction();

  useEffect(() => {
    setMessage("");
    setReview("");
    setComplexity("");
    setEditing(false);
    setCancelOpen(false);
    setReassigning(false);
    setReason("");
    action.setError(undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId]);

  async function act(path: string, body: unknown, done: string) {
    const result = await action.run(() => api<Task>(`/api/tasks/${taskId}/${path}`, { method: "POST", body }));
    if (result) {
      toast(done);
      setMessage("");
      reload();
      onChanged();
    }
    return result;
  }

  async function saveEdit() {
    const startTime = task?.start_date?.slice(11, 16) ?? "00:00";
    const dueTime = task?.due_date?.slice(11, 16) ?? "00:00";
    const result = await action.run(() =>
      api<Task>(`/api/tasks/${taskId}/`, {
        method: "PATCH",
        body: {
          ...edit,
          category: edit.category ? Number(edit.category) : null,
          start_date: edit.start_date ? istToISO(edit.start_date, startTime) : null,
          due_date: edit.due_date ? istToISO(edit.due_date, dueTime) : null,
        },
      }),
    );
    if (result) {
      toast("Task updated.");
      setEditing(false);
      reload();
      onChanged();
    }
  }

  const judge = (outcome: "APPROVED" | "NEEDS_IMPROVEMENT", done: string) =>
    void act("review/", { outcome, note: review, ...(complexity && { complexity }) }, done);

  const open = taskId !== null;
  const isOpen = task && (task.status === "PENDING" || task.status === "IN_PROGRESS");

  return (
    <Modal open={open} size="lg" title={task?.title ?? "Task"} onClose={onClose}>
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading || !task ? (
        <Loading />
      ) : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            <TaskStatusBadge task={task} />
            <PriorityBadge priority={task.priority} />
            {task.category && <Badge>{task.category.name}</Badge>}
            {task.work_time?.running && <Badge tone="lime">Timer running</Badge>}
            {task.is_blocking && <span className="text-xs font-medium text-warning">Response needed before checkout</span>}
          </div>
          {action.error && <Alert>{action.error.message}</Alert>}

          {editing ? (
            <div className="space-y-3 rounded-lg bg-surface-container p-4">
              <TextField label="Title" value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} error={action.error?.fields.title} />
              <TextAreaField label="Description" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} />
              <div className="grid gap-3 sm:grid-cols-2">
                <SelectField label="Priority" value={edit.priority} onChange={(e) => setEdit({ ...edit, priority: e.target.value })}>
                  {PRIORITIES.map((p) => (
                    <option key={p} value={p}>
                      {humanize(p)}
                    </option>
                  ))}
                </SelectField>
                <TextField label="Due date" type="date" value={edit.due_date} onChange={(e) => setEdit({ ...edit, due_date: e.target.value })} />
                <SelectField label="Category" value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })} error={action.error?.fields.category}>
                  <option value="">No category</option>
                  {/* The current category stays selectable even when it is no longer in use. */}
                  {[...(task.category && !categories.data?.results.some((c) => c.is_active && c.id === task.category?.id) ? [task.category] : []), ...(categories.data?.results.filter((c) => c.is_active) ?? [])].map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </SelectField>
                <SelectField label="Complexity" value={edit.complexity} onChange={(e) => setEdit({ ...edit, complexity: e.target.value })}>
                  <option value="">Not set</option>
                  {COMPLEXITIES.map((c) => (
                    <option key={c} value={c}>
                      {humanize(c)}
                    </option>
                  ))}
                </SelectField>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="dark" loading={action.pending} onClick={() => void saveEdit()}>
                  Save changes
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
                  Discard
                </Button>
              </div>
            </div>
          ) : (
            <>
              {task.description && <p className="whitespace-pre-line text-sm text-on-surface">{task.description}</p>}
              <DetailList
                items={[
                  { label: "Assigned to", value: task.assigned_to ? `${task.assigned_to.full_name} (${task.assigned_to.employee_code}${task.assigned_to.username ? ` · @${task.assigned_to.username}` : ""})` : "Unassigned" },
                  ...(task.assigned_to?.department !== undefined ? [{ label: "Department", value: task.assigned_to?.department ?? "No department" }] : []),
                  { label: "Assigned by", value: task.assigned_by ? `${handleOf(task.assigned_by)}${task.assigned_by.department ? ` · ${task.assigned_by.department}` : ""}` : "—" },
                  { label: "Starts", value: task.start_date ? fmtDateTime(task.start_date) : "—" },
                  { label: "Deadline", value: task.due_date ? fmtDateTime(task.due_date) : "—" },
                  { label: "Created", value: fmtDateTime(task.created_at) },
                  ...(task.reassignments?.length ? [{ label: "Assigned to this employee", value: fmtDateTime(task.assigned_at ?? task.created_at) }] : []),
                  { label: "Acknowledged", value: fmtDateTime(task.acknowledged_at) },
                  { label: "Responded", value: fmtDateTime(task.responded_at) },
                  { label: "Completed", value: fmtDateTime(task.completed_at) },
                  { label: "Complexity", value: task.complexity ? humanize(task.complexity) : "Not set" },
                  // Null: the viewer only assigned the task, so working time is not theirs to see.
                  ...(task.work_time === null ? [] : [{ label: "Recorded work time", value: workTime(task) }]),
                  ...(task.review_status ? [{ label: "Quality review", value: `${humanize(task.review_status)}${task.reviewed_by ? ` by ${handleOf(task.reviewed_by)}` : ""}${task.reviewed_at ? `, ${fmtDateTime(task.reviewed_at)}` : ""}${task.review_note ? ` — ${task.review_note}` : ""}` }] : []),
                  // Empty (not null): the viewer may see reviews, and there is none yet.
                  ...(task.needs_validation && task.status === "COMPLETED" && task.review_status === "" ? [{ label: "Quality review", value: "Waiting for HR or the manager. Not counted in performance yet." }] : []),
                  ...(task.cancelled_at ? [{ label: "Cancelled", value: `${fmtDateTime(task.cancelled_at)}${task.cancel_reason ? ` — ${task.cancel_reason}` : ""}` }] : []),
                ]}
              />
            </>
          )}

          <section aria-label="Responses">
            <h3 className="text-sm font-semibold text-primary">Responses</h3>
            {task.responses?.length ? (
              <ul className="mt-2 space-y-2">
                {task.responses.map((r) => (
                  <li key={r.id} className="rounded-lg bg-surface-container px-3 py-2 text-sm">
                    <p className="whitespace-pre-line text-on-surface">{r.message}</p>
                    <p className="mt-1 text-xs text-on-surface-variant">
                      {r.author ? handleOf(r.author) : "—"} · {fmtDateTime(r.created_at)}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-sm text-on-surface-variant">No response yet.</p>
            )}
          </section>

          <WorkPeriods periods={task.work_periods ?? []} />
          <Reassignments rows={task.reassignments ?? []} />

          <TaskHistory key={`${task.id}-${task.updated_at}`} taskId={task.id} />

          {task.is_assignee && isOpen && (
            <div className="space-y-3 border-t border-surface-container-high/40 pt-4">
              <TextAreaField label="Your response" value={message} onChange={(e) => setMessage(e.target.value)} error={action.error?.fields.message ?? action.error?.fields.response} placeholder="Update, answer or acknowledgement" />
              <div className="flex flex-wrap gap-2">
                {task.status === "PENDING" && (
                  <Button size="sm" variant="secondary" icon={<Play className="h-4 w-4" />} loading={action.pending} onClick={() => void act("start/", {}, "Task started.")}>
                    Acknowledge &amp; start
                  </Button>
                )}
                {task.status === "IN_PROGRESS" &&
                  (task.work_time?.running ? (
                    <Button size="sm" variant="secondary" loading={action.pending} onClick={() => void act("pause/", {}, "Work paused.")}>
                      Pause work
                    </Button>
                  ) : (
                    <Button size="sm" variant="secondary" icon={<Play className="h-4 w-4" />} loading={action.pending} onClick={() => void act("resume/", {}, "Work resumed.")}>
                      Resume work
                    </Button>
                  ))}
                <Button size="sm" variant="dark" loading={action.pending} disabled={!message.trim()} onClick={() => void act("respond/", { message }, "Response submitted.")}>
                  Submit response
                </Button>
                <Button size="sm" icon={<CheckCircle2 className="h-4 w-4" />} loading={action.pending} disabled={task.requires_response && !task.responded_at && !message.trim()} onClick={() => void act("complete/", { message }, "Task marked as completed.")}>
                  Mark completed
                </Button>
              </div>
              {task.requires_response && !task.responded_at && <p className="text-xs text-on-surface-variant">A response is required before this task can be completed.</p>}
            </div>
          )}

          {task.can_review && task.status === "COMPLETED" && (
            <section aria-label="Quality review" className="space-y-3 border-t border-surface-container-high/40 pt-4">
              {task.needs_validation && (
                <>
                  <p className="text-sm text-on-surface">A colleague assigned this task. It counts for performance only when you approve it.</p>
                  {!!task.exchanged_tasks && (
                    <Alert tone="warning">
                      These two people assigned tasks to each other: {task.exchanged_tasks} the other way within 90 days. Check that the work is real, and explain an approval in the note.
                    </Alert>
                  )}
                  <SelectField
                    label="Complexity"
                    value={complexity}
                    onChange={(e) => setComplexity(e.target.value)}
                    hint={`Decides how much the task counts.${task.complexity ? ` The assigner chose ${humanize(task.complexity).toLowerCase()}.` : ""}`}
                    error={action.error?.fields.complexity}
                    className="sm:max-w-xs"
                  >
                    <option value="">Choose</option>
                    {COMPLEXITIES.map((c) => (
                      <option key={c} value={c}>
                        {humanize(c)}
                      </option>
                    ))}
                  </SelectField>
                </>
              )}
              <TextAreaField label="Review note" placeholder={task.exchanged_tasks ? "Why does this work count?" : "Optional note for the employee"} value={review} onChange={(e) => setReview(e.target.value)} error={action.error?.fields.note} />
              <div className="flex flex-wrap gap-2">
                <Button size="sm" icon={<CheckCircle2 className="h-4 w-4" />} loading={action.pending} disabled={task.needs_validation && !complexity} onClick={() => judge("APPROVED", "Work approved.")}>
                  Approve quality
                </Button>
                <Button size="sm" variant="secondary" loading={action.pending} disabled={task.needs_validation && !complexity} onClick={() => judge("NEEDS_IMPROVEMENT", "Marked as needing improvement.")}>
                  Needs improvement
                </Button>
              </div>
            </section>
          )}

          {reassigning && (
            <ReassignTask
              task={task}
              onClose={() => setReassigning(false)}
              onDone={() => {
                setReassigning(false);
                reload();
                onChanged();
              }}
            />
          )}

          {(task.can_manage || task.can_reassign) && !editing && !reassigning && (
            <div className="flex flex-wrap gap-2 border-t border-surface-container-high/40 pt-4">
              {task.can_reassign && (
                <Button size="sm" variant="secondary" icon={<Users className="h-4 w-4" />} onClick={() => setReassigning(true)}>
                  Reassign
                </Button>
              )}
              {task.can_manage && (
                <>
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<Pencil className="h-4 w-4" />}
                    onClick={() => {
                      setEdit({ title: task.title, description: task.description, priority: task.priority, start_date: task.start_date?.slice(0, 10) ?? "", due_date: task.due_date?.slice(0, 10) ?? "", category: String(task.category?.id ?? ""), complexity: task.complexity ?? "" });
                      setEditing(true);
                    }}
                  >
                    Edit
                  </Button>
                  <Button size="sm" variant="secondary" icon={<Bell className="h-4 w-4" />} loading={action.pending} onClick={() => void act("remind/", {}, "Reminder sent.")}>
                    Send reminder
                  </Button>
                  <Button size="sm" variant="danger" icon={<XCircle className="h-4 w-4" />} onClick={() => setCancelOpen(true)}>
                    Cancel task
                  </Button>
                </>
              )}
            </div>
          )}
        </div>
      )}
      <ConfirmDialog
        open={cancelOpen}
        title="Cancel this task?"
        message={
          <div className="space-y-3">
            <p>The employee is notified and the task no longer blocks their checkout.</p>
            <TextField label="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
        }
        confirmLabel="Cancel task"
        danger
        pending={action.pending}
        onClose={() => setCancelOpen(false)}
        onConfirm={async () => {
          await act("cancel/", { reason }, "Task cancelled.");
          setCancelOpen(false);
        }}
      />
    </Modal>
  );
}
