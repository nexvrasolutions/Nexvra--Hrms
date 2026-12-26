"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { THEME_KEY, type ThemePreference } from "./theme-script";

export type { ThemePreference };

function systemPrefersDark() {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches === true;
}

function readPreference(): ThemePreference {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(preference: ThemePreference) {
  const dark = preference === "dark" || (preference === "system" && systemPrefersDark());
  document.documentElement.classList.toggle("dark", dark);
  document.documentElement.dataset.theme = preference;
  return dark;
}

interface ThemeValue {
  preference: ThemePreference;
  dark: boolean;
  /** The person chose a theme: applied at once, and saved to their account when signed in. */
  setPreference: (p: ThemePreference) => void;
  /** Shows a theme without saving it to the account (null = forget it, follow the device). */
  showPreference: (p: ThemePreference | null) => void;
  /** Called with every choice (ThemeSync saves it to the account). */
  onChoose: (listener: ((p: ThemePreference) => void) | null) => void;
}

const ThemeContext = createContext<ThemeValue>({
  preference: "system",
  dark: true,
  setPreference: () => undefined,
  showPreference: () => undefined,
  onChoose: () => undefined,
});

/**
 * Light / dark / follow-the-system theme. The account holds the choice (see ThemeSync); this
 * browser keeps a copy of the signed-in person's theme so pages open in it without a flash.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPref] = useState<ThemePreference>("system");
  const [dark, setDark] = useState(true);
  const listener = useRef<((p: ThemePreference) => void) | null>(null);

  useEffect(() => {
    const read = () => {
      const saved = readPreference();
      setPref(saved);
      setDark(applyTheme(saved));
    };
    read();
    // Another tab changed the theme or signed out.
    const onStorage = (e: StorageEvent) => (e.key === THEME_KEY || e.key === null) && read();
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Follow OS changes while the preference is "system".
  useEffect(() => {
    if (preference !== "system" || !window.matchMedia) return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setDark(applyTheme("system"));
    media.addEventListener?.("change", onChange);
    return () => media.removeEventListener?.("change", onChange);
  }, [preference]);

  const showPreference = useCallback((p: ThemePreference | null) => {
    try {
      if (p === null) window.localStorage.removeItem(THEME_KEY);
      else window.localStorage.setItem(THEME_KEY, p);
    } catch {
      // Storage blocked: the theme applies to this page view only.
    }
    setPref(p ?? "system");
    setDark(applyTheme(p ?? "system"));
  }, []);

  const setPreference = useCallback(
    (p: ThemePreference) => {
      showPreference(p);
      listener.current?.(p);
    },
    [showPreference],
  );

  const onChoose = useCallback((next: ((p: ThemePreference) => void) | null) => {
    listener.current = next;
  }, []);

  return (
    <ThemeContext.Provider value={{ preference, dark, setPreference, showPreference, onChoose }}>
      {children}
    </ThemeContext.Provider>
  );
}

export const useTheme = () => useContext(ThemeContext);
