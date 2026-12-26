"use client";

import { ListTodo, Plus } from "@/components/ui/icons";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AssignTaskModal } from "@/components/tasks/AssignTaskModal";
import { RequestTaskModal } from "@/components/tasks/RequestTaskModal";
import { TaskRequestsPanel } from "@/components/tasks/TaskRequestsPanel";
import { PRIORITIES, PriorityBadge, TaskStatusBadge, handleOf } from "@/components/tasks/TaskBadges";
import { TaskDetailModal } from "@/components/tasks/TaskDetailModal";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader, PageHeader } from "@/components/ui/Display";
import { FilterSelect, SearchInput } from "@/components/ui/Field";
import { Tabs } from "@/components/ui/Overlay";
import { EmptyState, ErrorState, Loading, NoAccess, SkeletonRows } from "@/components/ui/States";
import { PAGE_SIZE, Pagination, TBody, THead, Table, Td, Th } from "@/components/ui/Table";
import { useAuth } from "@/lib/auth";
import { fmtDateTime, humanize } from "@/lib/format";
import { useResource } from "@/lib/hooks";
import type { Paginated, Task } from "@/lib/types";

type Tab = "mine" | "team" | "assigned" | "all" | "requests";
const TITLES = { mine: "Tasks assigned to me", team: "My team's tasks", assigned: "Tasks I assigned", all: "All tasks", requests: "" };
const STATUS_FILTERS = ["OPEN", "PENDING", "IN_PROGRESS", "OVERDUE", "COMPLETED", "CANCELLED"];
// Finished tasks from colleagues that count for performance only after this person's review.
const TO_VALIDATE = "TO_VALIDATE";

function TaskTable({ tab, onOpen, version }: { tab: Tab; onOpen: (id: number) => void; version: number }) {
  const { can } = useAuth();
  const canReview = can("tasks.manage") || can("tasks.approve_team");
  const [status, setStatus] = useState(tab === "mine" ? "OPEN" : "");
  const [priority, setPriority] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const { data, error, loading, reload } = useResource<Paginated<Task>>("/api/tasks/", {
    mine: tab === "mine" || undefined,
    team: tab === "team" || undefined,
    assigned_by_me: tab === "assigned" || undefined,
    status,
    priority,
    search,
    page,
    page_size: PAGE_SIZE,
    v: version,
  });
  const showAssignee = tab !== "mine";

  return (
    <Card>
      <CardHeader
        title={TITLES[tab]}
        actions={
          <>
            {showAssignee && <SearchInput label="Search tasks or people" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} />}
            <FilterSelect label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
              <option value="">All statuses</option>
              {STATUS_FILTERS.map((s) => (
                <option key={s} value={s}>
                  {s === "OPEN" ? "Open (pending or in progress)" : humanize(s)}
                </option>
              ))}
              {canReview && (tab === "team" || tab === "all") && <option value={TO_VALIDATE}>Waiting for my quality review</option>}
            </FilterSelect>
            <FilterSelect label="Priority" value={priority} onChange={(e) => { setPriority(e.target.value); setPage(1); }}>
              <option value="">All priorities</option>
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {humanize(p)}
                </option>
              ))}
            </FilterSelect>
          </>
        }
      />
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading && !data ? (
        <SkeletonRows />
      ) : !data?.results.length ? (
        <EmptyState icon={<ListTodo className="h-5 w-5" />} title="No tasks" description={tab === "mine" ? "Tasks assigned to you appear here." : "No tasks match these filters."} />
      ) : (
        <>
          <Table>
            <THead>
              <Th>Task</Th>
              {showAssignee && <Th>Assigned to</Th>}
              <Th>Category</Th>
              <Th>Priority</Th>
              <Th>Deadline</Th>
              <Th>Status</Th>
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
                        </>
                      ) : (
                        <span className="text-on-surface-variant">Unassigned</span>
                      )}
                    </Td>
                  )}
                  <Td>{t.category?.name ?? <span className="text-outline">—</span>}</Td>
                  <Td>
                    <PriorityBadge priority={t.priority} />
                  </Td>
                  <Td>{t.due_date ? fmtDateTime(t.due_date) : "—"}</Td>
                  <Td>
                    <TaskStatusBadge task={t} />
                  </Td>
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

