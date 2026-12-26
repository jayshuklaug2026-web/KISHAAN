const EMAIL_IN_TEXT_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
const PHONE_IN_TEXT_RE = /(?:\+?91[\s-]?)?[6-9][0-9]{9}\b|\b[0-9]{12}\b/;

export function validateAdminReasonClient(reason: string): string | null {
  const trimmed = reason.trim();
  if (trimmed.length < 5) {
    return "Administrative reason must be at least 5 non-whitespace characters.";
  }
  if (EMAIL_IN_TEXT_RE.test(trimmed) || PHONE_IN_TEXT_RE.test(trimmed)) {
    return "Direct PII (email, phone, or 12-digit identifier) is prohibited in append-only audit reasons.";
  }
  return null;
}
