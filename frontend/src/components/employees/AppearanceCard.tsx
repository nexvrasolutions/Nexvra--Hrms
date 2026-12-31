"use client";

import { Monitor, Moon, Sun } from "@/components/ui/icons";
import { Card, CardHeader } from "@/components/ui/Display";
import { useTheme, type ThemePreference } from "@/lib/theme";

const OPTIONS: { value: ThemePreference; label: string; hint: string; Icon: typeof Sun }[] = [
  { value: "light", label: "Light", hint: "Always light", Icon: Sun },
  { value: "dark", label: "Dark", hint: "Always dark", Icon: Moon },
  { value: "system", label: "System default", hint: "Same as this device", Icon: Monitor },
];

/** Profile theme choice, saved to the signed-in person's account only. */
export function AppearanceCard() {
  const { preference, setPreference } = useTheme();
  return (
    <Card>
      <CardHeader title="Appearance" description="Saved to your account. It does not change the theme for anyone else." />
      <fieldset className="p-5">
        <legend className="sr-only">Theme</legend>
        <div className="grid gap-3 sm:grid-cols-3">
          {OPTIONS.map(({ value, label, hint, Icon }) => (
            <label
              key={value}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border px-4 py-3 focus-within:ring-1 focus-within:ring-primary-container ${
                preference === value ? "border-primary-fixed bg-surface-container-high" : "border-surface-container-high hover:bg-surface-container"
              }`}
            >
              <input
                type="radio"
                name="theme"
                value={value}
                checked={preference === value}
                onChange={() => setPreference(value)}
                className="h-4 w-4"
              />
              <Icon className="h-5 w-5 text-on-surface-variant" />
              <span>
                <span className="block text-body-md font-medium text-primary">{label}</span>
                <span className="block text-body-sm text-on-surface-variant">{hint}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
    </Card>
  );
}
