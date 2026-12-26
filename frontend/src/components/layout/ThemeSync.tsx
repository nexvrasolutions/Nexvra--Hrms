"use client";

import { useLayoutEffect, useRef } from "react";
import { useToast } from "@/components/ui/Overlay";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useTheme, type ThemePreference } from "@/lib/theme";

/**
 * Ties the theme to the signed-in account: the saved theme is applied after sign-in, a new choice
 * is saved to the account, and signing out removes it from this browser, so the next person on a
 * shared computer never gets (or changes) someone else's theme.
 */
export function ThemeSync() {
  const { me, loading, error } = useAuth();
  const { showPreference, onChoose } = useTheme();
  const toast = useToast();
  const userId = me?.id ?? null;
  const saved = me?.theme;
  const owner = useRef<number | null>(null);
  owner.current = userId;
  /** The newest choice not yet stored, and whose choice is being saved now (one request at a time). */
  const waiting = useRef<ThemePreference | null>(null);
  const savingFor = useRef<number | null>(null);

  // Layout effects: the theme and the "save" listener are in place before the signed-in page can be
  // clicked, so a very early choice is neither overwritten nor left unsaved.
  useLayoutEffect(() => {
    if (userId === null || !saved || savingFor.current === userId) return;
    showPreference(saved);
  }, [userId, saved, showPreference]);

  // Definitely signed out (not merely offline or still loading).
  const signedOut = !loading && !error && userId === null;
  useLayoutEffect(() => {
    if (signedOut) showPreference(null);
  }, [signedOut, showPreference]);

  useLayoutEffect(() => {
    waiting.current = null;
    if (userId === null) return;
    const flush = async () => {
      if (savingFor.current === userId) return;
      savingFor.current = userId;
      try {
        while (waiting.current && owner.current === userId) {
          const theme = waiting.current;
          waiting.current = null;
          try {
            await api("/api/auth/preferences/", { method: "PATCH", body: { theme } });
          } catch {
            if (!waiting.current && owner.current === userId) {
              toast("The theme could not be saved to your account. Please choose it again.", "error");
            }
          }
        }
      } finally {
        if (savingFor.current === userId) savingFor.current = null;
      }
    };
    onChoose((theme) => {
      waiting.current = theme;
      void flush();
    });
    return () => onChoose(null);
  }, [userId, onChoose, toast]);

  return null;
}
