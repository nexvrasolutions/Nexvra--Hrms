"use client";

import { useState } from "react";
import { EmployeeSearch } from "@/components/employees/EmployeeSearch";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { FilterSelect, SearchInput } from "@/components/ui/Field";
import { ListTodo, X } from "@/components/ui/icons";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui/States";
import { PAGE_SIZE, Pagination, TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, humanize } from "@/lib/format";
import { useDebounced, useResource } from "@/lib/hooks";
import type { Department, Paginated, Task, TaskSummary } from "@/lib/types";
import { PRIORITIES, PriorityBadge, TaskStatusBadge, handleOf } from "./TaskBadges";

const STATUS_FILTERS = ["OPEN", "PENDING", "IN_PROGRESS", "PAUSED", "OVERDUE", "COMPLETED", "CANCELLED"];
// Finished tasks from colleagues that count for performance only after this person's review.
const TO_VALIDATE = "TO_VALIDATE";
const VIEW_OTHERS = ["tasks.view_all", "tasks.view_team"];
const DATES = {
  assigned: { label: "Assigned date", from: "assigned_from", to: "assigned_to_date" },
  due: { label: "Deadline", from: "due_from", to: "due_to" },
  completed: { label: "Completed date", from: "completed_from", to: "completed_to" },
} as const;
const TOTALS = ["total", "PENDING", "IN_PROGRESS", "PAUSED", "COMPLETED", "CANCELLED", "OVERDUE"] as const;
const DATE_CLASS = "h-10 rounded-lg border border-surface-container-high bg-surface-container-lowest px-2 text-sm text-on-surface";

type Group = "department" | "employee";
type Scope = { mine?: true; team?: true; assigned_by_me?: true; employee?: number };
type Params = Record<string, string | number | true | undefined>;
const EMPTY = { search: "", assigner: "", status: "", priority: "", department: "", employee: null as { id: number; name: string } | null, dates: "assigned" as keyof typeof DATES, from: "", to: "" };
type Filters = typeof EMPTY;

function Totals({ group, params, onPick }: { group: Group; params: Params; onPick: (row: TaskSummary["results"][number]) => void }) {
  const { data, error, loading, reload } = useResource<TaskSummary>("/api/tasks/summary/", { ...params, group });
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data || data.group !== group) return <SkeletonRows />;
  return (
    <section aria-label={`Totals by ${group}`} aria-busy={loading} className="border-b border-surface-container-high/40">
      <Table>
        <THead>
          <Th>{humanize(group)}</Th>
          {TOTALS.map((k) => <Th key={k} className="text-right">{humanize(k)}</Th>)}
        </THead>
        <TBody>
          {data.results.map((row) => (
            <tr key={row.id ?? 0}>
              <Td>
                <button className="font-medium text-primary hover:underline" onClick={() => onPick(row)}>{row.name ?? "No department"}</button>
                {row.employee_code && <span className="ml-2 font-code-mono text-code-mono text-outline">{row.employee_code}</span>}
              </Td>
              {TOTALS.map((k) => <Td key={k} className="text-right">{row[k]}</Td>)}
            </tr>
          ))}
        </TBody>
      </Table>
      <p className="px-5 py-2 text-xs text-on-surface-variant">Each task counts once, for the employee who has it now. Overdue tasks are also counted in their own status.</p>
    </section>
  );
}

