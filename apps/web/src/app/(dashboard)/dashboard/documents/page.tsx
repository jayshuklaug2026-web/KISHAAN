import { DocumentsVault } from "@/features/dashboard/DocumentsVault";

export default function DashboardDocumentsPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-10 sm:px-6 lg:px-8">
      <div>
        <span className="inline-block rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700">
          /dashboard/documents — Private Vault
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Private Document &amp; KYC Vault
        </h1>
      </div>
      <DocumentsVault />
    </div>
  );
}
