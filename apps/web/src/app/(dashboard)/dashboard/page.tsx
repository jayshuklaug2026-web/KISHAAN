import { DashboardOverview } from "@/features/dashboard/DashboardOverview";

export default function DashboardPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-10 sm:px-6 lg:px-8">
      <div>
        <span className="inline-block rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700">
          /dashboard — Shared Workspace
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Participant Workspace
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Manage your verified Pan-India profile, private document vault, and account
          security settings.
        </p>
      </div>
      <DashboardOverview />
    </div>
  );
}
