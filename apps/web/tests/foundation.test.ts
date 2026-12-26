import { describe, expect, it } from "vitest";

import { ApiProblemError, apiFetch, generateRequestId } from "@/lib/api-client";
import { env } from "@/lib/env";
import { getMessages } from "@/lib/i18n";

describe("i18n message catalogs", () => {
  it("loads English and Hindi catalogs with brand and tagline", () => {
    const en = getMessages("en");
    const hi = getMessages("hi");

    expect(en.brand).toBe("KISHAAN");
    expect(en.tagline).toBe("Green India, Clean India.");
    expect(hi.brand).toBe("KISHAAN");
    expect(hi.tagline.length).toBeGreaterThan(0);
  });
});

describe("apiFetch RFC 9457, credentials & X-Request-ID", () => {
  it("propagates generated X-Request-ID and defaults credentials to include", async () => {
    const originalFetch = globalThis.fetch;
    let capturedInit: RequestInit | undefined;

    globalThis.fetch = async (_input, init) => {
      capturedInit = init;
      return new Response(
        JSON.stringify({ status: "ok", service: "kishaan-api", version: "0.1.0" }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    };

    try {
      const result = await apiFetch<{ status: string }>("/health/live");
      expect(result.status).toBe("ok");
      expect(capturedInit?.credentials).toBe("include");
      const headers = new Headers(capturedInit?.headers);
      expect(headers.get("X-Request-ID")).toBeTruthy();
      expect(headers.get("Accept")).toContain("application/problem+json");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("preserves caller-supplied X-Request-ID and credentials override", async () => {
    const originalFetch = globalThis.fetch;
    let capturedInit: RequestInit | undefined;

    globalThis.fetch = async (_input, init) => {
      capturedInit = init;
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    };

    try {
      await apiFetch("/api/v1/auth/_status", {
        credentials: "omit",
        headers: { "X-Request-ID": "custom-req-99" },
      });
      expect(capturedInit?.credentials).toBe("omit");
      const headers = new Headers(capturedInit?.headers);
      expect(headers.get("X-Request-ID")).toBe("custom-req-99");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("throws ApiProblemError with problem details when server returns problem+json", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          type: "https://kishaan.in/problems/not-found",
          title: "Resource Not Found",
          status: 404,
          detail: "Property not found.",
          instance: "/api/v1/properties/missing",
          request_id: "req-404",
        }),
        {
          status: 404,
          headers: { "content-type": "application/problem+json" },
        },
      );

    try {
      await expect(apiFetch("/api/v1/properties/missing")).rejects.toSatisfy(
        (err: unknown) =>
          err instanceof ApiProblemError &&
          err.problem.status === 404 &&
          err.problem.request_id === "req-404",
      );
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("attaches response X-Request-ID fallback on non-JSON error responses", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response("Service Unavailable", {
        status: 503,
        headers: {
          "content-type": "text/plain",
          "X-Request-ID": "srv-req-503",
        },
      });

    try {
      await expect(apiFetch("/health/ready")).rejects.toSatisfy(
        (err: unknown) =>
          err instanceof ApiProblemError &&
          err.problem.status === 503 &&
          err.problem.request_id === "srv-req-503" &&
          err.problem.detail === "Service Unavailable",
      );
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("generates unique request IDs", () => {
    const a = generateRequestId();
    const b = generateRequestId();
    expect(a.length).toBeGreaterThan(8);
    expect(a).not.toBe(b);
  });

  it("uses same-origin BFF relative path by default and handles 204 responses", async () => {
    const originalFetch = globalThis.fetch;
    let capturedUrl = "";
    globalThis.fetch = async (input) => {
      capturedUrl = typeof input === "string" ? input : input.toString();
      return new Response(null, { status: 204 });
    };

    try {
      expect(env.apiBaseUrl).toBe("");
      const result = await apiFetch<undefined>("/api/v1/auth/logout", { method: "POST" });
      expect(result).toBeUndefined();
      expect(capturedUrl).toBe("/api/v1/auth/logout");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
