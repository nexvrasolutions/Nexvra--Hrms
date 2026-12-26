import type { Metadata } from "next";
import { NexvraLogo } from "@/components/brand/NexvraLogo";

export const metadata: Metadata = { title: "Offline" };

/**
 * Static offline fallback, precached by the service worker.
 *
 * It is served for HTML navigations while the network is unavailable, so it must contain no
 * data fetching and no user-specific content: it is a public page (see src/middleware.ts).
 */
export default function OfflinePage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-container-lowest px-space-md text-on-surface">
      <div className="w-full max-w-md space-y-space-lg rounded-xl border border-surface-container-high bg-surface-container-low p-space-xl text-center">
        <div className="flex justify-center">
          <NexvraLogo height={56} />
        </div>
        <div className="space-y-space-xs">
          <h1 className="font-headline-sm text-headline-sm text-primary">You are offline</h1>
          <p className="text-body-md text-on-surface-variant">
            Nexvra HRMS needs a connection to load this page. Your work-session data is safe: breaks and overtime you
            recorded offline are queued on this device and sent automatically when the connection returns.
          </p>
        </div>
        <div className="flex flex-col gap-space-sm">
          {/* A full navigation (not a client-side link) so the service worker re-checks the network. */}
          <a
            href="/dashboard"
            className="rounded-lg bg-primary-container px-space-lg py-space-sm text-label-lg font-semibold text-on-primary-fixed"
          >
            Try again
          </a>
          <p className="font-code-mono text-code-mono text-on-surface-variant">
            Check-in and check-out wait for the connection. Breaks and overtime keep working.
          </p>
        </div>
      </div>
    </main>
  );
}
