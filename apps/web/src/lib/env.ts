export const env = {
  // Defaults to empty string so browser requests target the same-origin BFF (/api/v1/*).
  apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "",
  appName: process.env.NEXT_PUBLIC_APP_NAME ?? "KISHAAN",
  tagline: process.env.NEXT_PUBLIC_APP_TAGLINE ?? "Green India, Clean India.",
} as const;
