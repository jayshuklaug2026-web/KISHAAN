const AUTHENTICATED_ROUTE_PREFIXES = ["/auth", "/dashboard", "/admin"] as const;
const EXCLUDED_PATH_PREFIXES = ["/_next/static", "/_next/image", "/api"] as const;

export function generateCspNonce(): string {
  const bytes = new Uint8Array(16);
  if (
    typeof globalThis.crypto === "undefined" ||
    typeof globalThis.crypto.getRandomValues !== "function"
  ) {
    throw new Error("Cryptographic RNG unavailable for CSP nonce generation.");
  }
  globalThis.crypto.getRandomValues(bytes);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]!);
  }
  return btoa(binary);
}

export function isExcludedCspPath(pathname: string): boolean {
  if (pathname === "/favicon.ico") {
    return true;
  }
  return EXCLUDED_PATH_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

export function isAuthenticatedCspPath(pathname: string): boolean {
  return AUTHENTICATED_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

function normalizeAllowedOrigin(
  rawValue: string | undefined,
  { requireHttpsInProd = false, isProduction = false } = {},
): string | null {
  const trimmed = rawValue?.trim();
  if (!trimmed || trimmed === "*") {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return null;
    }
    if (parsed.username || parsed.password || parsed.search || parsed.hash) {
      return null;
    }
    if (isProduction && requireHttpsInProd && parsed.protocol !== "https:") {
      return null;
    }
    return parsed.origin;
  } catch {
    return null;
  }
}

export interface BuildCspOptions {
  nonce?: string;
  isDevelopment?: boolean;
  isProduction?: boolean;
  apiBaseUrl?: string;
  objectStorageOrigin?: string;
}

export function buildContentSecurityPolicy(options: BuildCspOptions = {}): string {
  const isDev = options.isDevelopment ?? process.env.NODE_ENV === "development";
  const isProd = options.isProduction ?? process.env.NODE_ENV === "production";

  const apiOrigin = normalizeAllowedOrigin(
    options.apiBaseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL,
  );
  const storageOrigin = normalizeAllowedOrigin(
    options.objectStorageOrigin ?? process.env.NEXT_PUBLIC_OBJECT_STORAGE_ORIGIN,
    { requireHttpsInProd: true, isProduction: isProd },
  );

  const connectSources = ["'self'"];
  if (apiOrigin && !connectSources.includes(apiOrigin)) {
    connectSources.push(apiOrigin);
  }
  if (storageOrigin && !connectSources.includes(storageOrigin)) {
    connectSources.push(storageOrigin);
  }

  const scriptSrc = options.nonce
    ? `script-src 'self' 'nonce-${options.nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`
    : `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""}`;

  return [
    "default-src 'self'",
    scriptSrc,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",
    "font-src 'self' data:",
    `connect-src ${connectSources.join(" ")}`,
    "object-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}
