import Link from "next/link";

export function Footer() {
  return (
    <footer className="border-t border-slate-200 bg-slate-50">
      <div className="mx-auto max-w-7xl px-4 py-8 text-xs text-slate-600 sm:px-6 lg:px-8">
        <div className="grid gap-6 md:grid-cols-4">
          <div className="space-y-2 md:col-span-2">
            <p className="text-sm font-semibold text-slate-900">
              KISHAAN — Green India, Clean India.
            </p>
            <p className="max-w-md leading-5 text-slate-600">
              Dual-Marketplace Foundation (Agricultural &amp; Commercial/Industrial Land
              Intelligence). Built with separated vertical workflows, PostGIS geography,
              and fail-closed document security.
            </p>
          </div>

          <nav aria-label="Footer navigation" className="grid grid-cols-2 gap-6 md:col-span-2">
            <div>
              <p className="font-semibold text-slate-900">Platform</p>
              <ul className="mt-2 space-y-1.5">
                <li>
                  <Link
                    href="/agri"
                    className="rounded hover:text-kishaan-green focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
                  >
                    Agricultural Land
                  </Link>
                </li>
                <li>
                  <Link
                    href="/commercial"
                    className="rounded hover:text-kishaan-industrial focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-industrial"
                  >
                    Commercial &amp; Industrial
                  </Link>
                </li>
                <li>
                  <Link
                    href="/how-it-works"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    How It Works
                  </Link>
                </li>
                <li>
                  <Link
                    href="/about"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    About KISHAAN
                  </Link>
                </li>
              </ul>
            </div>

            <div>
              <p className="font-semibold text-slate-900">Help &amp; Workspace</p>
              <ul className="mt-2 space-y-1.5">
                <li>
                  <Link
                    href="/faq"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    FAQ
                  </Link>
                </li>
                <li>
                  <Link
                    href="/contact"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    Contact &amp; Support
                  </Link>
                </li>
                <li>
                  <Link
                    href="/auth"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    Sign In
                  </Link>
                </li>
                <li>
                  <Link
                    href="/dashboard"
                    className="rounded hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                  >
                    Dashboard
                  </Link>
                </li>
              </ul>
            </div>
          </nav>
        </div>

        <div className="mt-6 border-t border-slate-200 pt-4 text-[11px] text-slate-500">
          Mission: Desh ke agriculture ko boost dena. Live telemetry &amp; verification features
          follow staged engineering governance; legal agreements, SMS delivery, and external data
          feeds activate only upon formal review and licensing approval.
        </div>
      </div>
    </footer>
  );
}
