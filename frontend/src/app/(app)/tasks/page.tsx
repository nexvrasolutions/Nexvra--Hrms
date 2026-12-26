"use client";

import { Plus } from "@/components/ui/icons";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { AssignTaskModal } from "@/components/tasks/AssignTaskModal";
import { RequestTaskModal } from "@/components/tasks/RequestTaskModal";
import { TaskRequestsPanel } from "@/components/tasks/TaskRequestsPanel";
import { TaskDetailModal } from "@/components/tasks/TaskDetailModal";
import { TaskTable } from "@/components/tasks/TaskTable";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/Display";
import { Tabs } from "@/components/ui/Overlay";
import { Loading, NoAccess } from "@/components/ui/States";
import { useAuth } from "@/lib/auth";

type Tab = "mine" | "team" | "assigned" | "all" | "requests";
const TITLES = { mine: "Tasks assigned to me", team: "My team's tasks", assigned: "Tasks I assigned", all: "All tasks", requests: "" };
const SCOPES = { mine: { mine: true }, team: { team: true }, assigned: { assigned_by_me: true }, all: {} } as const;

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
        <TaskTable
          key={tab}
          title={TITLES[tab]}
          scope={SCOPES[tab]}
          monitor={tab === "team" || tab === "all"}
          initial={{ status: tab === "mine" ? "OPEN" : "", department: tab === "team" || tab === "all" ? (params.get("department") ?? "") : "" }}
          onOpen={setTaskParam}
          version={version}
        />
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
