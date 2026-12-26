export function sanitizeReturnTo(raw?: string | null): string {
  if (!raw) {
    return "/dashboard";
  }
  const trimmed = raw.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.includes("\\") ||
    trimmed.includes("@") ||
    trimmed.includes(":")
  ) {
    return "/dashboard";
  }
  return trimmed;
}
