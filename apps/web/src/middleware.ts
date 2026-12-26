import { NextResponse, type NextRequest } from "next/server";

import {
  buildContentSecurityPolicy,
  generateCspNonce,
  isAuthenticatedCspPath,
  isExcludedCspPath,
} from "@/lib/csp";

export function middleware(request: NextRequest): NextResponse {
  const { pathname } = request.nextUrl;

  if (isExcludedCspPath(pathname)) {
    return NextResponse.next();
  }

  const requiresNonce = isAuthenticatedCspPath(pathname);
  const requestHeaders = new Headers(request.headers);

  if (requiresNonce) {
    const nonce = generateCspNonce();
    const cspHeader = buildContentSecurityPolicy({ nonce });
    requestHeaders.set("x-nonce", nonce);
    requestHeaders.set("Content-Security-Policy", cspHeader);

    const response = NextResponse.next({
      request: {
        headers: requestHeaders,
      },
    });
    response.headers.set("Content-Security-Policy", cspHeader);
    response.headers.set(
      "Cache-Control",
      "private, no-store, no-cache, max-age=0, must-revalidate",
    );
    return response;
  }

  // Strip any spoofed x-nonce on unauthenticated routes and emit static CSP
  requestHeaders.delete("x-nonce");
  const staticCsp = buildContentSecurityPolicy();
  const response = NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });
  response.headers.set("Content-Security-Policy", staticCsp);
  return response;
}

export const config = {
  matcher: ["/((?!api(?:/|$)|_next/static|_next/image|favicon.ico).*)"],
};
