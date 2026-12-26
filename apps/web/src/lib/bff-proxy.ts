import { isIP } from "node:net";

export const ALLOWED_BFF_METHODS = new Set([
  "GET",
  "POST",
  "PUT",
  "PATCH",
  "DELETE",
  "OPTIONS",
]);

const ALLOWED_REQUEST_HEADERS = new Set([
  "accept",
  "accept-language",
  "authorization",
  "content-type",
  "cookie",
  "idempotency-key",
  "origin",
  "sec-fetch-site",
  "user-agent",
  "x-admin-reason",
  "x-request-id",
]);

const ALLOWED_RESPONSE_HEADERS = new Set([
  "cache-control",
  "content-disposition",
  "content-type",
  "etag",
  "retry-after",
  "vary",
  "www-authenticate",
  "x-request-id",
]);

const NULL_BODY_STATUSES = new Set([204, 205, 304]);
const HOSTPORT_REGEX = /^[a-zA-Z0-9.-]+(?::(\d{1,5}))?$/;
const UNSAFE_RAW_PATH_REGEX = /(?:\\|%5c|%2e|%2f|\/\/|\0|\r|\n)/i;
const CONTROL_CHAR_REGEX = /[\r\n\0]/;
const DEFAULT_DEV_API_BASE_URL = "http://localhost:8000";
const DEFAULT_UPSTREAM_TIMEOUT_MS = 30_000;

export class BffProxyError extends Error {
  public readonly status: number;
  public readonly title: string;
  public readonly type: string;

  constructor(status: number, title: string, detail: string, type = "about:blank") {
    super(detail);
    this.name = "BffProxyError";
    this.status = status;
    this.title = title;
    this.type = type;
  }
}

export interface BffHandlerDeps {
  fetchImpl?: typeof fetch;
  internalApiBaseUrl?: string;
  nodeEnv?: string;
  peerIp?: string;
  timeoutMs?: number;
}

function createRequestId(): string {
  if (
    typeof globalThis.crypto !== "undefined" &&
    typeof globalThis.crypto.randomUUID === "function"
  ) {
    return globalThis.crypto.randomUUID();
  }
  return `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function problemResponse(
  error: BffProxyError,
  instance: string,
  requestId: string,
): Response {
  const body = JSON.stringify({
    type: error.type,
    title: error.title,
    status: error.status,
    detail: error.message,
    instance,
    request_id: requestId,
  });
  return new Response(body, {
    status: error.status,
    headers: {
      "content-type": "application/problem+json",
      "cache-control": "no-store",
      "x-request-id": requestId,
    },
  });
}

export function resolveInternalApiBaseUrl(
  rawValue: string | undefined = process.env.INTERNAL_API_BASE_URL,
  nodeEnv: string | undefined = process.env.NODE_ENV,
): string {
  const trimmed = rawValue?.trim() ?? "";
  if (!trimmed) {
    if (nodeEnv === "production") {
      throw new BffProxyError(
        503,
        "Service Unavailable",
        "Upstream API service is temporarily unavailable.",
        "https://kishaan.in/problems/service-unavailable",
      );
    }
    return DEFAULT_DEV_API_BASE_URL;
  }

  let candidate = trimmed;
  if (!candidate.includes("://")) {
    const match = HOSTPORT_REGEX.exec(candidate);
    if (!match) {
      throw new BffProxyError(
        503,
        "Service Unavailable",
        "Upstream API configuration is invalid.",
        "https://kishaan.in/problems/service-unavailable",
      );
    }
    if (match[1]) {
      const port = Number(match[1]);
      if (!Number.isInteger(port) || port < 1 || port > 65535) {
        throw new BffProxyError(
          503,
          "Service Unavailable",
          "Upstream API configuration is invalid.",
          "https://kishaan.in/problems/service-unavailable",
        );
      }
    }
    candidate = `http://${candidate}`;
  }

  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    throw new BffProxyError(
      503,
      "Service Unavailable",
      "Upstream API configuration is invalid.",
      "https://kishaan.in/problems/service-unavailable",
    );
  }

  if (
    (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.search !== "" ||
    parsed.hash !== "" ||
    (parsed.pathname !== "" && parsed.pathname !== "/")
  ) {
    throw new BffProxyError(
      503,
      "Service Unavailable",
      "Upstream API configuration is invalid.",
      "https://kishaan.in/problems/service-unavailable",
    );
  }

  return parsed.origin;
}

