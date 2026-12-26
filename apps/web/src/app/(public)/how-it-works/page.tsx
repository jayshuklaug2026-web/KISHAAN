import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "How KISHAAN Works — Land Leasing & Verification Flow",
  description:
    "Step-by-step overview of KISHAAN landowner, farmer, commercial business, and verification workflows along with current feature availability.",
};

export default function HowItWorksPage() {
  return (
    <div className="mx-auto max-w-7xl space-y-10 px-4 py-12 sm:px-6 lg:px-8">
      <header className="rounded-3xl border border-slate-200 bg-white p-8 sm:p-10">
        <p className="text-xs font-semibold uppercase tracking-widest text-kishaan-green">
          Platform Walkthrough
        </p>
        <h1 className="mt-2 text-3xl font-extrabold tracking-tight text-slate-900 sm:text-4xl">
          How KISHAAN Connects Land, Farmers, and Businesses
        </h1>
        <p className="mt-3 max-w-3xl text-base leading-7 text-slate-600">
          KISHAAN separates agricultural cultivation leasing from commercial/industrial property
          leasing and separates live foundation tools from upcoming marketplace modules.
        </p>
      </header>

      <section aria-labelledby="agri-flow-heading" className="space-y-4">
        <h2 id="agri-flow-heading" className="text-xl font-bold text-slate-900">
          1. Agricultural Land-Leasing Model (Farmers &amp; Landowners)
        </h2>
        <ol className="grid gap-4 md:grid-cols-4">
          <li className="rounded-xl border border-slate-200 bg-white p-5">
            <p className="text-xs font-bold uppercase tracking-wider text-kishaan-green">Step 1</p>
            <h3 className="mt-1 text-sm font-bold text-slate-900">Register &amp; Select Role</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Sign in via password or OTP (once live SMS delivery is enabled) and select Farmer,
              Landowner, or Business onboarding inside your private workspace.
            </p>
          </li>
          <li className="rounded-xl border border-slate-200 bg-white p-5">
            <p className="text-xs font-bold uppercase tracking-wider text-kishaan-green">Step 2</p>
            <h3 className="mt-1 text-sm font-bold text-slate-900">Verify Land Units &amp; Geo</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Check State/UT districts and convert area accurately between Hectares, Acres, and
              region-scoped local units (such as state-specific Bigha) on the Agricultural workspace.
            </p>
          </li>
          <li className="rounded-xl border border-slate-200 bg-white p-5">
            <p className="text-xs font-bold uppercase tracking-wider text-kishaan-green">Step 3</p>
            <h3 className="mt-1 text-sm font-bold text-slate-900">Private Document Vault</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Landowners and applicants upload ownership or KYC files directly to quarantined
              private storage gated by fail-closed security scanning.
            </p>
          </li>
          <li className="rounded-xl border border-slate-200 bg-white p-5">
            <p className="text-xs font-bold uppercase tracking-wider text-kishaan-green">Step 4</p>
            <h3 className="mt-1 text-sm font-bold text-slate-900">Enquiry, Cultivation &amp; Rent</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              In upcoming marketplace releases, farmers discover verified land, agree on rent and
              duration subject to legal review, cultivate crops, sell produce, pay agreed rent, and
              keep remaining profits.
            </p>
          </li>
        </ol>
      </section>

      <section aria-labelledby="commercial-flow-heading" className="space-y-4">
        <h2 id="commercial-flow-heading" className="text-xl font-bold text-slate-900">
          2. Commercial &amp; Industrial Property Track
        </h2>
        <div className="rounded-2xl border border-blue-200 bg-white p-6">
          <p className="text-sm leading-6 text-slate-600">
            Businesses seeking warehouses, factories, distribution centers, cold-storage hubs, or
            dark-store locations operate in a dedicated commercial workspace with separate
            infrastructure filters (road width, power load, dock bays, zoning/CLU status) once the
            commercial listings milestone opens.
          </p>
          <div className="mt-4 flex flex-wrap gap-3">
            <Link
              href="/commercial"
              className="rounded-lg bg-kishaan-industrial px-4 py-2 text-xs font-semibold text-white hover:opacity-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-industrial"
            >
              Open Commercial Workspace
            </Link>
            <Link
              href="/agri"
              className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              Open Agricultural Explorer
            </Link>
          </div>
        </div>
      </section>

      <section aria-labelledby="status-transparency-heading" className="grid gap-6 md:grid-cols-2">
        <h2 id="status-transparency-heading" className="sr-only">
          Current Capabilities vs Upcoming Milestones
        </h2>
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-6">
          <h3 className="text-base font-bold text-slate-900">Available in Current Foundation</h3>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-xs leading-5 text-slate-700">
            <li>Secure account sign-in, session restoration, and multi-tab logout (<Link href="/auth" className="underline">Account Portal</Link>).</li>
            <li>Self-service onboarding role, profile management, and DPDP consent erasure (<Link href="/dashboard/profile" className="underline">Profile</Link>).</li>
            <li>Private quarantine KYC upload vault with scan-status lock (<Link href="/dashboard/documents" className="underline">Documents Vault</Link>).</li>
            <li>Pan-India State/UT selector and Decimal regional land-unit converter (<Link href="/agri" className="underline">Agricultural Workspace</Link>).</li>
          </ul>
        </div>

        <div className="rounded-2xl border border-amber-200 bg-amber-50/50 p-6">
          <h3 className="text-base font-bold text-slate-900">Scheduled &amp; Externally Gated Capabilities</h3>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-xs leading-5 text-slate-700">
            <li>Active Landowner &amp; Commercial listing CRUD, PostGIS property search, enquiries, and versioned lease agreements (scheduled marketplace milestones).</li>
            <li>Licensed government ICAR crop, Agmarknet mandi, IMD weather, and full village LGD feeds (pending formal data licensing).</li>
            <li>Live SMS OTP / notification dispatch (pending external DLT/KYC provider approval).</li>
            <li>Evidence-backed AI advisory models (currently strictly cold-start disabled with zero fabricated outputs).</li>
          </ul>
        </div>
      </section>
    </div>
  );
}
