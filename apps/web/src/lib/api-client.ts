import { env } from "@/lib/env";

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

  constructor(problem: ProblemDetails) {
    super(problem.detail);
    this.name = "ApiProblemError";
    this.problem = problem;
  }
}

export interface ApiHealthResponse {
  status: string;
  service: string;
  version: string;
  environment?: string;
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

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const url = `${env.apiBaseUrl.replace(/\/$/, "")}${path}`;
  const headers = new Headers(init.headers);
  const requestId = headers.get("X-Request-ID") ?? generateRequestId();
  headers.set("X-Request-ID", requestId);
  headers.set("Accept", "application/json, application/problem+json");
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const credentials = init.credentials ?? "include";
  const response = await fetch(url, { ...init, headers, credentials });
  const responseRequestId = response.headers.get("X-Request-ID") ?? requestId;
  const contentType = response.headers.get("content-type") ?? "";
  const isJson =
    contentType.includes("application/json") ||
    contentType.includes("application/problem+json");

  const payload: unknown = isJson ? await response.json() : await response.text();

  if (!response.ok) {
    if (isProblemDetails(payload)) {
      throw new ApiProblemError({
        ...payload,
        request_id: payload.request_id ?? responseRequestId,
      });
    }
    throw new ApiProblemError({
      type: "about:blank",
      title: response.statusText || "Request Failed",
      status: response.status,
      detail:
        typeof payload === "string" && payload.length > 0
          ? payload
          : "Unexpected API error.",
      instance: path,
      request_id: responseRequestId,
    });
  }

  return payload as T;
}

export function fetchApiLiveness(): Promise<ApiHealthResponse> {
  return apiFetch<ApiHealthResponse>("/health/live");
}
