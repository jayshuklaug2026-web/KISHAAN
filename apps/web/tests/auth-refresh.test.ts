import { describe, expect, it } from "vitest";

import {
  ApiProblemError,
  type AuthBroadcastEvent,
  AuthSessionCoordinator,
  type AuthTokenResponse,
  SESSION_HINT_KEY,
  type SyncChannelAdapter,
  type SyncStorageAdapter,
  apiFetch,
  parseRetryAfterSeconds,
  r2DirectUpload,
} from "@/lib/api-client";

function makeMemoryStorage(): SyncStorageAdapter & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => {
      data.set(k, v);
    },
    removeItem: (k) => {
      data.delete(k);
    },
  };
}

function makeFakeChannel(): SyncChannelAdapter & {
  events: AuthBroadcastEvent[];
  emitIncoming: (msg: AuthBroadcastEvent) => void;
} {
  const events: AuthBroadcastEvent[] = [];
  const listeners = new Set<(event: MessageEvent<AuthBroadcastEvent>) => void>();
  return {
    events,
    postMessage: (message) => {
      events.push(message);
    },
    addEventListener: (_type, listener) => {
      listeners.add(listener);
    },
    removeEventListener: (_type, listener) => {
      listeners.delete(listener);
    },
    emitIncoming: (msg) => {
      const event = { data: msg } as MessageEvent<AuthBroadcastEvent>;
      listeners.forEach((listener) => listener(event));
    },
  };
}

function tokenResponse(accessToken: string, userId = "usr-1"): AuthTokenResponse {
  return {
    access_token: accessToken,
    token_type: "bearer",
    expires_in_seconds: 900,
    user_id: userId,
    roles: ["farmer"],
  };
}

