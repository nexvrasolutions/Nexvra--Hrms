"use client";

import { Bell, X } from "@/components/ui/icons";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { CheckboxField } from "@/components/ui/Field";
import { useToast } from "@/components/ui/Overlay";
import { Alert, Loading } from "@/components/ui/States";
import { api } from "@/lib/api";
import { humanize } from "@/lib/format";
import { useAction, useResource } from "@/lib/hooks";
import { disablePush, enablePush, pushAvailabilityHere, type PushState } from "@/lib/push";

const MUTE_LABELS: Record<string, string> = {
  MESSAGE_RECEIVED: "Direct messages",
  GROUP_MESSAGE_RECEIVED: "Group messages",
  FILE_RECEIVED: "Files",
  LEAVE_SUBMITTED: "Leave requests",
  LEAVE_APPROVED: "Leave decisions",
  LEAVE_REJECTED: "Leave decisions",
  TASK_ASSIGNED: "Tasks assigned",
  TASK_REMINDER: "Task reminders",
  TASK_RESPONSE: "Task responses",
  TASK_COMPLETED: "Task completions",
  TASK_REASSIGNED: "Tasks given to somebody else",
  TASK_REQUEST_CREATED: "Task approvals",
  TASK_REQUEST_APPROVED: "Task request decisions",
  TASK_REQUEST_REJECTED: "Task request decisions",
  OVERTIME_REQUESTED: "Overtime approvals",
  OVERTIME_APPROVED: "Overtime decisions",
  WFH_REQUESTED: "Work-from-home approvals",
  MEETING_SCHEDULED: "Meetings",
  DOCUMENT_SHARED: "Shared documents",
  PAYSLIP_PUBLISHED: "Payslips",
  SYNC_STATUS: "Offline sync",
  GENERAL: "Everything else",
};

function labelFor(type: string) {
  return MUTE_LABELS[type] ?? humanize(type);
}

/**
 * Browser push settings. Push is an add-on: in-app notifications keep arriving by polling, so
 * turning this off only stops the operating-system alerts.
 */
export function PushNotificationsCard() {
  const toast = useToast();
  const { data, error, loading, reload } = useResource<PushState>("/api/notifications/push/");
  const [availability, setAvailability] = useState<ReturnType<typeof pushAvailabilityHere>>("supported");
  const [subscribed, setSubscribed] = useState(false);
  const enable = useAction();
  const disable = useAction();
  const save = useAction();

  useEffect(() => {
    setAvailability(pushAvailabilityHere());
  }, []);

  useEffect(() => {
    if (data) setSubscribed(state.subscribed > 0);
  }, [data]);

  if (loading && !data) return <Loading />;
  if (error || !data) {
    return (
      <Card>
        <CardHeader title="Browser notifications" />
        <Alert tone="warning">Push settings are unavailable right now. In-app notifications still work.</Alert>
      </Card>
    );
  }

  // Defaults keep the card usable against an older or partially failing backend.
  const state: PushState = {
    enabled: data.enabled ?? false,
    public_key: data.public_key ?? "",
    subscribed: data.subscribed ?? 0,
    push_enabled: data.push_enabled ?? true,
    muted_types: data.muted_types ?? [],
    muteable_types: data.muteable_types ?? [],
    always_pushed: data.always_pushed ?? [],
  };
  const supported = availability === "supported";
  // Belt and braces: the server already excludes these, and the UI never offers them either.
  const muteable = state.muteable_types.filter((type) => !state.always_pushed.includes(type));

  async function onEnable() {
    const next = await enable.run(() => enablePush(state.public_key));
    if (next) {
      toast("Browser notifications are on for this device.");
      setSubscribed(true);
      reload();
    }
  }

  async function onDisable() {
    const next = await disable.run(() => disablePush());
    if (next) {
      toast("Browser notifications are off for this device.");
      setSubscribed(false);
      reload();
    }
  }

  async function toggleMute(type: string, muted: boolean) {
    const mutedTypes = muted
      ? [...new Set([...state.muted_types, type])]
      : state.muted_types.filter((item) => item !== type);
    const next = await save.run(() =>
      api<PushState>("/api/notifications/preferences/", { method: "PATCH", body: { muted_types: mutedTypes } }),
    );
    if (next) reload();
  }

  async function togglePushEnabled(enabled: boolean) {
    const next = await save.run(() =>
      api<PushState>("/api/notifications/preferences/", { method: "PATCH", body: { push_enabled: enabled } }),
    );
    if (next) reload();
  }

  return (
    <Card>
      <CardHeader
        title="Browser notifications"
        description="Get alerts on this device even when Nexvra HRMS is closed. Everything also stays in this list."
        actions={
          state.enabled && supported ? (
            subscribed ? (
              <Button variant="secondary" icon={<X className="h-4 w-4" />} loading={disable.pending} onClick={() => void onDisable()}>
                Turn off on this device
              </Button>
            ) : (
              <Button icon={<Bell className="h-4 w-4" />} loading={enable.pending} onClick={() => void onEnable()}>
                Turn on for this device
              </Button>
            )
          ) : (
            <Badge tone="neutral">Unavailable</Badge>
          )
        }
      />
      <div className="space-y-4 px-space-lg pb-space-lg">
        {!state.enabled && (
          <Alert tone="info">
            Browser push is not configured on this server yet. In-app notifications and desktop alerts while the app is
            open keep working.
          </Alert>
        )}
        {state.enabled && availability === "permission-denied" && (
          <Alert tone="warning">
            Notifications are blocked for this site. Allow them in your browser settings, then reload this page.
          </Alert>
        )}
        {state.enabled && availability === "unsupported" && (
          <Alert tone="info">
            This browser cannot receive push notifications. On iPhone or iPad, add Nexvra HRMS to your Home Screen
            first, then turn notifications on.
          </Alert>
        )}
        {state.enabled && availability === "insecure" && (
          <Alert tone="warning">Browser notifications need a secure (https) connection.</Alert>
        )}

        {subscribed && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-body-md text-on-surface">Send push alerts</p>
              <label className="inline-flex items-center gap-2 text-body-sm text-on-surface-variant">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-primary-container"
                  checked={state.push_enabled}
                  disabled={save.pending}
                  onChange={(event) => void togglePushEnabled(event.target.checked)}
                />
                {state.push_enabled ? "On" : "Paused (nothing is pushed)"}
              </label>
            </div>
            <fieldset className="space-y-2">
              <legend className="mb-1 font-label-sm text-label-sm uppercase text-on-surface-variant">
                Mute categories
              </legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {muteable.map((type) => (
                  <CheckboxField
                    key={type}
                    label={labelFor(type)}
                    checked={state.muted_types.includes(type)}
                    disabled={save.pending}
                    onChange={(event) => void toggleMute(type, event.target.checked)}
                  />
                ))}
              </div>
              <p className="text-body-sm text-on-surface-variant">
                Security alerts are always pushed. Muting never hides anything in this list.
              </p>
            </fieldset>
          </div>
        )}
      </div>
    </Card>
  );
}
