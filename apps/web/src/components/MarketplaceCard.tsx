import Link from "next/link";

interface MarketplaceCardProps {
  title: string;
  description: string;
  href: string;
  accent: "agri" | "commercial";
  highlights: string[];
}

export function MarketplaceCard({
  title,
  description,
  href,
  accent,
  highlights,
}: MarketplaceCardProps) {
  const badgeClasses =
    accent === "agri"
      ? "bg-emerald-50 text-kishaan-green border-emerald-200"
      : "bg-blue-50 text-kishaan-industrial border-blue-200";
  const buttonClasses =
    accent === "agri"
      ? "bg-kishaan-green hover:bg-kishaan-leaf"
      : "bg-kishaan-industrial hover:bg-blue-800";

  return (
    <section className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <div>
        <span
          className={`inline-block rounded-full border px-3 py-1 text-xs font-semibold ${badgeClasses}`}
        >
          {accent === "agri" ? "Agricultural Core" : "Commercial & Industrial Core"}
        </span>
        <h2 className="mt-4 text-xl font-bold text-slate-900">{title}</h2>
        <p className="mt-2 text-sm leading-6 text-slate-600">{description}</p>
        <ul className="mt-4 space-y-2 text-sm text-slate-700">
          {highlights.map((item) => (
            <li key={item} className="flex items-start gap-2">
              <span aria-hidden="true" className="mt-1 h-1.5 w-1.5 rounded-full bg-slate-400" />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-6">
        <Link
          href={href}
          className={`inline-flex items-center rounded-lg px-4 py-2.5 text-sm font-semibold text-white transition ${buttonClasses}`}
        >
          Explore Workspace
        </Link>
      </div>
    </section>
  );
}