export function buildUpstreamUrl(
  baseOrigin: string,
  pathSegments: string[],
  search: string,
  rawRequestUrl?: string,
): string {
  if (!Array.isArray(pathSegments) || pathSegments.length === 0) {
    throw new BffProxyError(
      400,
      "Bad Request",
      "API path is required.",
      "https://kishaan.in/problems/validation-error",
    );
  }

  if (rawRequestUrl) {
    const withoutQueryOrHash = rawRequestUrl.split(/[?#]/, 1)[0] ?? "";
    const rawPathname = withoutQueryOrHash.replace(/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^/]+/, "");
    if (UNSAFE_RAW_PATH_REGEX.test(rawPathname) || rawPathname.includes("..")) {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Invalid characters in API path.",
        "https://kishaan.in/problems/validation-error",
      );
    }
  }

  const sanitizedSegments: string[] = [];
  for (const segment of pathSegments) {
    if (
      typeof segment !== "string" ||
      segment.length === 0 ||
      segment === "." ||
      segment === ".." ||
      CONTROL_CHAR_REGEX.test(segment) ||
      segment.includes("/") ||
      segment.includes("\\") ||
      segment.includes("@") ||
      /\s/.test(segment) ||
      /%2e|%2f|%5c/i.test(segment)
    ) {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Invalid API path segment.",
        "https://kishaan.in/problems/validation-error",
      );
    }

    let decoded: string;
    try {
      decoded = decodeURIComponent(segment);
    } catch {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Malformed percent-encoding in API path.",
        "https://kishaan.in/problems/validation-error",
      );
    }

    if (
      decoded.length === 0 ||
      decoded === "." ||
      decoded === ".." ||
      CONTROL_CHAR_REGEX.test(decoded) ||
      decoded.includes("/") ||
      decoded.includes("\\") ||
      decoded.includes("@") ||
      /\s/.test(decoded)
    ) {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Invalid decoded API path segment.",
        "https://kishaan.in/problems/validation-error",
      );
    }

    sanitizedSegments.push(encodeURIComponent(decoded));
  }

  const target = `${baseOrigin}/api/v1/${sanitizedSegments.join("/")}${search}`;
  let verified: URL;
  try {
    verified = new URL(target);
  } catch {
    throw new BffProxyError(
      400,
      "Bad Request",
      "Invalid upstream API URL.",
      "https://kishaan.in/problems/validation-error",
    );
  }

  if (verified.origin !== baseOrigin || !verified.pathname.startsWith("/api/v1/")) {
    throw new BffProxyError(
      400,
      "Bad Request",
      "Invalid upstream target path.",
      "https://kishaan.in/problems/validation-error",
    );
  }

  return verified.toString();
}

function normalizeValidIp(raw: string | null | undefined): string | null {
  if (!raw) {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed || CONTROL_CHAR_REGEX.test(trimmed)) {
    return null;
  }
  return isIP(trimmed) !== 0 ? trimmed : null;
}

