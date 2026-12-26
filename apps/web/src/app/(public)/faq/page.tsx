import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "FAQ — KISHAAN Land Intelligence & Leasing Marketplace",
  description:
    "Frequently asked questions about KISHAAN agricultural and commercial leasing workflows, Indian regional land units, document scanning, privacy, and live availability.",
};

interface FaqItem {
  id: string;
  question: string;
  answer: string;
}

const FAQ_ITEMS: readonly FaqItem[] = [
  {
    id: "agri-vs-commercial",
    question: "How are agricultural leases separated from commercial and industrial leases?",
    answer:
      "KISHAAN keeps agricultural land leasing and commercial/industrial leasing in distinct data models and user journeys. Farmland tracks soil, water/irrigation, and seasonal suitability, while commercial warehouses, dark stores, and factories track power availability, road access, dock specifications, and CLU/zoning requirements.",
  },
  {
    id: "regional-land-units",
    question: "Why does KISHAAN require State or District scope for units like Bigha?",
    answer:
      "Traditional Indian land units such as Bigha, Biswa, Kattha, Kanal, and Guntha vary significantly across states and even districts. KISHAAN refuses to guess a single national Bigha factor and instead performs Decimal conversions strictly from verified state- or district-scoped definitions—showing unavailable whenever a regional scope is missing.",
  },
  {
    id: "pending-scan-status",
    question: "Why are uploaded KYC documents initially locked with a pending scan status?",
    answer:
      "Every document goes into private quarantine storage first. Downloads and profile avatar bindings remain fail-closed until signature verification, malware scanning, and EXIF/GPS metadata removal complete safely.",
  },
  {
    id: "unavailable-agri-feeds",
    question: "Why do mandi prices, weather, or AI models show unavailable states right now?",
    answer:
      "KISHAAN enforces a strict No-Fake-AI and No-Fake-Data rule. Agricultural reference feeds stay honestly unavailable until licensed ICAR, IMD, and Agmarknet datasets are ingested, and unregistered or untrained AI modules return model_not_trained rather than fabricated scores.",
  },
  {
    id: "legal-agreements",
    question: "Are digital rental summaries on KISHAAN legally binding lease agreements?",
    answer:
      "No platform summary replaces formal legal advice or statutory registration. Under Indian tenancy laws, lease templates, stamp duty, and registration requirements differ by state and must undergo qualified legal review before enabling binding execution workflows.",
  },
  {
    id: "dpdp-erasure",
    question: "How can I manage or withdraw my consent and personal data?",
    answer:
      "Authenticated users can manage regional preferences or initiate permanent DPDP consent withdrawal directly inside their Profile workspace, subject to any legal-hold or statutory retention requirements.",
  },
];

export default function FaqPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-8 px-4 py-12 sm:px-6 lg:px-8">
      <header className="rounded-3xl border border-slate-200 bg-white p-8">
        <p className="text-xs font-semibold uppercase tracking-widest text-kishaan-green">
          Knowledge Base
        </p>
        <h1 className="mt-2 text-3xl font-extrabold tracking-tight text-slate-900">
          Frequently Asked Questions
        </h1>
        <p className="mt-3 text-base leading-7 text-slate-600">
          Clear answers on KISHAAN domain rules, land measurements, document security, and current
          service availability.
        </p>
      </header>

      <section aria-labelledby="faq-list-heading" className="space-y-3">
        <h2 id="faq-list-heading" className="sr-only">
          Platform Questions and Answers
        </h2>
        {FAQ_ITEMS.map((item) => (
          <details
            key={item.id}
            className="group rounded-2xl border border-slate-200 bg-white p-5 open:border-emerald-300"
          >
            <summary className="cursor-pointer list-none text-base font-semibold text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green">
              <div className="flex items-center justify-between gap-4">
                <span>{item.question}</span>
                <span
                  aria-hidden="true"
                  className="shrink-0 text-xs font-bold text-kishaan-green group-open:hidden"
                >
                  +
                </span>
                <span
                  aria-hidden="true"
                  className="hidden shrink-0 text-xs font-bold text-kishaan-green group-open:inline"
                >
                  -
                </span>
              </div>
            </summary>
            <p className="mt-3 text-sm leading-6 text-slate-600">{item.answer}</p>
          </details>
        ))}
      </section>

      <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-slate-50 p-6">
        <p className="text-sm text-slate-700">
          Need help navigating your account, vault, or platform support channels?
        </p>
        <Link
          href="/contact"
          className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
        >
          Go to Contact &amp; Support
        </Link>
      </div>
    </div>
  );
}