describe("AuthSessionCoordinator & Single-Flight Refresh Mutex (T4-01)", () => {
  it("coalesces 5 concurrent 401 calls into exactly 1 POST /api/v1/auth/refresh and retries once", async () => {
    const storage = makeMemoryStorage();
    const channel = makeFakeChannel();
    let refreshCalls = 0;
    let meCalls = 0;

    let releaseRefresh!: () => void;
    const refreshBarrier = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });

    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        expect(init?.credentials).toBe("include");
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        await refreshBarrier;
        return new Response(JSON.stringify(tokenResponse("fresh-jwt-2")), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }

      meCalls += 1;
      const authHeader = new Headers(init?.headers).get("Authorization");
      if (authHeader === "Bearer fresh-jwt-2") {
        return new Response(JSON.stringify({ user_id: "usr-1", ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({
          type: "https://kishaan.in/problems/unauthorized",
          title: "Unauthorized",
          status: 401,
          detail: "Token expired.",
          instance: url,
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
    };

    const coordinator = new AuthSessionCoordinator({
      fetchImpl: mockFetch,
      storage,
      channel,
      apiBaseUrl: "",
    });
    coordinator.setSession(tokenResponse("expired-jwt-1"));

    const pending = Promise.all([
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator }),
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator }),
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator }),
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator }),
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator }),
    ]);

    // Give microtasks a tick so all 5 hit initial 401 and coalesce on the refresh barrier
    await new Promise((r) => setTimeout(r, 10));
    expect(refreshCalls).toBe(1);
    releaseRefresh();

    const results = await pending;
    expect(results).toHaveLength(5);
    expect(results.every((r) => r.ok)).toBe(true);
    expect(refreshCalls).toBe(1);
    expect(meCalls).toBe(10);
    expect(coordinator.getAccessToken()).toBe("fresh-jwt-2");

    // Storage carries only non-secret hint "1", and BroadcastChannel carries zero JWTs
    expect(storage.data.get(SESSION_HINT_KEY)).toBe("1");
    expect(JSON.stringify([...storage.data.entries()])).not.toContain("fresh-jwt-2");
    expect(JSON.stringify(channel.events)).not.toContain("fresh-jwt-2");
  });

  it("serializes cross-tab refresh locks and revokes session without infinite retry loops on 401", async () => {
    const storage = makeMemoryStorage();
    const channel = makeFakeChannel();
    const lockOrder: string[] = [];
    let refreshCount = 0;

    let activeLock = Promise.resolve();
    const serializedLock = async <T>(_name: string, cb: () => Promise<T>): Promise<T> => {
      const prev = activeLock;
      let unlock!: () => void;
      activeLock = new Promise<void>((resolve) => {
        unlock = resolve;
      });
      await prev;
      try {
        lockOrder.push("acquired");
        return await cb();
      } finally {
        lockOrder.push("released");
        unlock();
      }
    };

    const failFetch: typeof fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCount += 1;
        return new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/unauthorized",
            title: "Unauthorized",
            status: 401,
            detail: "Refresh token family revoked.",
            instance: "/api/v1/auth/refresh",
          }),
          { status: 401, headers: { "content-type": "application/problem+json" } },
        );
      }
      return new Response(
        JSON.stringify({
          type: "https://kishaan.in/problems/unauthorized",
          title: "Unauthorized",
          status: 401,
          detail: "Access token expired.",
          instance: url,
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
    };

    const coord = new AuthSessionCoordinator({
      fetchImpl: failFetch,
      storage,
      channel,
      lockRequest: serializedLock,
      apiBaseUrl: "",
    });
    coord.setSession(tokenResponse("stale-jwt"));

    await expect(apiFetch("/api/v1/storage/assets", { coordinator: coord })).rejects.toSatisfy(
      (err: unknown) => err instanceof ApiProblemError && err.problem.status === 401,
    );

    expect(refreshCount).toBe(1);
    expect(lockOrder).toEqual(["acquired", "released"]);
    expect(coord.getAccessToken()).toBeNull();
    expect(storage.data.has(SESSION_HINT_KEY)).toBe(false);
    expect(channel.events.at(-1)?.type).toBe("SESSION_REVOKED");
  });

  it("caps retry attempts to at most 1 when retried request still returns 401", async () => {
    const storage = makeMemoryStorage();
    let refreshCalls = 0;
    let protectedCalls = 0;

    const always401Protected: typeof fetch = async (input) => {
      if (String(input).endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return new Response(JSON.stringify(tokenResponse("fresh-but-rejected")), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      protectedCalls += 1;
      return new Response(
        JSON.stringify({
          type: "https://kishaan.in/problems/unauthorized",
          title: "Unauthorized",
          status: 401,
          detail: "Still unauthorized.",
          instance: String(input),
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
    };

    const coord = new AuthSessionCoordinator({
      fetchImpl: always401Protected,
      storage,
      channel: makeFakeChannel(),
      apiBaseUrl: "",
    });
    coord.setSession(tokenResponse("old-jwt"));

    await expect(apiFetch("/api/v1/users/me", { coordinator: coord })).rejects.toThrow(
      ApiProblemError,
    );
    expect(refreshCalls).toBe(1);
    expect(protectedCalls).toBe(2);
    expect(coord.getAccessToken()).toBeNull();
  });

  it("prevents in-flight refresh from resurrecting session if logout occurs mid-flight", async () => {
    const storage = makeMemoryStorage();
    const channel = makeFakeChannel();
    let resolveRefresh!: () => void;
    const barrier = new Promise<void>((r) => {
      resolveRefresh = r;
    });

    const coord = new AuthSessionCoordinator({
      storage,
      channel,
      apiBaseUrl: "",
      fetchImpl: async () => {
        await barrier;
        return new Response(JSON.stringify(tokenResponse("zombie-token")), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
    });
    coord.setSession(tokenResponse("initial-token"));

    const refreshTask = coord.ensureFreshAccessToken();
    await new Promise((r) => setTimeout(r, 10));

    // User clicks logout while refresh request is still suspended in flight
    coord.clearSession("LOGOUT");
    resolveRefresh();

    const result = await refreshTask;
    expect(result).toBeNull();
    expect(coord.getAccessToken()).toBeNull();
    expect(storage.data.has(SESSION_HINT_KEY)).toBe(false);
  });

  it("gates trySilentRestore away from anonymous public visits and responds to cross-tab LOGOUT", async () => {
    const storage = makeMemoryStorage();
    const channel = makeFakeChannel();
    let refreshCalls = 0;

    const coord = new AuthSessionCoordinator({
      storage,
      channel,
      apiBaseUrl: "",
      fetchImpl: async () => {
        refreshCalls += 1;
        return new Response(JSON.stringify(tokenResponse("restored-jwt")), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
    });

    // Public anonymous landing visit -> 0 refresh HTTP calls
    expect(await coord.trySilentRestore({ protectedRoute: false })).toBe(false);
    expect(refreshCalls).toBe(0);

    // Protected route -> performs 1 silent restore
    expect(await coord.trySilentRestore({ protectedRoute: true })).toBe(true);
    expect(refreshCalls).toBe(1);
    expect(coord.getAccessToken()).toBe("restored-jwt");

    // Cross-tab LOGOUT clears local token without echoing broadcast loops
    const eventsBefore = channel.events.length;
    channel.emitIncoming({ type: "LOGOUT", generation: 99 });
    expect(coord.getAccessToken()).toBeNull();
    expect(channel.events.length).toBe(eventsBefore);
  });

  it("parses Retry-After headers and isolates r2DirectUpload credentials and forbidden headers", async () => {
    const hdrs = new Headers({ "Retry-After": "12" });
    expect(parseRetryAfterSeconds(hdrs)).toBe(12);
    expect(parseRetryAfterSeconds(new Headers())).toBeNull();

    let capturedUrl = "";
    let capturedInit: RequestInit | undefined;
    await r2DirectUpload("https://r2.example.cloudflarestorage.com/presigned?sig=abc", "bytes", {
      requiredHeaders: {
        "Content-Type": "image/jpeg",
        Authorization: "Bearer leak-should-strip",
        Cookie: "kishaan_refresh=leak",
        "X-Request-ID": "strip-me",
        "Content-Length": "999",
      },
      fetchImpl: async (url, init) => {
        capturedUrl = String(url);
        capturedInit = init;
        return new Response(null, { status: 200 });
      },
      nodeEnv: "production",
    });

    expect(capturedUrl).toBe("https://r2.example.cloudflarestorage.com/presigned?sig=abc");
    expect(capturedInit?.credentials).toBe("omit");
    expect(capturedInit?.method).toBe("PUT");
    const sent = new Headers(capturedInit?.headers);
    expect(sent.get("Content-Type")).toBe("image/jpeg");
    expect(sent.has("Authorization")).toBe(false);
    expect(sent.has("Cookie")).toBe(false);
    expect(sent.has("X-Request-ID")).toBe(false);
    expect(sent.has("Content-Length")).toBe(false);

    await expect(
      r2DirectUpload("http://insecure.r2.example/put", "bytes", { nodeEnv: "production" }),
    ).rejects.toThrow("valid secure origin");
  });

  it("3D3-F01: two concurrent tabs rotate zero-grace refresh cookie sequentially without family revocation", async () => {
    const sharedStorage = makeMemoryStorage();
    const sharedBus = new Set<(event: MessageEvent<AuthBroadcastEvent>) => void>();
    const makeConnectedChannel = (): SyncChannelAdapter => ({
      postMessage: (msg) => {
        const evt = { data: msg } as MessageEvent<AuthBroadcastEvent>;
        sharedBus.forEach((cb) => cb(evt));
      },
      addEventListener: (_t, cb) => sharedBus.add(cb),
      removeEventListener: (_t, cb) => sharedBus.delete(cb),
    });

    let activeLock = Promise.resolve();
    const sharedWebLock = async <T>(_name: string, cb: () => Promise<T>): Promise<T> => {
      const prev = activeLock;
      let unlock!: () => void;
      activeLock = new Promise<void>((r) => {
        unlock = r;
      });
      await prev;
      try {
        return await cb();
      } finally {
        unlock();
      }
    };

    // Simulated server HttpOnly cookie jar with zero-grace reuse revocation
    let cookieJarRefreshToken = "rt-1";
    let familyRevoked = false;
    let rotationSeq = 1;

    const sharedServerFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        const presented = cookieJarRefreshToken;
        await new Promise((r) => setTimeout(r, 10));
        if (familyRevoked || presented !== `rt-${rotationSeq}`) {
          familyRevoked = true;
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/unauthorized",
              title: "Unauthorized",
              status: 401,
              detail: "Refresh reuse detected.",
              instance: url,
            }),
            { status: 401, headers: { "content-type": "application/problem+json" } },
          );
        }
        rotationSeq += 1;
        cookieJarRefreshToken = `rt-${rotationSeq}`;
        return new Response(JSON.stringify(tokenResponse(`jwt-${rotationSeq}`)), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }

      const auth = new Headers(init?.headers).get("Authorization");
      if (auth === "Bearer jwt-2" || auth === "Bearer jwt-3") {
        return new Response(JSON.stringify({ ok: true, token: auth }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({
          type: "https://kishaan.in/problems/unauthorized",
          title: "Unauthorized",
          status: 401,
          detail: "Expired access token.",
          instance: url,
        }),
        { status: 401, headers: { "content-type": "application/problem+json" } },
      );
    };

    const tabA = new AuthSessionCoordinator({
      fetchImpl: sharedServerFetch,
      storage: sharedStorage,
      channel: makeConnectedChannel(),
      lockRequest: sharedWebLock,
      apiBaseUrl: "",
    });
    const tabB = new AuthSessionCoordinator({
      fetchImpl: sharedServerFetch,
      storage: sharedStorage,
      channel: makeConnectedChannel(),
      lockRequest: sharedWebLock,
      apiBaseUrl: "",
    });

    tabA.setSession(tokenResponse("jwt-1-expired"));
    tabB.setSession(tokenResponse("jwt-1-expired"));

    const [resA, resB] = await Promise.all([
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator: tabA }),
      apiFetch<{ ok: boolean }>("/api/v1/users/me", { coordinator: tabB }),
    ]);

    expect(resA.ok).toBe(true);
    expect(resB.ok).toBe(true);
    expect(familyRevoked).toBe(false);
    expect(rotationSeq).toBe(3); // Sequential rt-1 -> rt-2 -> rt-3 with zero reuse collision
    expect(tabA.getAccessToken()).toBe("jwt-2");
    expect(tabB.getAccessToken()).toBe("jwt-3");

    // Cross-tab logout in Tab A clears Tab B cleanly
    tabA.clearSession("LOGOUT");
    expect(tabA.getAccessToken()).toBeNull();
    expect(tabB.getAccessToken()).toBeNull();
  });
});
