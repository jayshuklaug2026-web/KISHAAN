"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { useOptionalAuth } from "@/lib/auth-context";
import { getMessages } from "@/lib/i18n";

export function Navbar() {
  const m = getMessages("en");
  const auth = useOptionalAuth();
  const pathname = usePathname();
  const [signingOut, setSigningOut] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  async function handleSignOut() {
    if (!auth) return;
    setSigningOut(true);
    try {
      await auth.logout();
    } catch {
      // AuthProvider clears local session even if server logout errors
    } finally {
      setSigningOut(false);
      setMenuOpen(false);
    }
  }

  const navItems: ReadonlyArray<{ href: string; label: string; hoverClass: string }> = [
    { href: "/agri", label: m.nav.agri, hoverClass: "hover:text-kishaan-green" },
    { href: "/commercial", label: m.nav.commercial, hoverClass: "hover:text-kishaan-industrial" },
    { href: "/how-it-works", label: m.nav.howItWorks, hoverClass: "hover:text-slate-900" },
    { href: "/about", label: m.nav.about, hoverClass: "hover:text-slate-900" },
    { href: "/faq", label: m.nav.faq, hoverClass: "hover:text-slate-900" },
    { href: "/contact", label: m.nav.contact, hoverClass: "hover:text-slate-900" },
    { href: "/dashboard", label: m.nav.dashboard, hoverClass: "hover:text-slate-900" },
    { href: "/admin", label: m.nav.admin, hoverClass: "hover:text-slate-900" },
  ];

  return (
    <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto max-w-7xl px-4 py-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Link
            href="/"
            onClick={() => setMenuOpen(false)}
            className="flex items-center gap-3 rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
          >
            <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-kishaan-green text-sm font-bold text-white">
              K
            </span>
            <div>
              <p className="text-lg font-bold tracking-tight text-slate-900">
                {m.brand}
              </p>
              <p className="text-xs font-medium text-kishaan-green">{m.tagline}</p>
            </div>
          </Link>

          <button
            type="button"
            aria-expanded={menuOpen}
            aria-controls="primary-nav-links"
            aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
            onClick={() => setMenuOpen((prev) => !prev)}
            className="inline-flex items-center justify-center rounded-md border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 lg:hidden"
          >
            {menuOpen ? "Close Menu" : "Menu"}
          </button>

          <nav
            id="primary-nav-links"
            aria-label="Primary navigation"
            className={`${
              menuOpen ? "flex" : "hidden"
            } w-full flex-col gap-3 border-t border-slate-200 pt-3 text-sm font-medium text-slate-700 lg:flex lg:w-auto lg:flex-row lg:flex-wrap lg:items-center lg:gap-4 lg:border-t-0 lg:pt-0`}
          >
            {navItems.map((item) => {
              const active = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  onClick={() => setMenuOpen(false)}
                  className={`rounded px-1 py-0.5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green ${item.hoverClass} ${
                    active ? "font-semibold text-slate-900 underline decoration-2 underline-offset-4" : ""
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
            {auth?.authenticated ? (
              <button
                type="button"
                disabled={signingOut}
                onClick={() => void handleSignOut()}
                className="self-start rounded-md border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:opacity-50 lg:self-auto"
              >
                {signingOut ? "Signing out..." : "Sign Out"}
              </button>
            ) : (
              <div className="flex flex-wrap items-center gap-2 self-start lg:self-auto">
                <Link
                  href="/auth"
                  onClick={() => setMenuOpen(false)}
                  className="rounded-md bg-kishaan-green px-3 py-1.5 text-xs font-semibold text-white hover:opacity-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
                >
                  Sign In
                </Link>
                <Link
                  href="/register"
                  onClick={() => setMenuOpen(false)}
                  className="rounded-md border border-kishaan-green px-3 py-1.5 text-xs font-semibold text-kishaan-green hover:bg-emerald-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kishaan-green"
                >
                  Register
                </Link>
              </div>
            )}
          </nav>
        </div>
      </div>
    </header>
  );
}