export function buildUpstreamHeaders(
  incomingHeaders: Headers,
  options?: { peerIp?: string; fallbackProto?: string },
): { headers: Headers; requestId: string } {
  const upstreamHeaders = new Headers();

  incomingHeaders.forEach((value, rawKey) => {
    const key = rawKey.toLowerCase();
    if (CONTROL_CHAR_REGEX.test(key) || CONTROL_CHAR_REGEX.test(value)) {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Invalid header characters.",
        "https://kishaan.in/problems/validation-error",
      );
    }
    if (ALLOWED_REQUEST_HEADERS.has(key)) {
      upstreamHeaders.set(key, value);
    }
  });

  const existingRequestId = upstreamHeaders.get("x-request-id")?.trim();
  const requestId =
    existingRequestId && existingRequestId.length <= 128
      ? existingRequestId
      : createRequestId();
  upstreamHeaders.set("x-request-id", requestId);

  const rawXff = incomingHeaders.get("x-forwarded-for");
  const validHops: string[] = [];
  if (rawXff) {
    if (CONTROL_CHAR_REGEX.test(rawXff)) {
      throw new BffProxyError(
        400,
        "Bad Request",
        "Invalid X-Forwarded-For header.",
        "https://kishaan.in/problems/validation-error",
      );
    }
    // Scan right-to-left so malformed trailing hops invalidate earlier untrusted hops.
    const parts = rawXff.split(",");
    for (let i = parts.length - 1; i >= 0; i -= 1) {
      const ip = normalizeValidIp(parts[i]);
      if (ip === null) {
        break;
      }
      validHops.unshift(ip);
    }
  }

  // Never trust or append unauthenticated X-Real-IP headers; append peerIp only when
  // explicitly supplied by a trusted server runtime adapter.
  const peerCandidate = normalizeValidIp(options?.peerIp);
  if (peerCandidate && validHops[validHops.length - 1] !== peerCandidate) {
    validHops.push(peerCandidate);
  }

  if (validHops.length > 0) {
    upstreamHeaders.set("x-forwarded-for", validHops.join(", "));
  }

  const incomingProto = incomingHeaders.get("x-forwarded-proto")?.trim().toLowerCase();
  const proto =
    incomingProto === "https" || incomingProto === "http"
      ? incomingProto
      : options?.fallbackProto === "https" || options?.fallbackProto === "http"
        ? options.fallbackProto
        : undefined;
  if (proto) {
    upstreamHeaders.set("x-forwarded-proto", proto);
  }

  return { headers: upstreamHeaders, requestId };
}

function getSetCookies(headers: Headers): string[] {
  const maybeHeaders = headers as Headers & { getSetCookie?: () => string[] };
  if (typeof maybeHeaders.getSetCookie === "function") {
    return maybeHeaders.getSetCookie();
  }
  const single = headers.get("set-cookie");
  return single ? [single] : [];
}

function sanitizeRedirectLocation(
  rawLocation: string | null,
  baseOrigin: string,
): string | null {
  if (!rawLocation || CONTROL_CHAR_REGEX.test(rawLocation)) {
    return null;
  }
  if (rawLocation.startsWith("/api/v1/")) {
    return rawLocation;
  }
  try {
    const parsed = new URL(rawLocation);
    if (parsed.origin === baseOrigin && parsed.pathname.startsWith("/api/v1/")) {
      return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    }
  } catch {
    return null;
  }
  return null;
}

