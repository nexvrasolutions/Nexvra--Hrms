"use client";

import { Check, Inbox, ListTodo, X } from "@/components/ui/icons";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { TextAreaField } from "@/components/ui/Field";
import { Modal, Tabs, useToast } from "@/components/ui/Overlay";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui/States";
import { PAGE_SIZE, Pagination } from "@/components/ui/Table";
import { api } from "@/lib/api";
import { useAction, useResource } from "@/lib/hooks";
import { fmtDateTime, humanize } from "@/lib/format";
import type { Paginated, TaskRequest, TaskRequestStatus } from "@/lib/types";

type View = "to_approve" | "made";

const STATUS_TONE: Record<TaskRequestStatus, "neutral" | "green" | "amber" | "red"> = {
  PENDING: "amber",
  APPROVED: "green",
  REJECTED: "red",
  CANCELLED: "neutral",
};

/**
 * Task requests waiting for the caller's decision, plus the ones the caller sent.
 *
 * Buttons only appear when the server says the caller may act (`can_decide` / `can_cancel`);
 * the backend re-checks every decision, so a tampered request is still refused.
 */
export function TaskRequestsPanel({
  version,
  focusId,
  view,
  onViewChange,
  onOpenTask,
  onChanged,
}: {
  version: number;
  focusId: number | null;
  view: View;
  onViewChange: (view: View) => void;
  onOpenTask: (id: number) => void;
  onChanged: () => void;
}) {
  const [page, setPage] = useState(1);
  const [rejecting, setRejecting] = useState<TaskRequest | null>(null);

  const { data, error, loading, reload } = useResource<Paginated<TaskRequest>>("/api/tasks/requests/", {
    role: view,
    page,
    page_size: PAGE_SIZE,
    v: version,
  });

  return (
    <Card>
      <CardHeader
        title={view === "to_approve" ? "Waiting for your approval" : "Requests you sent"}
        actions={
          <Tabs
            tabs={[
              { value: "to_approve", label: "To approve" },
              { value: "made", label: "Sent" },
            ]}
            value={view}
            onChange={(next) => {
              onViewChange(next);
              setPage(1);
            }}
          />
        }
      />
      {error ? (
        <ErrorState error={error} onRetry={reload} />
      ) : loading && !data ? (
        <SkeletonRows />
      ) : !data?.results.length ? (
        <EmptyState
          icon={view === "to_approve" ? <Inbox className="h-5 w-5" /> : <ListTodo className="h-5 w-5" />}
          title={view === "to_approve" ? "Nothing to approve" : "No requests yet"}
          description={
            view === "to_approve"
              ? "Requests your direct reports receive from colleagues appear here."
              : "Ask a colleague in your department to take on a task and track the decision here."
          }
        />
      ) : (
        <>
          <ul className="divide-y divide-surface-container-high/40">
            {data.results.map((request) => (
              <RequestRow
                key={request.id}
                request={request}
                focused={request.id === focusId}
                onReject={() => setRejecting(request)}
                onOpenTask={onOpenTask}
                onChanged={() => {
                  reload();
                  onChanged();
                }}
              />
            ))}
          </ul>
          <Pagination page={page} pageSize={PAGE_SIZE} count={data.count} onPage={setPage} />
        </>
      )}

      <RejectRequestModal
        request={rejecting}
        onClose={() => setRejecting(null)}
        onRejected={() => {
          setRejecting(null);
          reload();
          onChanged();
        }}
      />
    </Card>
  );
}

function RequestRow({
  request,
  focused,
  onReject,
  onOpenTask,
  onChanged,
}: {
  request: TaskRequest;
  focused: boolean;
  onReject: () => void;
  onOpenTask: (id: number) => void;
  onChanged: () => void;
}) {
  const toast = useToast();
  const approve = useAction();
  const cancel = useAction();

  async function onApprove() {
    const done = await approve.run(() => api<TaskRequest>(`/api/tasks/requests/${request.id}/approve/`, { method: "POST", body: {} }));
    if (done) {
      toast(`Approved. The task is now assigned to ${request.requested_for.full_name}.`);
      onChanged();
    }
  }

  async function onCancel() {
    const done = await cancel.run(() => api<TaskRequest>(`/api/tasks/requests/${request.id}/cancel/`, { method: "POST", body: {} }));
    if (done) {
      toast("Request withdrawn.");
      onChanged();
    }
  }

  return (
    <li
      className={`flex flex-col gap-2 px-space-lg py-space-md sm:flex-row sm:items-start sm:justify-between ${
        focused ? "bg-primary-container/10" : ""
      }`}
      data-testid="task-request-row"
    >
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-label-lg text-label-lg text-on-surface">{request.title}</span>
          <Badge tone={STATUS_TONE[request.status]}>{humanize(request.status)}</Badge>
          <Badge tone="neutral">{humanize(request.priority)}</Badge>
        </div>
        <p className="text-body-sm text-on-surface-variant">
          {request.requested_by?.full_name ?? "Someone"} → {request.requested_for.full_name}
          {request.due_date ? ` · due ${fmtDateTime(request.due_date)}` : ""}
        </p>
        {request.decision_note && (
          <p className="text-body-sm text-on-surface-variant">
            <span className="text-on-surface">Decision:</span> {request.decision_note}
          </p>
        )}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {request.can_decide && (
          <>
            <Button size="sm" icon={<Check className="h-4 w-4" />} loading={approve.pending} onClick={() => void onApprove()}>
              Approve
            </Button>
            <Button size="sm" variant="danger" icon={<X className="h-4 w-4" />} onClick={onReject}>
              Reject
            </Button>
          </>
        )}
        {request.can_cancel && (
          <Button size="sm" variant="secondary" loading={cancel.pending} onClick={() => void onCancel()}>
            Withdraw
          </Button>
        )}
        {request.task_id && (
          <Button size="sm" variant="ghost" onClick={() => onOpenTask(request.task_id as number)}>
            Open task
          </Button>
        )}
      </div>
    </li>
  );
}

function RejectRequestModal({
  request,
  onClose,
  onRejected,
}: {
  request: TaskRequest | null;
  onClose: () => void;
  onRejected: () => void;
}) {
  const [reason, setReason] = useState("");
  const reject = useAction();

  async function submit() {
    if (!request) return;
    const done = await reject.run(() =>
      api<TaskRequest>(`/api/tasks/requests/${request.id}/reject/`, { method: "POST", body: { reason } }),
    );
    if (done) {
      setReason("");
      onRejected();
    }
  }

  return (
    <Modal
      open={request !== null}
      title="Reject this request"
      description={request ? `${request.requested_by?.full_name ?? "A colleague"} asked ${request.requested_for.full_name} to: ${request.title}` : undefined}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={reject.pending}>
            Cancel
          </Button>
          <Button variant="danger" loading={reject.pending} disabled={!reason.trim()} onClick={() => void submit()}>
            Reject request
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <TextAreaField
          label="Reason (the requester sees this)"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={reject.error?.fields.reason}
          required
          maxLength={500}
        />
        {reject.error && !reject.error.fields.reason && <p className="text-body-sm text-error">{reject.error.message}</p>}
      </div>
    </Modal>
  );
}
