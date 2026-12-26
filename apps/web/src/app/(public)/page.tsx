import Link from "next/link";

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
        <div className="mt-6 flex flex-wrap gap-3">
          <Link
            href="/agri"
            className="rounded-lg bg-kishaan-green px-4 py-2.5 text-sm font-semibold text-white hover:opacity-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            Explore Agricultural Land
          </Link>
          <Link
            href="/how-it-works"
            className="rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            How It Works
          </Link>
          <Link
            href="/auth"
            className="rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            Sign In / Register
          </Link>
        </div>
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

      <section
        aria-labelledby="public-info-links-heading"
        className="mt-10 rounded-2xl border border-slate-200 bg-white p-6"
      >
        <h2 id="public-info-links-heading" className="text-base font-bold text-slate-900">
          Trust, Platform Overview &amp; Help
        </h2>
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Link
            href="/about"
            className="rounded-xl border border-slate-200 p-4 hover:border-emerald-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            <p className="text-sm font-semibold text-slate-900">About KISHAAN</p>
            <p className="mt-1 text-xs text-slate-600">
              Mission, separated verticals, and data honesty rules.
            </p>
          </Link>
          <Link
            href="/how-it-works"
            className="rounded-xl border border-slate-200 p-4 hover:border-emerald-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            <p className="text-sm font-semibold text-slate-900">How It Works</p>
            <p className="mt-1 text-xs text-slate-600">
              Step-by-step agricultural &amp; commercial workflows.
            </p>
          </Link>
          <Link
            href="/faq"
            className="rounded-xl border border-slate-200 p-4 hover:border-emerald-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            <p className="text-sm font-semibold text-slate-900">Frequently Asked Questions</p>
            <p className="mt-1 text-xs text-slate-600">
              Regional units, scan locks, and legal boundaries.
            </p>
          </Link>
          <Link
            href="/contact"
            className="rounded-xl border border-slate-200 p-4 hover:border-emerald-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            <p className="text-sm font-semibold text-slate-900">Contact &amp; Support</p>
            <p className="mt-1 text-xs text-slate-600">
              Account portals, vault help, and channel status.
            </p>
          </Link>
        </div>
      </section>
    </div>
  );
}
