import { headers } from "next/headers";
import type { ReactNode } from "react";

export const dynamic = "force-dynamic";

export default async function AuthGroupLayout({
  children,
}: {
  children: ReactNode;
}) {
  const headerList = await headers();
  // Reading x-nonce forces dynamic SSR so Next.js stamps matching nonces on hydration scripts.
  void headerList.get("x-nonce");
  return <>{children}</>;
}
