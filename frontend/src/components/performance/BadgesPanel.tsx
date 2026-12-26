"use client";

import { useState, type FormEvent } from "react";
import { Pencil, Plus, Trash2 } from "@/components/ui/icons";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { CheckboxField, SelectField, TextAreaField, TextField } from "@/components/ui/Field";
import { Modal, useToast } from "@/components/ui/Overlay";
import { EmptyState, ErrorState, FormError, SkeletonRows } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction, useResource } from "@/lib/hooks";
import { measure, withUnit, type BadgeCategories, type BadgeCategory, type Figures } from "@/lib/performance";
import type { Paginated, TaskCategory } from "@/lib/types";

type Draft = { id: number | null; name: string; description: string; is_active: boolean; criteria: { metric: string; op: "min" | "max"; value: string }[] };

function BadgeForm({ draft: initial, metrics, onClose, onSaved }: { draft: Draft; metrics: BadgeCategories["metrics"]; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const save = useAction();
  const [draft, setDraft] = useState(initial);
  const f = save.error?.fields ?? {};
  const setRow = (i: number, change: Partial<Draft["criteria"][number]>) =>
    setDraft((d) => ({ ...d, criteria: d.criteria.map((c, n) => (n === i ? { ...c, ...change } : c)) }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const body = {
      name: draft.name,
      description: draft.description,
      is_active: draft.is_active,
      criteria: draft.criteria.map((c) => ({ ...c, value: c.value.trim() === "" ? null : Number(c.value) })),
    };
    const path = draft.id ? `/api/performance/categories/${draft.id}/` : "/api/performance/categories/";
    if (await save.run(() => api(path, { method: draft.id ? "PATCH" : "POST", body }))) {
      toast("Badge saved.");
      onSaved();
    }
  }

  return (
    <Modal
      open
      size="lg"
      title={draft.id ? "Edit badge" : "New badge"}
      description="Changes apply to months finished or recalculated from now on. Badges already earned stay as they are."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={save.pending}>Cancel</Button>
          <Button type="submit" form="badge-form" loading={save.pending}>Save</Button>
        </>
      }
    >
      <form id="badge-form" onSubmit={submit} className="space-y-4" noValidate>
        <FormError error={save.error} />
        <TextField label="Name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} error={f.name} required maxLength={60} />
        <TextAreaField label="Description" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} error={f.description} />
        <fieldset className="space-y-3">
          <legend className="font-label-sm text-label-sm uppercase text-on-surface-variant">All of these must be met</legend>
          {draft.criteria.map((c, i) => (
            <div key={i} className="grid grid-cols-[1fr_auto] items-end gap-2 sm:grid-cols-[1fr_8rem_6rem_auto]">
              <SelectField className="col-span-2 sm:col-span-1" label={`Figure ${i + 1}`} value={c.metric} onChange={(e) => setRow(i, { metric: e.target.value })}>
                {metrics.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
              </SelectField>
              <SelectField label="Rule" value={c.op} onChange={(e) => setRow(i, { op: e.target.value as "min" | "max" })}>
                <option value="min">At least</option>
                <option value="max">At most</option>
              </SelectField>
              <TextField label="Value" type="number" step="any" value={c.value} onChange={(e) => setRow(i, { value: e.target.value })} />
              <Button variant="ghost" aria-label={`Remove figure ${i + 1}`} icon={<Trash2 className="h-4 w-4" />} disabled={draft.criteria.length === 1} onClick={() => setDraft((d) => ({ ...d, criteria: d.criteria.filter((_, n) => n !== i) }))} />
            </div>
          ))}
          {f.criteria && <p className="text-body-sm text-error" role="alert">{[f.criteria].flat().join(" ")}</p>}
          <Button size="sm" variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={() => setDraft((d) => ({ ...d, criteria: [...d.criteria, { metric: metrics[0].key, op: "min", value: "" }] }))}>
            Add figure
          </Button>
        </fieldset>
        <CheckboxField label="In use" hint="A badge that is not in use is no longer awarded. Its history stays." checked={draft.is_active} onChange={(e) => setDraft({ ...draft, is_active: e.target.checked })} />
      </form>
    </Modal>
  );
}

function TaskCategories() {
  const { can } = useAuth();
  const toast = useToast();
  const action = useAction();
  const { data, error, reload } = useResource<Paginated<TaskCategory>>("/api/tasks/categories/", { page_size: 100 });
  const [name, setName] = useState("");
  const manage = can("tasks.manage");

  async function send(path: string, method: string, body: unknown, message: string) {
    if (await action.run(() => api(`/api/tasks/categories/${path}`, { method, body }))) {
      toast(message);
      setName("");
      reload();
    }
  }

  return (
    <Card>
      <CardHeader title="Task categories" description="Used when tasks are assigned, for category statistics and the Task Specialist badge." />
      <div className="space-y-4 p-5">
        {manage && (
          <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); void send("", "POST", { name }, "Category added."); }}>
            <TextField className="flex-1 sm:max-w-sm" label="New category" value={name} onChange={(e) => setName(e.target.value)} error={action.error?.fields.name ?? action.error?.message} maxLength={60} />
            <Button type="submit" disabled={!name.trim()} loading={action.pending}>Add</Button>
          </form>
        )}
        {error ? (
          <ErrorState error={error} onRetry={reload} />
        ) : data?.results.length === 0 ? (
          <EmptyState title="No task categories yet" />
        ) : (
          <ul className="divide-y divide-surface-container-high/40">
            {data?.results.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-3 py-2">
                <span className="text-body-md text-on-surface">{c.name} {!c.is_active && <Badge>Not in use</Badge>}</span>
                {manage && (
                  <Button size="sm" variant="secondary" disabled={action.pending} onClick={() => void send(`${c.id}/`, "PATCH", { is_active: !c.is_active }, "Category updated.")}>
                    {c.is_active ? "Stop using" : "Use again"}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

export function BadgesPanel() {
  const { can } = useAuth();
  const { data, error, reload } = useResource<BadgeCategories>("/api/performance/categories/", { page_size: 100 });
  const [draft, setDraft] = useState<Draft | null>(null);
  const manage = can("performance.manage");
  const edit = (c: BadgeCategory) => setDraft({ ...c, criteria: c.criteria.map((i) => ({ ...i, value: String(i.value) })) });

  if (error) return <Card><ErrorState error={error} onRetry={reload} /></Card>;
  if (!data) return <Card><SkeletonRows /></Card>;
  const label = (key: string) => data.metrics.find((m) => m.key === key);
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader title="How the score works" />
        <div className="space-y-2 p-5 text-body-md text-on-surface">
          <p>
            The score (0 to 100) is a weighted average:{" "}
            {Object.entries(data.score_weights).map(([k, w]) => `${measure(k as keyof Figures).label} ${w}%`).join(", ")}.
          </p>
          <p>Complex tasks weigh more. Working hours and the number of tasks are not part of it. Approved leave, holidays and weekly offs are never counted against anyone. A figure without data is left out, never guessed.</p>
        </div>
      </Card>
      <Card>
        <CardHeader
          title="Badges and criteria"
          description="Awarded once a month, after the month is finished. The history of each person is on their monitoring sheet."
          actions={manage && (
            <Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setDraft({ id: null, name: "", description: "", is_active: true, criteria: [{ metric: "score", op: "min", value: "90" }] })}>
              New badge
            </Button>
          )}
        />
        <ul className="grid gap-4 p-5 md:grid-cols-2">
          {data.results.map((c) => (
            <li key={c.id} className="rounded-lg border border-surface-container-high p-4" data-testid={`badge-${c.code}`}>
              <div className="flex items-start justify-between gap-3">
                <h3 className="font-headline-sm text-headline-sm text-primary">{c.name} {!c.is_active && <Badge>Not in use</Badge>}</h3>
                {manage && <Button size="sm" variant="ghost" icon={<Pencil className="h-4 w-4" />} aria-label={`Edit ${c.name}`} onClick={() => edit(c)} />}
              </div>
              <p className="mt-1 text-body-md text-on-surface-variant">{c.description}</p>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-body-md text-on-surface">
                {c.criteria.map((i) => (
                  <li key={`${i.metric}-${i.op}`}>{label(i.metric)?.label}: {i.op === "min" ? "at least" : "at most"} {withUnit(i.value, label(i.metric)?.unit ?? "")}</li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </Card>
      <TaskCategories />
      {draft && <BadgeForm draft={draft} metrics={data.metrics} onClose={() => setDraft(null)} onSaved={() => { setDraft(null); reload(); }} />}
    </div>
  );
}
