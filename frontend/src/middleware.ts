import { NextResponse, type NextRequest } from "next/server";

// UX convenience only: send visitors without a session or device cookie to /login.
// Real authorization happens in Django on every API call.
const PUBLIC = ["/login", "/forgot-password", "/reset-password", "/offline"];

/**
 * Paths the PWA needs before (and without) a session:
 *  - /manifest.json and /sw.js must be reachable while signed out, otherwise the browser can
 *    never install the app and service-worker registration fails on the login page;
 *  - /icons/*, /brand/* and /offline are the precached install/offline assets.
 * None of them contains private data (see public/sw.js: API traffic is never cached).
 */
const PWA_ASSETS = /^\/(manifest\.json|sw\.js|offline|icons\/|brand\/|favicon\.ico|apple-touch-icon\.png|robots\.txt)/;

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  if (PUBLIC.some((p) => pathname.startsWith(p))) return NextResponse.next();
  if (PWA_ASSETS.test(pathname)) return NextResponse.next();
  // A remembered device has no session yet after a long break: the app opens one when it loads.
  if (!req.cookies.has("nexvra_session") && !req.cookies.has("nexvra_device")) {
    const url = req.nextUrl.clone();
    url.pathname = "/login";
    url.search = pathname === "/" ? "" : `?next=${encodeURIComponent(pathname)}`;
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // Skip API proxy, Next internals and static brand assets.
  matcher: ["/((?!api/|_next/|brand/|favicon.ico).*)"],
};
