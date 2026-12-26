"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Badge, Card, CardHeader } from "@/components/ui/Display";
import { useToast } from "@/components/ui/Overlay";
import { Alert, EmptyState, ErrorState, SkeletonRows } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { useAction, useResource } from "@/lib/hooks";
import type { LoginDevice } from "@/lib/types";

/** The devices behind `path` (one's own, or somebody else's for an administrator). */
export function DeviceList({ path, own = false }: { path: string; own?: boolean }) {
  const toast = useToast();
  const { refresh } = useAuth();
  const { data, error, loading, reload } = useResource<LoginDevice[]>(path);
  const [busy, setBusy] = useState<number | "others" | null>(null);
  const action = useAction();

  async function signOut(target: LoginDevice | "others") {
    setBusy(target === "others" ? target : target.id);
    const url = target === "others" ? `${path}revoke-others/` : `${path}${target.id}/revoke/`;
    const ok = await action.run(() => api(url, { method: "POST" }).then(() => true));
    setBusy(null);
    if (!ok) return;
    if (target !== "others" && target.is_current) {
      await refresh(); // this browser is signed out now
      return;
    }
    toast(target === "others" ? "All other devices were signed out." : `${target.label} was signed out.`);
    reload();
  }

  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (loading && !data) return <SkeletonRows rows={2} />;
  if (!data?.length) return <EmptyState title="No signed-in devices" />;
  return (
    <div className="space-y-3">
      {action.error && <Alert>{action.error.message}</Alert>}
      <ul className="divide-y divide-surface-container-high/40">
        {data.map((device) => (
          <li key={device.id} data-testid="login-device" className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-2 text-body-md font-medium text-primary">
                {device.label}
                {device.is_current && <Badge tone="green">This device</Badge>}
                {device.remembered && <Badge tone="blue">Remembered</Badge>}
              </p>
              <p className="text-body-sm text-on-surface-variant">
                Last used {fmtDateTime(device.last_used_at)}
                {device.ip_address && ` · ${device.ip_address}`}
              </p>
              <p className="text-body-sm text-on-surface-variant">
                Signed in {fmtDateTime(device.created_at)}
                {device.expires_at && ` · remembered until ${fmtDate(device.expires_at)}`}
              </p>
            </div>
            <Button size="sm" variant="secondary" loading={busy === device.id} disabled={busy !== null} onClick={() => void signOut(device)} aria-label={`Sign out ${device.label}`}>
              Sign out
            </Button>
          </li>
        ))}
      </ul>
      {own && data.length > 1 && (
        <Button size="sm" variant="danger" loading={busy === "others"} disabled={busy !== null} onClick={() => void signOut("others")}>
          Sign out all other devices
        </Button>
      )}
    </div>
  );
}

export function DevicesCard() {
  return (
    <Card>
      <CardHeader title="Signed-in devices" description="Sign out any device you do not recognise or no longer use, then change your password." />
      <div className="px-5 pb-5">
        <DeviceList path="/api/auth/devices/" own />
      </div>
    </Card>
  );
}
