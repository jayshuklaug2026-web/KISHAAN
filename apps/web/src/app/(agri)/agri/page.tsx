import { AgriExplorer } from "@/features/agri/AgriExplorer";

export default function AgriculturalMarketplacePage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-10 sm:px-6 lg:px-8">
      <div>
        <span className="inline-block rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-kishaan-green">
          /agri — Agricultural Marketplace
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Agricultural Land Intelligence &amp; Leasing
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Pan-India 28+8 LGD jurisdiction cascade and exact regional land measurement
          converter. Farmland listing feeds arrive in Milestone 004.
        </p>
      </div>
      <AgriExplorer />
    </div>
  );
}
