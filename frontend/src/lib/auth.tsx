"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, api, ensureCsrf, onUnauthenticated } from "./api";
import { toApiError } from "./hooks";
import type { Me } from "./types";

interface AuthState {
  me: Me | null;
  loading: boolean;
  /** Set when the session could not be checked (e.g. server unreachable), not for "logged out". */
  error: ApiError | null;
  /** How long "Remember this device" lasts (company policy); 0 = not offered. */
  rememberDays: number;
  login: (email: string, password: string, rememberDevice?: boolean) => Promise<Me>;
  /** Ends the session on the server. Throws (and stays signed in) when the server could not end it. */
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  /** Display-only check. The backend enforces every permission independently. */
  can: (...anyOf: string[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const [rememberDays, setRememberDays] = useState(0);

  const signedIn = useRef(false);
  signedIn.current = me !== null;
  /** Changes on every sign-in / sign-out, so an answer from before it is not applied after it. */
  const epoch = useRef(0);
  const verifying = useRef(false);

  const refresh = useCallback(async () => {
    const started = epoch.current;
    try {
      const session = await api<{ authenticated: boolean; user: Me | null; remember_device_days?: number }>("/api/auth/session/");
      setRememberDays(session.remember_device_days ?? 0);
      if (started !== epoch.current) return;
      setMe(session.user);
      setError(null);
    } catch (e) {
      // An unreachable or failing server says nothing about the session: whoever is signed in
      // stays signed in. The error page is only for a first load that has nothing to show.
      if (started === epoch.current && !signedIn.current) setError(toApiError(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // A request was answered 401: ask once whether the session has ended (expired, signed out in
  // another tab, account deactivated). Only a definite "no" signs the user out here.
  useEffect(
    () =>
      onUnauthenticated(() => {
        if (!signedIn.current || verifying.current) return;
        verifying.current = true;
        void refresh().finally(() => {
          verifying.current = false;
        });
      }),
    [refresh],
  );

  const login = useCallback(async (email: string, password: string, rememberDevice = false) => {
    await ensureCsrf();
    const user = await api<Me>("/api/auth/login/", { body: { email, password, remember_device: rememberDevice } });
    epoch.current += 1;
    setMe(user);
    setError(null);
    return user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await api("/api/auth/logout/", { method: "POST" });
    } catch (e) {
      // 401: already ended. Anything else means the session is still valid on the server, so
      // never pretend: the next person on this device could reopen it.
      const err = toApiError(e);
      if (!err.isUnauthenticated) throw err;
    }
    epoch.current += 1;
    setMe(null);
  }, []);

  const can = useCallback((...anyOf: string[]) => !!me && anyOf.some((p) => me.permissions.includes(p)), [me]);

  return (
    <AuthContext.Provider value={{ me, loading, error, rememberDays, login, logout, refresh, can }}>{children}</AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}

/** Renders children only if the user holds any of the permissions (display only). */
export function Can({ perm, children }: { perm: string | string[]; children: ReactNode }) {
  const { can } = useAuth();
  return can(...(Array.isArray(perm) ? perm : [perm])) ? <>{children}</> : null;
}
