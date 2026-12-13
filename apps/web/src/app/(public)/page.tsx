import { MarketplaceCard } from "@/components/MarketplaceCard";
import { getMessages } from "@/lib/i18n";

export default function HomePage() {
  const m = getMessages("en");

  return (
    <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6 lg:px-8">
      <div className="rounded-3xl border border-slate-200 bg-gradient-to-br from-emerald-50 via-white to-blue-50 p-8 sm:p-12">
        <p className="text-xs font-semibold uppercase tracking-widest text-kishaan-green">
          {m.tagline}
        </p>
        <h1 className="mt-3 max-w-3xl text-3xl font-extrabold tracking-tight text-slate-900 sm:text-4xl">
          {m.subtitle}
        </h1>
        <p className="mt-4 max-w-2xl text-base leading-7 text-slate-600">
          KISHAAN connects farmers, agricultural landowners, businesses, and
          commercial property owners through PostGIS geospatial intelligence,
          multi-tier verification, state-aware land unit conversion, and
          evidence-first AI advisory.
        </p>
      </div>

      <div className="mt-10 grid gap-6 md:grid-cols-2">
        <MarketplaceCard
          title={m.marketplaces.agriTitle}
          description={m.marketplaces.agriDescription}
          href="/agri"
          accent="agri"
          highlights={[
            "Soil chemistry (pH, EC, NPK, OC) & Soil Health Card readiness",
            "Water & irrigation reliability profiles",
            "State & district parameterized Bigha/Guntha/Kanal/Cent/Acre conversions",
          ]}
        />
        <MarketplaceCard
          title={m.marketplaces.commercialTitle}
          description={m.marketplaces.commercialDescription}
          href="/commercial"
          accent="commercial"
          highlights={[
            "Industrial plots, warehouses, dark stores, factories & cold storage",
            "Zoning/CLU verification, dock doors, floor load & power kVA specs",
            "Highway/rail/mandi proximity via LocationSense GIS",
          ]}
        />
      </div>
    </div>
  );
}
