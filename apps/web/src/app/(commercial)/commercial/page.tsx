import { CommercialExplorer } from "@/features/commercial/CommercialExplorer";

export default function CommercialMarketplacePage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-10 sm:px-6 lg:px-8">
      <div>
        <span className="inline-block rounded-full bg-blue-50 px-3 py-1 text-xs font-semibold text-kishaan-industrial">
          /commercial — Commercial &amp; Industrial Marketplace
        </span>
        <h1 className="mt-3 text-2xl font-bold text-slate-900">
          Commercial, Warehouse &amp; Industrial Land Utilisation
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Pan-India location selector and statutory/regional land area converter (`sq_ft`,
          `sq_yd`, `acre`, `hectare`, and regional revenue units).
        </p>
      </div>
      <CommercialExplorer />
    </div>
  );
}
