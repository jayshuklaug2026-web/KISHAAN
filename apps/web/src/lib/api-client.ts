import { env } from "@/lib/env";

export const SESSION_HINT_KEY = "kishaan_session_hint";
export const AUTH_SYNC_CHANNEL = "kishaan-auth";
export const AUTH_REFRESH_LOCK_NAME = "kishaan_refresh_mutex";

const NO_BEARER_AUTH_PREFIXES = [
  "/api/v1/auth/otp/",
  "/api/v1/auth/login",
  "/api/v1/auth/refresh",
] as const;

const NO_REFRESH_RETRY_PREFIXES = [
  "/api/v1/auth/otp/",
  "/api/v1/auth/login",
  "/api/v1/auth/refresh",
  "/api/v1/auth/logout",
] as const;

const FORBIDDEN_R2_HEADERS = new Set([
  "authorization",
  "cookie",
  "x-request-id",
  "x-admin-reason",
  "content-length",
]);

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  instance: string;
  request_id?: string;
  errors?: Array<{
    loc: Array<string | number>;
    msg: string;
    type: string;
  }>;
}

export class ApiProblemError extends Error {
  public readonly problem: ProblemDetails;
  public readonly retryAfterSeconds: number | null;

  constructor(problem: ProblemDetails, retryAfterSeconds: number | null = null) {
    super(problem.detail);
    this.name = "ApiProblemError";
    this.problem = problem;
    this.retryAfterSeconds = retryAfterSeconds;
  }

  public isRetryable(): boolean {
    return (
      this.problem.status === 409 ||
      this.problem.status === 429 ||
      this.problem.status === 502 ||
      this.problem.status === 503 ||
      this.problem.status === 504
    );
  }

  public fieldErrors(): Record<string, string[]> {
    const grouped: Record<string, string[]> = {};
    if (!this.problem.errors) {
      return grouped;
    }
    for (const item of this.problem.errors) {
      const field = item.loc.map(String).join(".") || "_root";
      grouped[field] ??= [];
      grouped[field].push(item.msg);
    }
    return grouped;
  }
}

export interface ApiHealthResponse {
  status: string;
  service: string;
  version: string;
  environment?: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
  user_id: string;
  roles: string[];
}

export interface AuthBroadcastEvent {
  type: "SESSION_ESTABLISHED" | "LOGOUT" | "SESSION_REVOKED";
  generation: number;
}