export async function handleBffRequest(
  request: Request,
  pathSegments: string[],
  deps: BffHandlerDeps = {},
): Promise<Response> {
  const incomingRequestId = request.headers.get("x-request-id")?.trim();
  const fallbackRequestId =
    incomingRequestId &&
    incomingRequestId.length <= 128 &&
    !CONTROL_CHAR_REGEX.test(incomingRequestId)
      ? incomingRequestId
      : createRequestId();

  let requestPath = "/api/v1";
  let requestSearch = "";
  let requestProto: string | undefined;
  try {
    const parsedIncoming = new URL(request.url, "http://localhost");
    requestPath = parsedIncoming.pathname;
    requestSearch = parsedIncoming.search;
    requestProto = parsedIncoming.protocol.replace(/:$/, "");
  } catch {
    return problemResponse(
      new BffProxyError(
        400,
        "Bad Request",
        "Malformed request URL.",
        "https://kishaan.in/problems/validation-error",
      ),
      "/api/v1",
      fallbackRequestId,
    );
  }

  const method = request.method.toUpperCase();
  if (!ALLOWED_BFF_METHODS.has(method)) {
    return problemResponse(
      new BffProxyError(
        405,
        "Method Not Allowed",
        `HTTP method ${method} is not supported on this endpoint.`,
        "https://kishaan.in/problems/method-not-allowed",
      ),
      requestPath,
      fallbackRequestId,
    );
  }

  let baseOrigin: string;
  let upstreamUrl: string;
  let upstreamHeaders: Headers;
  let requestId: string;

  try {
    baseOrigin = resolveInternalApiBaseUrl(
      deps.internalApiBaseUrl,
      deps.nodeEnv,
    );
    upstreamUrl = buildUpstreamUrl(
      baseOrigin,
      pathSegments,
      requestSearch,
      request.url,
    );
    const built = buildUpstreamHeaders(request.headers, {
      peerIp: deps.peerIp,
      fallbackProto: requestProto,
    });
    upstreamHeaders = built.headers;
    requestId = built.requestId;
  } catch (err: unknown) {
    if (err instanceof BffProxyError) {
      return problemResponse(err, requestPath, fallbackRequestId);
    }
    return problemResponse(
      new BffProxyError(
        500,
        "Internal Server Error",
        "Unexpected request preprocessing failure.",
      ),
      requestPath,
      fallbackRequestId,
    );
  }

  let body: ArrayBuffer | undefined;
  if (method !== "GET" && method !== "OPTIONS" && method !== "HEAD") {
    const buffer = await request.arrayBuffer();
    if (buffer.byteLength > 0) {
      body = buffer;
    }
  }

  const fetchImpl = deps.fetchImpl ?? globalThis.fetch;
  const timeoutMs = deps.timeoutMs ?? DEFAULT_UPSTREAM_TIMEOUT_MS;
  const controller = new AbortController();
  const timeoutHandle = setTimeout(() => controller.abort(), timeoutMs);

  let upstreamResponse: Response;
  try {
    upstreamResponse = await fetchImpl(upstreamUrl, {
      method,
      headers: upstreamHeaders,
      body,
      redirect: "manual",
      signal: controller.signal,
    });
  } catch (err: unknown) {
    clearTimeout(timeoutHandle);
    const isTimeout = err instanceof Error && err.name === "AbortError";
    return problemResponse(
      new BffProxyError(
        isTimeout ? 504 : 503,
        isTimeout ? "Gateway Timeout" : "Service Unavailable",
        isTimeout
          ? "Upstream API request timed out."
          : "Upstream API service is unreachable.",
        isTimeout
          ? "https://kishaan.in/problems/gateway-timeout"
          : "https://kishaan.in/problems/service-unavailable",
      ),
      requestPath,
      requestId,
    );
  }
  clearTimeout(timeoutHandle);

  if (upstreamResponse.status >= 300 && upstreamResponse.status < 400) {
    const safeLocation = sanitizeRedirectLocation(
      upstreamResponse.headers.get("location"),
      baseOrigin,
    );
    if (!safeLocation) {
      return problemResponse(
        new BffProxyError(
          502,
          "Bad Gateway",
          "Upstream redirect suppressed.",
          "https://kishaan.in/problems/bad-gateway",
        ),
        requestPath,
        requestId,
      );
    }
    const redirectHeaders = new Headers({
      location: safeLocation,
      "x-request-id": upstreamResponse.headers.get("x-request-id") ?? requestId,
    });
    for (const cookie of getSetCookies(upstreamResponse.headers)) {
      redirectHeaders.append("set-cookie", cookie);
    }
    return new Response(null, {
      status: upstreamResponse.status,
      headers: redirectHeaders,
    });
  }

  const responseHeaders = new Headers();
  upstreamResponse.headers.forEach((value, rawKey) => {
    const key = rawKey.toLowerCase();
    if (ALLOWED_RESPONSE_HEADERS.has(key)) {
      responseHeaders.set(key, value);
    }
  });
  if (!responseHeaders.has("x-request-id")) {
    responseHeaders.set("x-request-id", requestId);
  }
  for (const cookie of getSetCookies(upstreamResponse.headers)) {
    responseHeaders.append("set-cookie", cookie);
  }

  if (NULL_BODY_STATUSES.has(upstreamResponse.status)) {
    return new Response(null, {
      status: upstreamResponse.status,
      headers: responseHeaders,
    });
  }

  const responseBody = await upstreamResponse.arrayBuffer();
  return new Response(responseBody, {
    status: upstreamResponse.status,
    headers: responseHeaders,
  });
}
