import { AuthPortal } from "@/features/auth/AuthPortal";
import { sanitizeReturnTo } from "@/features/auth/redirect";

export default async function AuthPage({
  searchParams,
}: {
  searchParams: Promise<{ returnTo?: string; mode?: string }>;
}) {
  const resolved = await searchParams;
  const safeReturnTo = sanitizeReturnTo(resolved.returnTo);
  const initialMode =
    resolved.mode === "register"
      ? "register"
      : resolved.mode === "password"
        ? "password"
        : "otp";
  return <AuthPortal initialReturnTo={safeReturnTo} initialMode={initialMode} />;
}
