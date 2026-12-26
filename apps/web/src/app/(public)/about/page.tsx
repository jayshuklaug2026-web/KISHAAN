import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "About KISHAAN — Green India, Clean India.",
  description:
    "Mission, separated agricultural and commercial land-leasing verticals, Pan-India geography, and trust boundaries of the KISHAAN marketplace.",
};

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-7xl space-y-10 px-4 py-12 sm:px-6 lg:px-8">
      <section className="rounded-3xl border border-slate-200 bg-gradient-to-br from-emerald-50 via-white to-slate-50 p-8 sm:p-12">
        <p className="text-xs font-semibold uppercase tracking-widest text-kishaan-green">
          About KISHAAN · Mission: Desh ke agriculture ko boost dena
        </p>
        <h1 className="mt-3 max-w-3xl text-3xl font-extrabold tracking-tight text-slate-900 sm:text-4xl">
          Building a Trustworthy, Pan-India Land Intelligence &amp; Leasing Ecosystem
        </h1>
        <p className="mt-4 max-w-3xl text-base leading-7 text-slate-600">
          KISHAAN — <strong>Green India, Clean India.</strong> — exists to help landowners put
          unused agricultural land into productive cultivation while giving working farmers transparent
          access to land rentals, and simultaneously helping commercial enterprises discover dedicated
          warehousing, industrial, and logistics locations without conflating the two domains.
        </p>
        <div className="mt-6 flex flex-wrap gap-3">
          <Link
            href="/how-it-works"
            className="rounded-lg bg-kishaan-green px-4 py-2.5 text-sm font-semibold text-white hover:opacity-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            See How It Works
          </Link>
          <Link
            href="/auth"
            className="rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            Sign In or Onboard
          </Link>
        </div>
      </section>

      <section aria-labelledby="about-verticals-heading" className="grid gap-6 md:grid-cols-2">
        <h2 id="about-verticals-heading" className="sr-only">
          Separated Marketplace Verticals
        </h2>
        <article className="rounded-2xl border border-emerald-200 bg-white p-6">
          <span className="inline-block rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-kishaan-green">
            Agricultural Vertical
          </span>
          <h3 className="mt-3 text-xl font-bold text-slate-900">
            For Landowners &amp; Working Farmers
          </h3>
          <p className="mt-2 text-sm leading-6 text-slate-600">
            Unused farmland can be structured around clear rental terms, area and irrigation units,
            crop suitability data, and audited verification workflows—enabling farmers to cultivate
            crops, sell produce, pay agreed rent, and retain their earned farming profits subject to
            reviewable rental terms.
          </p>
        </article>

        <article className="rounded-2xl border border-blue-200 bg-white p-6">
          <span className="inline-block rounded-full bg-blue-50 px-3 py-1 text-xs font-semibold text-kishaan-industrial">
            Commercial &amp; Industrial Vertical
          </span>
          <h3 className="mt-3 text-xl font-bold text-slate-900">
            For Warehouses, Factories &amp; Logistics
          </h3>
          <p className="mt-2 text-sm leading-6 text-slate-600">
            Industrial plots, distribution hubs, factories, cold-chain sites, and dark-store
            properties follow separate technical schemas (road access, power kVA, floor load, dock
            counts, and zoning/CLU requirements) rather than agricultural soil rules.
          </p>
        </article>
      </section>

      <section aria-labelledby="about-principles-heading" className="space-y-4">
        <h2 id="about-principles-heading" className="text-xl font-bold text-slate-900">
          Engineering &amp; Trust Principles
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h3 className="text-sm font-bold text-slate-900">Pan-India 28 + 8 Geography</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Built on official Indian State/UT hierarchies (36 entities) and state- or
              district-scoped Decimal conversions (Bigha, Kanal, Guntha, Cent, Acre, Hectare) with
              zero universal guesswork.
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h3 className="text-sm font-bold text-slate-900">Fail-Closed Document Vault</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Uploaded ownership and KYC evidence lands in private quarantine and stays locked from
              downloads until verified signature checks, malware screening, and image EXIF stripping
              complete.
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h3 className="text-sm font-bold text-slate-900">No-Fake-AI &amp; No-Fake-Data</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Where regional agricultural feeds, ML models, or external licenses are still pending,
              KISHAAN exposes honest unavailable states rather than invented confidence scores or
              synthetic records.
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-5">
            <h3 className="text-sm font-bold text-slate-900">Legal &amp; DPDP Caution</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Platform workflows do not replace qualified Indian tenancy-law review. Users retain
              explicit DPDP consent withdrawal controls inside their private profile workspace.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}
