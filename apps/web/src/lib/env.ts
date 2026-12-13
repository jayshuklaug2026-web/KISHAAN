export const env = {
  apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000",
  appName: process.env.NEXT_PUBLIC_APP_NAME ?? "KISHAAN",
  tagline: process.env.NEXT_PUBLIC_APP_TAGLINE ?? "Green India, Clean India.",
} as const;