export interface SyncStorageAdapter {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface SyncChannelAdapter {
  postMessage(message: AuthBroadcastEvent): void;
  addEventListener?(
    type: "message",
    listener: (event: MessageEvent<AuthBroadcastEvent>) => void,
  ): void;
  removeEventListener?(
    type: "message",
    listener: (event: MessageEvent<AuthBroadcastEvent>) => void,
  ): void;
  close?(): void;
}

export type LockRequestFn = <T>(name: string, callback: () => Promise<T>) => Promise<T>;

export interface CoordinatorOptions {
  fetchImpl?: typeof fetch;
  nowMs?: () => number;
  storage?: SyncStorageAdapter | null;
  channel?: SyncChannelAdapter | null;
  lockRequest?: LockRequestFn;
  apiBaseUrl?: string;
}

export interface ApiFetchInit extends RequestInit {
  skipAuth?: boolean;
  retryOnUnauthorized?: boolean;
  coordinator?: AuthSessionCoordinator;
  _retried?: boolean;
}

export function generateRequestId(): string {
  if (
    typeof globalThis.crypto !== "undefined" &&
    typeof globalThis.crypto.randomUUID === "function"
  ) {
    return globalThis.crypto.randomUUID();
  }
  return `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function parseRetryAfterSeconds(headers: Headers): number | null {
  const raw = headers.get("retry-after")?.trim();
  if (!raw || !/^\d+$/.test(raw)) {
    return null;
  }
  const seconds = Number(raw);
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
}

function isProblemDetails(payload: unknown): payload is ProblemDetails {
  if (typeof payload !== "object" || payload === null) {
    return false;
  }
  const record = payload as Record<string, unknown>;
  return (
    typeof record.title === "string" &&
    typeof record.status === "number" &&
    typeof record.detail === "string"
  );
}

function matchesPrefix(path: string, prefixes: readonly string[]): boolean {
  const cleanPath = path.split(/[?#]/, 1)[0] ?? path;
  return prefixes.some((prefix) => cleanPath.startsWith(prefix));
}

function getDefaultStorage(): SyncStorageAdapter | null {
  try {
    if (typeof globalThis.window !== "undefined" && globalThis.window.localStorage) {
      return globalThis.window.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

function getDefaultChannel(): SyncChannelAdapter | null {
  try {
    if (typeof globalThis.BroadcastChannel !== "undefined") {
      return new globalThis.BroadcastChannel(AUTH_SYNC_CHANNEL);
    }
  } catch {
    return null;
  }
  return null;
}

function getDefaultLockRequest(): LockRequestFn {
  return async <T>(name: string, callback: () => Promise<T>): Promise<T> => {
    const locks =
      typeof globalThis.navigator !== "undefined" ? globalThis.navigator.locks : undefined;
    if (locks && typeof locks.request === "function") {
      return locks.request(name, async () => callback());
    }
    return callback();
  };
}

export class AuthSessionCoordinator {
  private accessToken: string | null = null;
  private expiresAtMs: number | null = null;
  private userId: string | null = null;
  private roles: string[] = [];
  private sessionGeneration = 0;
  private refreshPromise: Promise<AuthTokenResponse | null> | null = null;
  private readonly listeners = new Set<() => void>();

  private readonly customFetch?: typeof fetch;
  private readonly nowMs: () => number;
  private readonly storage: SyncStorageAdapter | null;
  private readonly channel: SyncChannelAdapter | null;
  private readonly lockRequest: LockRequestFn;
  private readonly apiBaseUrlOverride?: string;
  private readonly channelListener?: (event: MessageEvent<AuthBroadcastEvent>) => void;

  constructor(options: CoordinatorOptions = {}) {
    this.customFetch = options.fetchImpl;
    this.nowMs = options.nowMs ?? (() => Date.now());
    this.storage =
      options.storage === undefined ? getDefaultStorage() : options.storage;
    this.channel =
      options.channel === undefined ? getDefaultChannel() : options.channel;
    this.lockRequest = options.lockRequest ?? getDefaultLockRequest();
    this.apiBaseUrlOverride = options.apiBaseUrl;

    if (this.channel && typeof this.channel.addEventListener === "function") {
      this.channelListener = (event: MessageEvent<AuthBroadcastEvent>) => {
        const msg = event.data;
        if (!msg || typeof msg.type !== "string") {
          return;
        }
        if (msg.type === "LOGOUT" || msg.type === "SESSION_REVOKED") {
          this.clearSession(msg.type, { broadcast: false });
        } else if (msg.type === "SESSION_ESTABLISHED") {
          this.writeSessionHint(true);
          this.emit();
        }
      };
      this.channel.addEventListener("message", this.channelListener);
    }
  }

  public destroy(): void {
    if (
      this.channel &&
      this.channelListener &&
      typeof this.channel.removeEventListener === "function"
    ) {
      this.channel.removeEventListener("message", this.channelListener);
    }
    this.channel?.close?.();
    this.listeners.clear();
  }

  public subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emit(): void {
    this.listeners.forEach((listener) => listener());
  }

  private writeSessionHint(active: boolean): void {
    if (!this.storage) {
      return;
    }
    try {
      if (active) {
        this.storage.setItem(SESSION_HINT_KEY, "1");
      } else {
        this.storage.removeItem(SESSION_HINT_KEY);
      }
    } catch {
      // Ignore storage quota/security exceptions cleanly
    }
  }

  public hasSessionHint(): boolean {
    if (!this.storage) {
      return false;
    }
    try {
      return this.storage.getItem(SESSION_HINT_KEY) === "1";
    } catch {
      return false;
    }
  }

  public getAccessToken(): string | null {
    return this.accessToken;
  }

  public getSessionSnapshot(): {
    authenticated: boolean;
    userId: string | null;
    roles: string[];
    expiresAtMs: number | null;
    generation: number;
  } {
    return {
      authenticated: this.accessToken !== null,
      userId: this.userId,
      roles: [...this.roles],
      expiresAtMs: this.expiresAtMs,
      generation: this.sessionGeneration,
    };
  }

  public setSession(bundle: AuthTokenResponse): void {
    this.sessionGeneration += 1;
    this.accessToken = bundle.access_token;
    this.expiresAtMs = this.nowMs() + bundle.expires_in_seconds * 1000;
    this.userId = bundle.user_id;
    this.roles = [...bundle.roles];
    this.writeSessionHint(true);
    this.postBroadcast({
      type: "SESSION_ESTABLISHED",
      generation: this.sessionGeneration,
    });
    this.emit();
  }

  public clearSession(
    reason: "LOGOUT" | "SESSION_REVOKED" = "LOGOUT",
    options: { broadcast?: boolean } = {},
  ): void {
    this.sessionGeneration += 1;
    this.accessToken = null;
    this.expiresAtMs = null;
    this.userId = null;
    this.roles = [];
    this.writeSessionHint(false);
    if (options.broadcast ?? true) {
      this.postBroadcast({
        type: reason,
        generation: this.sessionGeneration,
      });
    }
    this.emit();
  }

  private postBroadcast(event: AuthBroadcastEvent): void {
    if (!this.channel) {
      return;
    }
    try {
      // Broadcast strictly non-secret lifecycle signals (never JWT strings).
      this.channel.postMessage(event);
    } catch {
      // Ignore closed channel errors cleanly
    }
  }

  private getFetchImpl(): typeof fetch {
    return this.customFetch ?? globalThis.fetch;
  }

  private resolveUrl(path: string): string {
    const base = (this.apiBaseUrlOverride ?? env.apiBaseUrl).replace(/\/$/, "");
    return `${base}${path}`;
  }

  public async ensureFreshAccessToken(): Promise<AuthTokenResponse | null> {
    if (this.refreshPromise !== null) {
      return this.refreshPromise;
    }

    const startGeneration = this.sessionGeneration;
    const runRefresh = async (): Promise<AuthTokenResponse | null> => {
      try {
        return await this.lockRequest(AUTH_REFRESH_LOCK_NAME, async () => {
          if (this.sessionGeneration !== startGeneration) {
            return null;
          }

          const fetchImpl = this.getFetchImpl();
          const requestId = generateRequestId();
          const response = await fetchImpl(this.resolveUrl("/api/v1/auth/refresh"), {
            method: "POST",
            credentials: "include",
            headers: {
              Accept: "application/json, application/problem+json",
              "X-Request-ID": requestId,
            },
          });

          if (!response.ok) {
            if (
              (response.status === 401 || response.status === 403) &&
              this.sessionGeneration === startGeneration
            ) {
              this.clearSession("SESSION_REVOKED");
            }
            return null;
          }

          const payload = (await response.json()) as Partial<AuthTokenResponse>;
          if (
            this.sessionGeneration !== startGeneration ||
            typeof payload.access_token !== "string" ||
            payload.access_token.length === 0
          ) {
            return null;
          }

          const tokenBundle: AuthTokenResponse = {
            access_token: payload.access_token,
            token_type: payload.token_type ?? "bearer",
            expires_in_seconds:
              typeof payload.expires_in_seconds === "number"
                ? payload.expires_in_seconds
                : 900,
            user_id: typeof payload.user_id === "string" ? payload.user_id : "",
            roles: Array.isArray(payload.roles) ? payload.roles.map(String) : [],
          };

          this.accessToken = tokenBundle.access_token;
          this.expiresAtMs = this.nowMs() + tokenBundle.expires_in_seconds * 1000;
          this.userId = tokenBundle.user_id;
          this.roles = [...tokenBundle.roles];
          this.writeSessionHint(true);
          this.postBroadcast({
            type: "SESSION_ESTABLISHED",
            generation: this.sessionGeneration,
          });
          this.emit();
          return tokenBundle;
        });
      } catch {
        return null;
      } finally {
        this.refreshPromise = null;
      }
    };

    this.refreshPromise = runRefresh();
    return this.refreshPromise;
  }

  public async trySilentRestore(
    options: { protectedRoute?: boolean } = {},
  ): Promise<boolean> {
    if (this.accessToken !== null) {
      return true;
    }
    if (!options.protectedRoute && !this.hasSessionHint()) {
      return false;
    }
    const refreshed = await this.ensureFreshAccessToken();
    return refreshed !== null;
  }

  public async apiFetch<T>(path: string, init: ApiFetchInit = {}): Promise<T> {
    const {
      skipAuth = false,
      retryOnUnauthorized = true,
      coordinator: _ignoredCoordinator,
      _retried = false,
      ...requestInit
    } = init;
    void _ignoredCoordinator;

    const url = this.resolveUrl(path);
    const headers = new Headers(requestInit.headers);
    const requestId = headers.get("X-Request-ID") ?? generateRequestId();
    headers.set("X-Request-ID", requestId);
    headers.set("Accept", "application/json, application/problem+json");
    if (requestInit.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    const credentials = requestInit.credentials ?? "include";
    let attachedAuth = false;
    let tokenUsed: string | null = null;
    if (
      !skipAuth &&
      credentials !== "omit" &&
      !headers.has("Authorization") &&
      !matchesPrefix(path, NO_BEARER_AUTH_PREFIXES) &&
      this.accessToken !== null
    ) {
      tokenUsed = this.accessToken;
      headers.set("Authorization", `Bearer ${tokenUsed}`);
      attachedAuth = true;
    }

    const hadPriorSession = attachedAuth || this.hasSessionHint();
    const fetchImpl = this.getFetchImpl();
    const response = await fetchImpl(url, { ...requestInit, headers, credentials });

    if (
      response.status === 401 &&
      !_retried &&
      retryOnUnauthorized &&
      credentials !== "omit" &&
      !skipAuth &&
      hadPriorSession &&
      !matchesPrefix(path, NO_REFRESH_RETRY_PREFIXES)
    ) {
      let nextAccessToken: string | null = null;
      if (
        this.accessToken !== null &&
        tokenUsed !== null &&
        this.accessToken !== tokenUsed
      ) {
        nextAccessToken = this.accessToken;
      } else {
        const refreshed = await this.ensureFreshAccessToken();
        nextAccessToken = refreshed?.access_token ?? null;
      }
      if (nextAccessToken !== null) {
        const retryHeaders = new Headers(requestInit.headers);
        retryHeaders.set("X-Request-ID", generateRequestId());
        retryHeaders.set("Authorization", `Bearer ${nextAccessToken}`);
        return this.apiFetch<T>(path, {
          ...requestInit,
          headers: retryHeaders,
          credentials,
          skipAuth,
          retryOnUnauthorized: false,
          _retried: true,
        });
      }
    }

    const responseRequestId = response.headers.get("X-Request-ID") ?? requestId;
    const retryAfterSeconds = parseRetryAfterSeconds(response.headers);
    const contentType = response.headers.get("content-type") ?? "";
    const isJson =
      contentType.includes("application/json") ||
      contentType.includes("application/problem+json");

    const payload: unknown =
      response.status === 204 || response.headers.get("content-length") === "0"
        ? undefined
        : isJson
          ? await response.json()
          : await response.text();

    if (!response.ok) {
      if (response.status === 401 && _retried) {
        this.clearSession("SESSION_REVOKED");
      }
      if (isProblemDetails(payload)) {
        throw new ApiProblemError(
          {
            ...payload,
            request_id: payload.request_id ?? responseRequestId,
          },
          retryAfterSeconds,
        );
      }
      throw new ApiProblemError(
        {
          type: "about:blank",
          title: response.statusText || "Request Failed",
          status: response.status,
          detail:
            typeof payload === "string" && payload.length > 0
              ? payload
              : "Unexpected API error.",
          instance: path,
          request_id: responseRequestId,
        },
        retryAfterSeconds,
      );
    }

    return payload as T;
  }
}

export const authSession = new AuthSessionCoordinator();

export async function apiFetch<T>(
  path: string,
  init: ApiFetchInit = {},
): Promise<T> {
  const coordinator = init.coordinator ?? authSession;
  return coordinator.apiFetch<T>(path, init);
}

export function fetchApiLiveness(): Promise<ApiHealthResponse> {
  return apiFetch<ApiHealthResponse>("/health/live");
}

export async function r2DirectUpload(
  uploadUrl: string,
  body: BodyInit,
  options: {
    requiredHeaders?: Record<string, string>;
    fetchImpl?: typeof fetch;
    signal?: AbortSignal;
    nodeEnv?: string;
  } = {},
): Promise<void> {
  let parsed: URL;
  try {
    parsed = new URL(uploadUrl);
  } catch {
    throw new Error("Invalid presigned upload URL.");
  }

  const activeEnv = options.nodeEnv ?? process.env.NODE_ENV;
  if (parsed.protocol !== "https:" && (activeEnv === "production" || parsed.protocol !== "http:")) {
    throw new Error("Presigned upload URL must use a valid secure origin.");
  }

  const sanitizedHeaders = new Headers();
  if (options.requiredHeaders) {
    for (const [rawKey, value] of Object.entries(options.requiredHeaders)) {
      const lower = rawKey.trim().toLowerCase();
      if (!lower || FORBIDDEN_R2_HEADERS.has(lower)) {
        continue;
      }
      sanitizedHeaders.set(rawKey, value);
    }
  }

  const fetchImpl = options.fetchImpl ?? globalThis.fetch;
  const response = await fetchImpl(parsed.toString(), {
    method: "PUT",
    headers: sanitizedHeaders,
    body,
    credentials: "omit",
    signal: options.signal,
  });

  if (!response.ok) {
    throw new ApiProblemError(
      {
        type: "https://kishaan.in/problems/storage-upload-failed",
        title: "Object Storage Upload Failed",
        status: response.status,
        detail: `Direct object storage upload failed with status ${response.status}.`,
        instance: parsed.origin,
      },
      parseRetryAfterSeconds(response.headers),
    );
  }
}