function TasksContent() {
  const { me, can } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [assigning, setAssigning] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [version, setVersion] = useState(0);
  const manage = can("tasks.manage");
  // Direct assignment to anybody in the company (the server decides who may do it).
  const canAssign = manage || can("tasks.assign");
  // Employees may ask a colleague to take on work; their manager decides (see the backend).
  const canRequest = can("tasks.assign_peer");
  const canApprove = can("tasks.approve_team") || can("tasks.manage");
  const [requestView, setRequestView] = useState<"to_approve" | "made">(canApprove ? "to_approve" : "made");
  const tabs = [
    ...(me?.employee ? [{ value: "mine" as Tab, label: "My tasks" }] : []),
    ...(can("tasks.view_team") && !can("tasks.view_all") ? [{ value: "team" as Tab, label: "Team tasks" }] : []),
    ...(canAssign ? [{ value: "assigned" as Tab, label: "Assigned by me" }] : []),
    ...(can("tasks.view_all") ? [{ value: "all" as Tab, label: "All tasks" }] : []),
    ...(canRequest || canApprove ? [{ value: "requests" as Tab, label: "Task requests" }] : []),
  ];
  const requested = params.get("tab") as Tab | null;
  const focusRequest = Number(params.get("request")) || null;
  const [tab, setTab] = useState<Tab>(
    tabs.find((t) => t.value === requested)?.value ??
      (focusRequest ? "requests" : undefined) ??
      (manage ? "all" : tabs[0]?.value) ??
      "mine",
  );
  const openTask = Number(params.get("task")) || null;

  function setTaskParam(id: number | null) {
    const next = new URLSearchParams(params.toString());
    if (id) next.set("task", String(id));
    else next.delete("task");
    router.replace(`${pathname}${next.size ? `?${next}` : ""}`, { scroll: false });
  }

  if (tabs.length === 0) return <NoAccess />;
  return (
    <>
      <PageHeader
        title="Tasks"
        description={manage ? "Assign work to employees and follow their responses." : canAssign ? "Your tasks, and the tasks you give to colleagues." : "Tasks assigned to you."}
        actions={
          <>
            {canRequest && (
              <Button variant={canAssign ? "secondary" : "primary"} icon={<Plus className="h-4 w-4" />} onClick={() => setRequesting(true)}>
                Request a task
              </Button>
            )}
            {canAssign && (
              <Button icon={<Plus className="h-4 w-4" />} onClick={() => setAssigning(true)}>
                Assign tasks
              </Button>
            )}
          </>
        }
      />
      {tabs.length > 1 && <Tabs tabs={tabs} value={tab} onChange={setTab} />}
      {tab === "requests" ? (
        <TaskRequestsPanel
          version={version}
          focusId={focusRequest}
          view={requestView}
          onViewChange={setRequestView}
          onOpenTask={setTaskParam}
          onChanged={() => setVersion((v) => v + 1)}
        />
      ) : (
        <TaskTable key={tab} tab={tab} onOpen={setTaskParam} version={version} />
      )}
      <AssignTaskModal
        open={assigning}
        onClose={() => setAssigning(false)}
        onAssigned={() => setVersion((v) => v + 1)}
      />
      <RequestTaskModal
        open={requesting}
        onClose={() => setRequesting(false)}
        onCreated={() => {
          setRequesting(false);
          setVersion((v) => v + 1);
          setRequestView("made");
          setTab("requests");
        }}
      />
      <TaskDetailModal taskId={openTask} onClose={() => setTaskParam(null)} onChanged={() => setVersion((v) => v + 1)} />
    </>
  );
}

export default function TasksPage() {
  return (
    <Suspense fallback={<Loading />}>
      <TasksContent />
    </Suspense>
  );
}
