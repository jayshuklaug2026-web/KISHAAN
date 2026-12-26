import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Contact & Support — KISHAAN",
  description:
    "Self-service help paths, account & privacy actions, and truthful availability status for KISHAAN support and communication channels.",
};

export default function ContactPage() {
  return (
    <div className="mx-auto max-w-6xl space-y-8 px-4 py-12 sm:px-6 lg:px-8">
      <header className="rounded-3xl border border-slate-200 bg-white p-8">
        <p className="text-xs font-semibold uppercase tracking-widest text-kishaan-green">
          Help &amp; Governance Directory
        </p>
        <h1 className="mt-2 text-3xl font-extrabold tracking-tight text-slate-900">
          Contact &amp; Support Pathways
        </h1>
        <p className="mt-3 max-w-3xl text-base leading-7 text-slate-600">
          Use the verified self-service portals below for account access, private KYC vault status,
          or DPDP privacy controls. Automated ticket submission is transparently staged for an
          upcoming backend support release.
        </p>
      </header>

      <div
        role="note"
        className="rounded-2xl border border-amber-200 bg-amber-50 p-5 text-sm leading-6 text-amber-950"
      >
        <p className="font-semibold">Honest Channel Availability Notice</p>
        <p className="mt-1 text-xs leading-5 text-amber-900">
          In-app support ticket submission and live SMS/email helpdesk dispatch are not yet active
          in this milestone. To avoid misleading users with non-functional submission forms or
          simulated confirmations, KISHAAN does not display an active message-submit form until
          backed by persisted ticketing APIs.
        </p>
      </div>

      <section aria-labelledby="support-routes-heading" className="grid gap-6 md:grid-cols-3">
        <h2 id="support-routes-heading" className="sr-only">
          Verified Self-Service Portals
        </h2>

        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6">
          <div>
            <h3 className="text-base font-bold text-slate-900">Account &amp; Role Access</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Sign in with your account credentials, review session restoration status, or update
              your Farmer, Landowner, or Business onboarding role.
            </p>
          </div>
          <div className="mt-5">
            <Link
              href="/auth"
              className="inline-block rounded-lg bg-kishaan-green px-4 py-2 text-xs font-semibold text-white hover:opacity-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
            >
              Open Sign-In Portal
            </Link>
          </div>
        </article>

        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6">
          <div>
            <h3 className="text-base font-bold text-slate-900">Document Vault Status</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Check asynchronous scan status, use manual Refresh Status on quarantined files, or
              retrieve authorized attachments once verified clean.
            </p>
          </div>
          <div className="mt-5">
            <Link
              href="/dashboard/documents"
              className="inline-block rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              Open Documents Vault
            </Link>
          </div>
        </article>

        <article className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6">
          <div>
            <h3 className="text-base font-bold text-slate-900">Profile &amp; DPDP Privacy Controls</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Update postal/jurisdiction preferences or execute self-service DPDP consent
              withdrawal directly inside your profile settings.
            </p>
          </div>
          <div className="mt-5">
            <Link
              href="/dashboard/profile"
              className="inline-block rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              Open Profile Settings
            </Link>
          </div>
        </article>
      </section>

      <section aria-labelledby="resources-heading" className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 id="resources-heading" className="text-base font-bold text-slate-900">
          Additional Platform References
        </h2>
        <div className="mt-4 flex flex-wrap gap-3 text-xs font-semibold">
          <Link
            href="/faq"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            Read FAQ
          </Link>
          <Link
            href="/how-it-works"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            How It Works
          </Link>
          <Link
            href="/agri"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            Agricultural Workspace
          </Link>
          <Link
            href="/commercial"
            className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            Commercial &amp; Industrial Workspace
          </Link>
        </div>
      </section>
    </div>
  );
}
