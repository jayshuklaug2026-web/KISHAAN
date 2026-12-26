import { AuthPortal } from "@/features/auth/AuthPortal";
import { sanitizeReturnTo } from "@/features/auth/redirect";

export default async function RegisterPage({
  searchParams,
}: {
  searchParams: Promise<{ returnTo?: string }>;
}) {
  const resolved = await searchParams;
  const safeReturnTo = sanitizeReturnTo(resolved.returnTo);
  return <AuthPortal initialReturnTo={safeReturnTo} initialMode="register" />;
}
