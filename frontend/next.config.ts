import type { NextConfig } from "next";

// /api/* is proxied to Django by src/app/api/[...path]/route.ts (BACKEND_URL, default http://127.0.0.1:8000).
//
// On Vercel only: a Vercel Function accepts at most 4.5 MB of request body, but documents and
// message attachments may be up to 10 MB each. File uploads (multipart/form-data) therefore go
// through a Vercel edge rewrite to the same backend instead of the route handler. The browser
// still talks only to this origin, so the session cookie and CSRF checks are unchanged.
const backendUrl = (process.env.BACKEND_URL ?? "").replace(/\/+$/, "");
const uploadRewrites =
  process.env.VERCEL && backendUrl.startsWith("https://")
    ? [
        {
          // Django URLs end with "/": keep the slash (a bare :path* rewrite would drop it).
          source: "/api/:path*/",
          has: [{ type: "header" as const, key: "content-type", value: "multipart/form-data.*" }],
          destination: `${backendUrl}/api/:path*/`,
        },
      ]
    : [];

const nextConfig: NextConfig = {
  // Django URLs end with "/"; keep them intact when proxying.
  skipTrailingSlashRedirect: true,
  poweredByHeader: false,
  async rewrites() {
    return { beforeFiles: uploadRewrites, afterFiles: [], fallback: [] };
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
