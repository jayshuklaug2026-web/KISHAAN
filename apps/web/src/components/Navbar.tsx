import Link from "next/link";

import { getMessages } from "@/lib/i18n";

export function Navbar() {
  const m = getMessages("en");

  return (
    <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex max-w-7xl items-center justify-between px-4 py-4 sm:px-6 lg:px-8">
        <Link href="/" className="flex items-center gap-3">
          <span className="inline-flex h-9 w-9 items-center justify-center rounded-lg bg-kishaan-green text-sm font-bold text-white">
            K
          </span>
          <div>
            <p className="text-lg font-bold tracking-tight text-slate-900">
              {m.brand}
            </p>
            <p className="text-xs font-medium text-kishaan-green">{m.tagline}</p>
          </div>
        </Link>

        <nav
          aria-label="Primary navigation"
          className="flex flex-wrap items-center gap-5 text-sm font-medium text-slate-700"
        >
          <Link href="/agri" className="hover:text-kishaan-green">
            {m.nav.agri}
          </Link>
          <Link href="/commercial" className="hover:text-kishaan-industrial">
            {m.nav.commercial}
          </Link>
          <Link href="/dashboard" className="hover:text-slate-900">
            {m.nav.dashboard}
          </Link>
          <Link href="/admin" className="hover:text-slate-900">
            {m.nav.admin}
          </Link>
        </nav>
      </div>
    </header>
  );
}
