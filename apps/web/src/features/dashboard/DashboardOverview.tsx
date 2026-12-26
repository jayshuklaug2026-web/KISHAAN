"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { AgriListingsManager } from "@/features/dashboard/AgriListingsManager";
import { CommercialListingsManager } from "@/features/dashboard/CommercialListingsManager";
import { EnquiriesAndNotificationsPanel } from "@/features/dashboard/EnquiriesAndNotificationsPanel";
import { ApiProblemError, apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

export function DashboardOverview() {
  const auth = useAuth();
  const [checkedRestore, setCheckedRestore] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwStatus, setPwStatus] = useState<string | null>(null);
  const [pwError, setPwError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    auth.tryRestore({ protectedRoute: true }).finally(() => {
      if (active) setCheckedRestore(true);
    });
    return () => {
      active = false;
    };
    // Restore protected session once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleSetPassword(event: React.FormEvent) {
    event.preventDefault();
    setPwError(null);
    setPwStatus(null);
    if (newPassword.length < 12 || newPassword.length > 128) {
      setPwError("Password must be between 12 and 128 characters.");
      return;
    }
    setPwBusy(true);
    try {
      await apiFetch<undefined>("/api/v1/auth/password", {
        method: "POST",
        body: JSON.stringify({ new_password: newPassword }),
      });
      setNewPassword("");
      setPwStatus("Account password updated cleanly.");
    } catch (err: unknown) {
      setPwError(err instanceof ApiProblemError ? err.problem.detail : "Password update failed.");
    } finally {
      setPwBusy(false);
    }
  }

  if (!checkedRestore || auth.restoring) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Verifying authenticated session...
      </div>
    );
  }

  if (!auth.authenticated) {
    return (
      <div className="rounded-2xl border border-amber-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-bold text-slate-900">Authentication Required</h2>
        <p className="mt-2 text-sm text-slate-600">
          Please sign in with your verified Indian mobile OTP or password to access your
          profile and private document vault.
        </p>
        <Link
          href="/auth?returnTo=/dashboard"
          className="mt-4 inline-block rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white"
        >
          Go to Sign In
        </Link>
      </div>
    );
  }

  const isVerifierNonAdmin =
    auth.roles.includes("verifier") && !auth.roles.includes("admin");
  const canManageAgri = auth.roles.includes("landowner") || auth.roles.includes("admin");
  const canManageCommercial =
    auth.roles.includes("landowner") ||
    auth.roles.includes("business") ||
    auth.roles.includes("admin");
  const isAdmin = auth.roles.includes("admin");

  return (
    <div className="space-y-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-900">Active Workspace</h2>
            <p className="mt-1 text-sm text-slate-600">
              Roles:{" "}
              <span className="font-semibold text-kishaan-green">
                {auth.roles.join(", ") || "farmer"}
              </span>
            </p>
          </div>
          <button
            type="button"
            onClick={() => void auth.logout()}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Sign Out
          </button>
        </div>

        {isVerifierNonAdmin && (
          <div className="mt-4 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900">
            Verifier notice: Case verification assignment queues arrive in Milestone 004.
          </div>
        )}

        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Link
            href="/agri"
            className="rounded-xl border border-slate-200 p-4 hover:border-kishaan-green"
          >
            <h3 className="font-semibold text-slate-900">Agricultural Marketplace</h3>
            <p className="mt-1 text-xs text-slate-600">
              Search verified farmland listings, compare options, and send enquiries.
            </p>
          </Link>
          <Link
            href="/commercial"
            className="rounded-xl border border-slate-200 p-4 hover:border-kishaan-industrial"
          >
            <h3 className="font-semibold text-slate-900">Commercial &amp; Industrial</h3>
            <p className="mt-1 text-xs text-slate-600">
              Browse warehouses, dark stores, industrial plots, and logistics facilities.
            </p>
          </Link>
          <Link
            href="/dashboard/profile"
            className="rounded-xl border border-slate-200 p-4 hover:border-kishaan-green"
          >
            <h3 className="font-semibold text-slate-900">Profile &amp; DPDP Settings</h3>
            <p className="mt-1 text-xs text-slate-600">
              Pan-India 28+8 State/District jurisdiction, preferred language, avatar asset,
              and DPDP consent withdrawal.
            </p>
          </Link>
          <Link
            href="/dashboard/documents"
            className="rounded-xl border border-slate-200 p-4 hover:border-kishaan-green"
          >
            <h3 className="font-semibold text-slate-900">Private Document Vault</h3>
            <p className="mt-1 text-xs text-slate-600">
              Direct Cloudflare R2 quarantine upload with SHA-256 verification and short-lived
              downloads.
            </p>
          </Link>
        </div>
        {isAdmin && (
          <div className="mt-4">
            <Link
              href="/admin"
              className="inline-block rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white"
            >
              Open Admin Governance &amp; Moderation Console
            </Link>
          </div>
        )}
      </div>

      {canManageAgri && <AgriListingsManager />}
      {canManageCommercial && <CommercialListingsManager />}
      <EnquiriesAndNotificationsPanel showReceivedEnquiries={canManageAgri || canManageCommercial} />

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h3 className="text-base font-semibold text-slate-900">
          Set or Rotate Account Password
        </h3>
        <p className="mt-1 text-xs text-slate-600">
          Requires 12–128 characters with upper/lower/numeric/symbol complexity enforced
          server-side.
        </p>
        <form onSubmit={(e) => void handleSetPassword(e)} className="mt-4 flex flex-wrap gap-3">
          <label htmlFor="dash-new-password" className="sr-only">
            New Password
          </label>
          <input
            id="dash-new-password"
            type="password"
            minLength={12}
            maxLength={128}
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="Minimum 12 characters"
            className="min-w-[260px] flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
          />
          <button
            type="submit"
            disabled={pwBusy}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            {pwBusy ? "Saving..." : "Update Password"}
          </button>
        </form>
        <div aria-live="polite" className="mt-3">
          {pwError && (
            <p role="alert" className="text-sm text-red-700">
              {pwError}
            </p>
          )}
          {pwStatus && <p className="text-sm text-emerald-700">{pwStatus}</p>}
        </div>
      </section>
    </div>
  );
}
