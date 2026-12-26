import { AdminConsole } from "@/features/admin/AdminConsole";

export default function AdminPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-10 sm:px-6 lg:px-8">
      <div>
        <span className="inline-block rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-kishaan-earth">
          /admin — Governance &amp; Verification Console
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Verification &amp; Moderation Workbench
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          UUID-addressed administrative role governance, immutable audit ledger inspection,
          and R2 storage compliance quarantine controls.
        </p>
      </div>
      <AdminConsole />
    </div>
  );
}
