"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { TextField } from "@/components/ui/Field";
import { Modal } from "@/components/ui/Overlay";
import { FormError } from "@/components/ui/States";
import { api, onPasswordRequired } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useAction } from "@/lib/hooks";

/**
 * Asks for the password when the server wants it again before a sensitive change (roles, accounts,
 * employee exit). lib/api.ts waits for the answer and then repeats the request by itself, so no
 * form needs to know about this.
 */
export function ReauthDialog() {
  const { me } = useAuth();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const { run, pending, error, setError } = useAction();
  const waiting = useRef<((confirmed: boolean) => void)[]>([]);

  useEffect(
    () =>
      onPasswordRequired(
        () =>
          new Promise<boolean>((resolve) => {
            waiting.current.push(resolve);
            setPassword("");
            setError(undefined);
            setOpen(true);
          }),
      ),
    [setError],
  );

  function finish(confirmed: boolean) {
    setOpen(false);
    setPassword("");
    waiting.current.splice(0).forEach((resolve) => resolve(confirmed));
  }
  const finishRef = useRef(finish);
  finishRef.current = finish;

  // Escape closes only this dialog, not the form underneath it.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      finishRef.current(false);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const ok = await run(() => api("/api/auth/reauthenticate/", { body: { password } }));
    if (ok) finish(true);
  }

  return (
    <Modal
      open={open}
      title="Confirm your password"
      description="This is a sensitive change. Enter your password to continue."
      onClose={() => finish(false)}
      footer={
        <>
          <Button variant="secondary" onClick={() => finish(false)} disabled={pending}>
            Cancel
          </Button>
          <Button type="submit" form="reauth-form" loading={pending} disabled={!password}>
            Confirm
          </Button>
        </>
      }
    >
      <form id="reauth-form" onSubmit={onSubmit} className="space-y-4" noValidate>
        {!error?.fields.password && <FormError error={error} />}
        {/* Lets password managers pick the right account. */}
        <input type="hidden" name="username" autoComplete="username" value={me?.email ?? ""} readOnly />
        <TextField
          label="Your password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={error?.fields.password}
          required
        />
      </form>
    </Modal>
  );
}