/** Tasks with filters. `scope` fixes whose tasks are listed; the server decides what the viewer may see. */
export function TaskTable({
  title,
  description,
  scope = {},
  monitor = false,
  initial,
  onOpen,
  version = 0,
}: {
  title: string;
  description?: string;
  scope?: Scope;
  /** Several people's tasks: offers the employee and department filters and the totals. */
  monitor?: boolean;
  initial?: Partial<Pick<Filters, "status" | "department">>;
  onOpen: (id: number) => void;
  version?: number;
}) {
  const { can } = useAuth();
  const canReview = can("tasks.manage") || can("tasks.approve_team");
  const [filters, setFilters] = useState<Filters>({ ...EMPTY, ...initial });
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState<Group | "">("");
  const [page, setPage] = useState(1);
  const set = (patch: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    setPage(1);
  };
  const departments = useResource<Paginated<Department>>(monitor ? "/api/departments/" : null, { page_size: 100 });
  const search = useDebounced(filters.search.trim());
  const assigner = useDebounced(filters.assigner.trim());
  const params: Params = {
    ...scope,
    ...(filters.employee && { employee: filters.employee.id }),
    search,
    assigner,
    status: filters.status,
    priority: filters.priority,
    department: filters.department,
    [DATES[filters.dates].from]: filters.from,
    [DATES[filters.dates].to]: filters.to,
    v: version,
  };
  const { data, error, loading, reload } = useResource<Paginated<Task>>("/api/tasks/", { ...params, page, page_size: PAGE_SIZE });
  const showAssignee = !scope.mine;
  const dirty = Object.keys(EMPTY).some((k) => k !== "dates" && filters[k as keyof Filters] !== EMPTY[k as keyof Filters]);

  return (
    <Card>
      <CardHeader title={title} description={description} />
      <div role="group" aria-label="Task filters" className="flex flex-wrap items-center gap-2 border-b border-surface-container-high/40 p-4">
        <SearchInput label={showAssignee ? "Search tasks or people" : "Search tasks"} value={filters.search} onChange={(e) => set({ search: e.target.value })} />
        {!scope.assigned_by_me && <SearchInput label="Assigned by" value={filters.assigner} onChange={(e) => set({ assigner: e.target.value })} />}
        {monitor && (filters.employee ? (
          <span className="flex h-10 items-center gap-2 rounded-lg border border-primary-container/30 bg-primary-container/10 pl-3 pr-1 text-sm text-primary" data-testid="employee-filter">
            {filters.employee.name}
            <button type="button" aria-label="Remove employee filter" className="rounded p-1.5 hover:bg-surface-container-high" onClick={() => set({ employee: null })}>
              <X className="h-4 w-4" />
            </button>
          </span>
        ) : (
          <EmployeeSearch
            className="w-full sm:w-64"
            label="Employee"
            placeholder="Employee name or ID"
            endpoint="/api/tasks/people/"
            perms={VIEW_OTHERS}
            emptyText="No employee found."
            value={query}
            onChange={setQuery}
            onSelect={(e) => { setQuery(""); set({ employee: { id: e.id, name: e.full_name } }); }}
          />
        ))}
        {monitor && (
          <FilterSelect label="Department" value={filters.department} onChange={(e) => set({ department: e.target.value })}>
            <option value="">All departments</option>
            {departments.data?.results.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            <option value="none">No department</option>
          </FilterSelect>
        )}
        <FilterSelect label="Status" value={filters.status} onChange={(e) => set({ status: e.target.value })}>
          <option value="">All statuses</option>
          {STATUS_FILTERS.map((s) => (
            <option key={s} value={s}>{s === "OPEN" ? "Open (not finished)" : humanize(s)}</option>
          ))}
          {canReview && monitor && <option value={TO_VALIDATE}>Waiting for my quality review</option>}
        </FilterSelect>
        <FilterSelect label="Priority" value={filters.priority} onChange={(e) => set({ priority: e.target.value })}>
          <option value="">All priorities</option>
          {PRIORITIES.map((p) => <option key={p} value={p}>{humanize(p)}</option>)}
        </FilterSelect>
        <FilterSelect label="Date type" value={filters.dates} onChange={(e) => set({ dates: e.target.value as Filters["dates"] })}>
          {Object.entries(DATES).map(([value, d]) => <option key={value} value={value}>{d.label}</option>)}
        </FilterSelect>
        <input type="date" aria-label="From" max={filters.to || undefined} value={filters.from} onChange={(e) => set({ from: e.target.value })} className={DATE_CLASS} />
        <input type="date" aria-label="To" min={filters.from || undefined} value={filters.to} onChange={(e) => set({ to: e.target.value })} className={DATE_CLASS} />
        {monitor && (
          <FilterSelect label="Totals" value={group} onChange={(e) => setGroup(e.target.value as Group | "")}>
            <option value="">No totals</option>
            <option value="department">Totals by department</option>
            <option value="employee">Totals by employee</option>
          </FilterSelect>
        )}
        {dirty && <Button size="sm" variant="secondary" onClick={() => { setQuery(""); set(EMPTY); }}>Clear filters</Button>}
      </div>
      {group && (
        <Totals
          group={group}
          params={params}
          onPick={(row) => set(group === "employee" ? { employee: { id: row.id!, name: row.name ?? "" } } : { department: row.id === null ? "none" : String(row.id) })}
        />
      )}
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading && !data ? (
        <SkeletonRows />
      ) : !data?.results.length ? (
        <EmptyState icon={<ListTodo className="h-5 w-5" />} title="No tasks" description={scope.mine && !dirty ? "Tasks assigned to you appear here." : "No tasks match these filters."} />
      ) : (
        <>
          <Table>
            <THead>
              <Th>Task</Th>
              {showAssignee && <Th>Assigned to</Th>}
              <Th>Status</Th>
              <Th>Deadline</Th>
              <Th>Assigned</Th>
              <Th>Completed</Th>
              <Th>Priority</Th>
              <Th>Category</Th>
              <Th>Response</Th>
              <Th>Updated</Th>
            </THead>
            <TBody>
              {data.results.map((t) => (
                <tr key={t.id} className="cursor-pointer hover:bg-surface-container" onClick={() => onOpen(t.id)}>
                  <Td className="max-w-xs whitespace-normal">
                    <button className="text-left font-medium text-primary hover:underline" onClick={(e) => { e.stopPropagation(); onOpen(t.id); }}>
                      {t.title}
                    </button>
                    <p className="text-xs text-on-surface-variant">by {t.assigned_by ? handleOf(t.assigned_by) : "—"}{t.assigned_by?.department && ` · ${t.assigned_by.department}`}</p>
                    {t.is_blocking && <Badge tone="amber">Response needed before checkout</Badge>}
                  </Td>
                  {showAssignee && (
                    <Td>
                      {t.assigned_to ? (
                        <>
                          <span className="font-medium text-primary">{t.assigned_to.full_name}</span>
                          <span className="ml-2 font-code-mono text-code-mono text-outline">{t.assigned_to.employee_code}</span>
                          <p className="text-xs text-on-surface-variant">{t.assigned_to.department ?? "No department"}</p>
                          {!!t.previous_assignees?.length && <p className="text-xs text-on-surface-variant">Before: {t.previous_assignees.map((p) => p.full_name).join(", ")}</p>}
                        </>
                      ) : (
                        <span className="text-on-surface-variant">Unassigned</span>
                      )}
                    </Td>
                  )}
                  <Td>
                    <TaskStatusBadge task={t} />
                  </Td>
                  <Td>{t.due_date ? fmtDateTime(t.due_date) : "—"}</Td>
                  <Td>{fmtDateTime(t.assigned_at ?? t.created_at)}</Td>
                  <Td>{t.completed_at ? fmtDateTime(t.completed_at) : "—"}</Td>
                  <Td>
                    <PriorityBadge priority={t.priority} />
                  </Td>
                  <Td>{t.category?.name ?? <span className="text-outline">—</span>}</Td>
                  <Td className="max-w-[16rem] truncate" title={t.response || undefined}>
                    {t.response ? t.response : <span className="text-outline">—</span>}
                  </Td>
                  <Td>{fmtDateTime(t.updated_at)}</Td>
                </tr>
              ))}
            </TBody>
          </Table>
          <Pagination page={page} pageSize={PAGE_SIZE} count={data.count} onPage={setPage} />
        </>
      )}
    </Card>
  );
}
