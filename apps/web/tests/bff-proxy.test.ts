import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { DELETE, GET, OPTIONS, PATCH, POST, PUT } from "@/app/api/v1/[...path]/route";
import {
  BffProxyError,
  buildUpstreamHeaders,
  buildUpstreamUrl,
  handleBffRequest,
  resolveInternalApiBaseUrl,
} from "@/lib/bff-proxy";

function createResponseWithSetCookies(
  body: string | null,
  init: { status: number; headers?: Record<string, string>; setCookies?: string[] },
): Response {
  const headers = new Headers(init.headers);
  if (init.setCookies) {
    for (const cookie of init.setCookies) {
      headers.append("set-cookie", cookie);
    }
  }
  return new Response(body, { status: init.status, headers });
}

describe("Next.js Same-Origin API BFF (/api/v1/[...path])", () => {
  it("normalizes Render pserv hostport and enforces production config fail-closed", () => {
    expect(resolveInternalApiBaseUrl("kishaan-api:10000", "production")).toBe(
      "http://kishaan-api:10000",
    );
    expect(resolveInternalApiBaseUrl("https://api.internal.local:8443/", "production")).toBe(
      "https://api.internal.local:8443",
    );
    expect(resolveInternalApiBaseUrl(undefined, "development")).toBe("http://localhost:8000");

    expect(() => resolveInternalApiBaseUrl("", "production")).toThrow(BffProxyError);
    expect(() => resolveInternalApiBaseUrl("http://user:pass@kishaan-api:10000")).toThrow(
      BffProxyError,
    );
    expect(() => resolveInternalApiBaseUrl("http://kishaan-api:10000/subpath")).toThrow(
      BffProxyError,
    );
    expect(() => resolveInternalApiBaseUrl("kishaan-api:99999")).toThrow(BffProxyError);
  });

  it("forwards GET/POST/PUT/PATCH/DELETE/OPTIONS and preserves query string & bodies", async () => {
    const captured: Array<{ url: string; method: string; bodyText: string | null }> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const bodyText =
        init?.body instanceof ArrayBuffer
          ? new TextDecoder().decode(init.body)
          : null;
      captured.push({ url, method: init?.method ?? "GET", bodyText });
      if (init?.method === "DELETE") {
        return new Response(null, { status: 204, headers: { "x-request-id": "req-del" } });
      }
      return new Response(JSON.stringify({ ok: true, method: init?.method }), {
        status: init?.method === "POST" ? 201 : 200,
        headers: { "content-type": "application/json", "retry-after": "30" },
      });
    };

    for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"] as const) {
      const hasBody = method === "POST" || method === "PUT" || method === "PATCH";
      const req = new Request(`https://kishaan.in/api/v1/geo/states?active=true`, {
        method,
        headers: hasBody ? { "content-type": "application/json" } : undefined,
        body: hasBody ? JSON.stringify({ state: "MP" }) : undefined,
      });

      const res = await handleBffRequest(req, ["geo", "states"], {
        fetchImpl: mockFetch,
        internalApiBaseUrl: "kishaan-api:10000",
        nodeEnv: "production",
      });

      if (method === "DELETE") {
        expect(res.status).toBe(204);
      } else {
        expect(res.status).toBe(method === "POST" ? 201 : 200);
        expect(res.headers.get("retry-after")).toBe("30");
        const data = (await res.json()) as { ok: boolean; method: string };
        expect(data.ok).toBe(true);
        expect(data.method).toBe(method);
      }
    }

    expect(captured).toHaveLength(6);
    expect(captured[0]?.url).toBe("http://kishaan-api:10000/api/v1/geo/states?active=true");
    expect(captured[1]?.bodyText).toBe('{"state":"MP"}');
    expect(captured[4]?.bodyText).toBeNull();
  });

  it("rejects unsupported HTTP methods cleanly with RFC 9457 405", async () => {
    let called = false;
    const req = new Request("https://kishaan.in/api/v1/auth/otp/request", {
      method: "HEAD",
      headers: { "x-request-id": "req-head-1" },
    });

    const res = await handleBffRequest(req, ["auth", "otp", "request"], {
      fetchImpl: async () => {
        called = true;
        return new Response("unexpected");
      },
      internalApiBaseUrl: "kishaan-api:10000",
    });

    expect(called).toBe(false);
    expect(res.status).toBe(405);
    expect(res.headers.get("content-type")).toContain("application/problem+json");
    const payload = (await res.json()) as { status: number; request_id: string };
    expect(payload.status).toBe(405);
    expect(payload.request_id).toBe("req-head-1");
  });

  it("blocks path traversal, encoded slashes, and header CRLF injection before calling upstream", async () => {
    let upstreamCalled = false;
    const mockFetch: typeof fetch = async () => {
      upstreamCalled = true;
      return new Response("should not happen");
    };

    expect(() =>
      buildUpstreamUrl("http://kishaan-api:10000", ["..", "health", "ready"], ""),
    ).toThrow(BffProxyError);

    expect(() =>
      buildUpstreamUrl(
        "http://kishaan-api:10000",
        ["auth", "login"],
        "",
        "https://kishaan.in/api/v1/%2e%2e/health/ready",
      ),
    ).toThrow(BffProxyError);

    expect(() =>
      buildUpstreamUrl(
        "http://kishaan-api:10000",
        ["auth", "sub\\path"],
        "",
      ),
    ).toThrow(BffProxyError);

    const badReq = new Request("https://kishaan.in/api/v1/auth/secret", {
      method: "GET",
    });
    const badPathRes = await handleBffRequest(badReq, ["auth", "%2e%2e", "secret"], {
      fetchImpl: mockFetch,
      internalApiBaseUrl: "kishaan-api:10000",
    });
    expect(badPathRes.status).toBe(400);
    expect(badPathRes.headers.get("content-type")).toContain("application/problem+json");

    const injectedHeaders = {
      forEach: (cb: (value: string, key: string) => void) => {
        cb("ok-id", "x-request-id");
        cb("foo\r\nInjected: 1", "x-admin-reason");
      },
      get: () => null,
    } as unknown as Headers;

    expect(() => buildUpstreamHeaders(injectedHeaders)).toThrow(BffProxyError);

    expect(upstreamCalled).toBe(false);
  });

  it("forwards allowlisted headers, constructs XFF safely, and strips untrusted internal headers", async () => {
    let capturedHeaders = new Headers();
    const req = new Request("https://kishaan.in/api/v1/admin/users/1/roles", {
      method: "PATCH",
      headers: {
        accept: "application/json",
        "accept-language": "hi-IN",
        authorization: "Bearer jwt-abc",
        "content-type": "application/json",
        cookie: "kishaan_refresh=refresh-secret",
        "idempotency-key": "idem-1",
        origin: "https://kishaan.in",
        "sec-fetch-site": "same-origin",
        "x-admin-reason": "Verify legitimate FPO onboarding",
        "x-forwarded-for": "bad-token, 198.51.100.25",
        "x-real-ip": "203.0.113.99",
        "x-internal-bypass": "evil",
        "x-forwarded-host": "evil.example",
        host: "evil.example",
      },
      body: JSON.stringify({ role: "farmer" }),
    });

    const res = await handleBffRequest(req, ["admin", "users", "1", "roles"], {
      peerIp: "10.0.1.8",
      internalApiBaseUrl: "kishaan-api:10000",
      fetchImpl: async (_url, init) => {
        capturedHeaders = new Headers(init?.headers);
        return new Response(JSON.stringify({ updated: true }), {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-internal-debug": "do-not-expose",
            server: "uvicorn-hidden",
          },
        });
      },
    });

    expect(res.status).toBe(200);
    expect(capturedHeaders.get("authorization")).toBe("Bearer jwt-abc");
    expect(capturedHeaders.get("cookie")).toBe("kishaan_refresh=refresh-secret");
    expect(capturedHeaders.get("origin")).toBe("https://kishaan.in");
    expect(capturedHeaders.get("sec-fetch-site")).toBe("same-origin");
    expect(capturedHeaders.get("x-admin-reason")).toBe("Verify legitimate FPO onboarding");
    expect(capturedHeaders.get("x-forwarded-for")).toBe("198.51.100.25, 10.0.1.8");
    expect(capturedHeaders.has("x-real-ip")).toBe(false);
    expect(capturedHeaders.get("x-request-id")).toBeTruthy();
    expect(capturedHeaders.has("x-internal-bypass")).toBe(false);
    expect(capturedHeaders.has("x-forwarded-host")).toBe(false);
    expect(res.headers.has("x-internal-debug")).toBe(false);
    expect(res.headers.has("server")).toBe(false);

    // Without peerIp, spoofed X-Real-IP is ignored and invalid trailing XFF does not promote left hops
    const { headers: sanitizedHeaders } = buildUpstreamHeaders(
      new Headers({
        "x-forwarded-for": "198.51.100.25, not-an-ip",
        "x-real-ip": "203.0.113.99",
      }),
    );
    expect(sanitizedHeaders.has("x-forwarded-for")).toBe(false);
    expect(sanitizedHeaders.has("x-real-ip")).toBe(false);

    const { headers: legitimateHeaders } = buildUpstreamHeaders(
      new Headers({
        "x-forwarded-for": "198.51.100.25",
        "x-real-ip": "203.0.113.99",
      }),
    );
    expect(legitimateHeaders.get("x-forwarded-for")).toBe("198.51.100.25");

    const { headers: missingForwardHeaders } = buildUpstreamHeaders(new Headers());
    expect(missingForwardHeaders.has("x-forwarded-for")).toBe(false);
    expect(missingForwardHeaders.has("x-real-ip")).toBe(false);
  });

  it("preserves multiple Set-Cookie headers with Path=/api/v1/auth intact", async () => {
    const cookie1 =
      "kishaan_refresh=tok123; Path=/api/v1/auth; HttpOnly; SameSite=Lax; Secure";
    const cookie2 = "kishaan_locale=hi; Path=/; SameSite=Lax";

    const req = new Request("https://kishaan.in/api/v1/auth/otp/verify", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        origin: "https://kishaan.in",
        "sec-fetch-site": "same-origin",
      },
      body: JSON.stringify({ phone: "+919876543210", otp: "123456" }),
    });

    const res = await handleBffRequest(req, ["auth", "otp", "verify"], {
      internalApiBaseUrl: "kishaan-api:10000",
      fetchImpl: async () =>
        createResponseWithSetCookies(JSON.stringify({ access_token: "abc" }), {
          status: 200,
          headers: { "content-type": "application/json" },
          setCookies: [cookie1, cookie2],
        }),
    });

    expect(res.status).toBe(200);
    expect(res.headers.getSetCookie()).toEqual([cookie1, cookie2]);
  });

  it("propagates 4xx/5xx RFC 9457 errors and masks internal upstream hostnames on outage/timeout", async () => {
    const apiErrReq = new Request("https://kishaan.in/api/v1/auth/refresh", {
      method: "POST",
    });
    const apiErrRes = await handleBffRequest(apiErrReq, ["auth", "refresh"], {
      internalApiBaseUrl: "http://kishaan-api:10000",
      fetchImpl: async () =>
        new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/unauthorized",
            title: "Unauthorized",
            status: 401,
            detail: "Refresh token expired.",
            instance: "/api/v1/auth/refresh",
          }),
          { status: 401, headers: { "content-type": "application/problem+json" } },
        ),
    });
    expect(apiErrRes.status).toBe(401);
    const errJson = (await apiErrRes.json()) as { detail: string };
    expect(errJson.detail).toBe("Refresh token expired.");

    const outageRes = await handleBffRequest(apiErrReq, ["auth", "refresh"], {
      internalApiBaseUrl: "http://kishaan-api:10000",
      fetchImpl: async () => {
        throw new Error("connect ECONNREFUSED kishaan-api:10000");
      },
    });
    expect(outageRes.status).toBe(503);
    const outageText = await outageRes.text();
    expect(outageText).not.toContain("kishaan-api");
    expect(outageText).not.toContain("10000");

    const timeoutErr = new Error("timed out");
    timeoutErr.name = "AbortError";
    const timeoutRes = await handleBffRequest(apiErrReq, ["auth", "refresh"], {
      internalApiBaseUrl: "http://kishaan-api:10000",
      fetchImpl: async () => {
        throw timeoutErr;
      },
    });
    expect(timeoutRes.status).toBe(504);
    expect(await timeoutRes.text()).not.toContain("kishaan-api");
  });

  it("suppresses unsafe upstream 3xx redirects pointing to internal or foreign origins", async () => {
    const req = new Request("https://kishaan.in/api/v1/auth/login", { method: "GET" });

    const blockedRedirect = await handleBffRequest(req, ["auth", "login"], {
      internalApiBaseUrl: "http://kishaan-api:10000",
      fetchImpl: async () =>
        new Response(null, {
          status: 302,
          headers: { location: "http://kishaan-api:10000/internal-admin" },
        }),
    });
    expect(blockedRedirect.status).toBe(502);
    expect(blockedRedirect.headers.has("location")).toBe(false);

    const rewrittenRedirect = await handleBffRequest(req, ["auth", "login"], {
      internalApiBaseUrl: "http://kishaan-api:10000",
      fetchImpl: async () =>
        new Response(null, {
          status: 307,
          headers: { location: "http://kishaan-api:10000/api/v1/auth/session?ok=1" },
        }),
    });
    expect(rewrittenRedirect.status).toBe(307);
    expect(rewrittenRedirect.headers.get("location")).toBe("/api/v1/auth/session?ok=1");
  });

  it("wires Next.js route handlers for GET/POST/PUT/PATCH/DELETE/OPTIONS cleanly", async () => {
    const originalFetch = globalThis.fetch;
    const originalInternal = process.env.INTERNAL_API_BASE_URL;
    process.env.INTERNAL_API_BASE_URL = "http://localhost:8000";

    globalThis.fetch = async (url, init) =>
      new Response(JSON.stringify({ url: String(url), method: init?.method }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });

    try {
      const ctx = { params: Promise.resolve({ path: ["properties", "123"] }) };
      for (const [handler, method] of [
        [GET, "GET"],
        [POST, "POST"],
        [PUT, "PUT"],
        [PATCH, "PATCH"],
        [DELETE, "DELETE"],
        [OPTIONS, "OPTIONS"],
      ] as const) {
        const nextReq = new NextRequest("http://localhost:3000/api/v1/properties/123", {
          method,
        });
        const res = await handler(nextReq, ctx);
        expect(res.status).toBe(200);
        const body = (await res.json()) as { url: string; method: string };
        expect(body.url).toBe("http://localhost:8000/api/v1/properties/123");
        expect(body.method).toBe(method);
      }
    } finally {
      globalThis.fetch = originalFetch;
      if (originalInternal === undefined) {
        delete process.env.INTERNAL_API_BASE_URL;
      } else {
        process.env.INTERNAL_API_BASE_URL = originalInternal;
      }
    }
  });
});
