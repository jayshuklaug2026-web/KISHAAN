import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import nextConfig from "@/../next.config";
import {
  buildContentSecurityPolicy,
  generateCspNonce,
  isAuthenticatedCspPath,
  isExcludedCspPath,
} from "@/lib/csp";
import { middleware } from "@/middleware";

describe("Single CSP Emitter & Middleware Nonce Architecture (UD-3D-03)", () => {
  it("does not emit Content-Security-Policy from next.config.ts while retaining other headers", async () => {
    const headerRules = await nextConfig.headers?.();
    expect(headerRules).toBeDefined();
    const allHeaderKeys = (headerRules ?? []).flatMap((rule) =>
      rule.headers.map((h) => h.key.toLowerCase()),
    );
    expect(allHeaderKeys).not.toContain("content-security-policy");
    expect(allHeaderKeys).toContain("x-content-type-options");
    expect(allHeaderKeys).toContain("x-frame-options");
  });

  it("generates unique cryptographic per-request CSP nonces", () => {
    const seen = new Set<string>();
    for (let i = 0; i < 20; i += 1) {
      const nonce = generateCspNonce();
      expect(nonce.length).toBeGreaterThanOrEqual(20);
      expect(seen.has(nonce)).toBe(false);
      seen.add(nonce);
    }
  });

  it("classifies authenticated, public, and excluded paths strictly", () => {
    expect(isAuthenticatedCspPath("/auth")).toBe(true);
    expect(isAuthenticatedCspPath("/auth/login")).toBe(true);
    expect(isAuthenticatedCspPath("/dashboard")).toBe(true);
    expect(isAuthenticatedCspPath("/dashboard/profile")).toBe(true);
    expect(isAuthenticatedCspPath("/admin")).toBe(true);
    expect(isAuthenticatedCspPath("/admin/audit")).toBe(true);

    expect(isAuthenticatedCspPath("/")).toBe(false);
    expect(isAuthenticatedCspPath("/agri")).toBe(false);
    expect(isAuthenticatedCspPath("/commercial")).toBe(false);
    expect(isAuthenticatedCspPath("/authorize")).toBe(false);

    expect(isExcludedCspPath("/api/health")).toBe(true);
    expect(isExcludedCspPath("/api/v1/auth/refresh")).toBe(true);
    expect(isExcludedCspPath("/_next/static/chunks/main.js")).toBe(true);
    expect(isExcludedCspPath("/_next/image")).toBe(true);
    expect(isExcludedCspPath("/favicon.ico")).toBe(true);
  });

  it("emits unique nonce CSP without unsafe-inline and no-store cache control on /auth, /dashboard, /admin", () => {
    for (const path of ["/auth", "/dashboard", "/admin", "/dashboard/documents"]) {
      const req1 = new NextRequest(`https://kishaan.in${path}`);
      const req2 = new NextRequest(`https://kishaan.in${path}`);

      const res1 = middleware(req1);
      const res2 = middleware(req2);

      const csp1 = res1.headers.get("content-security-policy");
      const csp2 = res2.headers.get("content-security-policy");
      const reqNonce1 = res1.headers.get("x-middleware-request-x-nonce");
      const reqNonce2 = res2.headers.get("x-middleware-request-x-nonce");

      expect(csp1).toBeTruthy();
      expect(csp2).toBeTruthy();
      expect(reqNonce1).toBeTruthy();
      expect(reqNonce2).toBeTruthy();
      expect(reqNonce1).not.toBe(reqNonce2);
      expect(csp1).toContain(`'nonce-${reqNonce1}'`);
      expect(csp1).toContain("'strict-dynamic'");
      expect(csp1).toContain("object-src 'none'");
      expect(csp1).not.toContain("script-src 'self' 'unsafe-inline'");
      expect(res1.headers.get("cache-control")).toContain("no-store");
    }
  });

  it("emits static CSP without nonce on public pages and strips spoofed x-nonce headers", () => {
    const req = new NextRequest("https://kishaan.in/agri", {
      headers: { "x-nonce": "attacker-fixed-nonce" },
    });
    const res = middleware(req);
    const csp = res.headers.get("content-security-policy");
    expect(csp).toBeTruthy();
    expect(csp).toContain("object-src 'none'");
    expect(csp).not.toContain("attacker-fixed-nonce");
    expect(res.headers.get("x-middleware-request-x-nonce")).toBeNull();
  });

  it("skips CSP and nonce emission on excluded static and JSON API routes", () => {
    for (const path of [
      "/api/health",
      "/api/v1/geo/states",
      "/_next/static/chunks/app.js",
      "/_next/image?url=%2Fhero.png",
      "/favicon.ico",
    ]) {
      const res = middleware(new NextRequest(`https://kishaan.in${path}`));
      expect(res.headers.get("content-security-policy")).toBeNull();
      expect(res.headers.get("x-middleware-request-x-nonce")).toBeNull();
    }
  });

  it("scopes NEXT_PUBLIC_OBJECT_STORAGE_ORIGIN safely in connect-src and rejects wildcards/http in prod", () => {
    const prodWithR2 = buildContentSecurityPolicy({
      nonce: "abc123",
      isDevelopment: false,
      isProduction: true,
      objectStorageOrigin: "https://acct.r2.cloudflarestorage.com/bucket",
    });
    expect(prodWithR2).toContain("connect-src 'self' https://acct.r2.cloudflarestorage.com");
    expect(prodWithR2).toContain("script-src 'self' 'nonce-abc123' 'strict-dynamic';");

    const prodInsecureR2 = buildContentSecurityPolicy({
      nonce: "abc123",
      isDevelopment: false,
      isProduction: true,
      objectStorageOrigin: "http://insecure.r2.local",
    });
    expect(prodInsecureR2).toContain("connect-src 'self';");

    const wildcardR2 = buildContentSecurityPolicy({
      nonce: "abc123",
      objectStorageOrigin: "*",
    });
    expect(wildcardR2).not.toContain("*");
  });
});
