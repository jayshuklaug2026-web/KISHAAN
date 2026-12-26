import { headers } from "next/headers";
import type { ReactNode } from "react";

export const dynamic = "force-dynamic";

export default async function DashboardGroupLayout({
  children,
}: {
  children: ReactNode;
}) {
  const headerList = await headers();
  void headerList.get("x-nonce");
  return <>{children}</>;
}
