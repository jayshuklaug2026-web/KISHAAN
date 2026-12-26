"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import type { GeoDistrictItem, GeoStateItem } from "@/features/geo/types";
import { ApiProblemError, apiFetch, authSession } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { ALLOWED_LANGUAGE_OPTIONS, resolveMessages } from "@/lib/i18n";

interface UserMeResponse {
  user_id: string;
  phone_masked: string | null;
  email: string | null;
  is_phone_verified: boolean;
  is_active: boolean;
  roles: string[];
  full_name: string;
  preferred_language: string;
  state_code: string | null;
  district_code: string | null;
  pincode: string | null;
  avatar_asset_id: string | null;
  dpdp_consent_version: string | null;
}

const INDIA_PIN_REGEX = /^[1-9][0-9]{5}$/;

type OnboardingRoleCode = "farmer" | "landowner" | "business";

const SELF_SERVICE_ONBOARDING_ROLES: readonly {
  code: OnboardingRoleCode;
  label: string;
  description: string;
}[] = [
  {
    code: "farmer",
    label: "Farmer / Producer (किसान)",
    description:
      "Access farmland intelligence, Soil Health Card readiness, and agricultural lease workflows.",
  },
  {
    code: "landowner",
    label: "Landowner (Agricultural / Commercial)",
    description:
      "List and verify agricultural or commercial/industrial parcels for long-term leasing and utilization.",
  },
  {
    code: "business",
    label: "Business / Enterprise Buyer",
    description:
      "Source industrial plots, warehouses, cold storage, or contract-farming land across Pan-India.",
  },
];

function resolveInitialOnboardingRole(roles: string[]): OnboardingRoleCode {
  if (roles.includes("landowner")) return "landowner";
  if (roles.includes("business")) return "business";
  return "farmer";
}

export function ProfileWorkspace() {
  const auth = useAuth();
  const [checkedRestore, setCheckedRestore] = useState(false);
  const [states, setStates] = useState<GeoStateItem[]>([]);
  const [districts, setDistricts] = useState<GeoDistrictItem[]>([]);

  const [fullName, setFullName] = useState("");
  const [preferredLanguage, setPreferredLanguage] = useState("en");
  const [stateCode, setStateCode] = useState("");
  const [districtCode, setDistrictCode] = useState("");
  const [pincode, setPincode] = useState("");
  const [avatarAssetId, setAvatarAssetId] = useState("");
  const [profileRoles, setProfileRoles] = useState<string[]>([]);
  const [onboardingRole, setOnboardingRole] = useState<OnboardingRoleCode>("farmer");

  const [busy, setBusy] = useState(false);
  const [roleBusy, setRoleBusy] = useState(false);
  const [roleStatus, setRoleStatus] = useState<string | null>(null);
  const [roleError, setRoleError] = useState<string | null>(null);
  const [confirmWithdraw, setConfirmWithdraw] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      const restored = await auth.tryRestore({ protectedRoute: true });
      if (!active) return;
      setCheckedRestore(true);
      if (!restored) return;

      try {
        const [me, geoStates] = await Promise.all([
          apiFetch<UserMeResponse>("/api/v1/users/me"),
          apiFetch<{ items: GeoStateItem[] }>("/api/v1/geo/states", {
            credentials: "omit",
            skipAuth: true,
          }),
        ]);
        if (!active) return;
        setStates(geoStates.items);
        setFullName(me.full_name ?? "");
        setPreferredLanguage(me.preferred_language || "en");
        setStateCode(me.state_code ?? "");
        setDistrictCode(me.district_code ?? "");
        setPincode(me.pincode ?? "");
        setAvatarAssetId(me.avatar_asset_id ?? "");
        setProfileRoles(me.roles ?? []);
        setOnboardingRole(resolveInitialOnboardingRole(me.roles ?? []));

        if (me.state_code) {
          const dist = await apiFetch<{ items: GeoDistrictItem[] }>(
            `/api/v1/geo/states/${encodeURIComponent(me.state_code)}/districts`,
            { credentials: "omit", skipAuth: true },
          );
          if (active) setDistricts(dist.items);
        }
      } catch (err: unknown) {
        if (active) {
          setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to load profile.");
        }
      }
    }
    void load();
    return () => {
      active = false;
    };
    // Run initial profile hydration once
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleStateChange(nextState: string) {
    setStateCode(nextState);
    setDistrictCode("");
    setDistricts([]);
    if (!nextState) return;
    try {
      const dist = await apiFetch<{ items: GeoDistrictItem[] }>(
        `/api/v1/geo/states/${encodeURIComponent(nextState)}/districts`,
        { credentials: "omit", skipAuth: true },
      );
      setDistricts(dist.items);
    } catch {
      // Surface cleanly if save fails
    }
  }

  async function handleSaveProfile(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);

    if (pincode.trim() && !INDIA_PIN_REGEX.test(pincode.trim())) {
      setError("Pincode must be a valid 6-digit Indian postal code.");
      return;
    }

    setBusy(true);
    try {
      const payload: Record<string, string | null> = {
        preferred_language: preferredLanguage,
      };
      if (fullName.trim()) payload.full_name = fullName.trim();
      if (stateCode) payload.state_code = stateCode;
      if (districtCode) payload.district_code = districtCode;
      if (pincode.trim()) payload.pincode = pincode.trim();
      payload.avatar_asset_id = avatarAssetId.trim() ? avatarAssetId.trim() : null;

      await apiFetch<UserMeResponse>("/api/v1/users/me", {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      setStatus("Profile and regional preferences updated cleanly.");
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to update profile.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveOnboardingRole(event: React.FormEvent) {
    event.preventDefault();
    setRoleError(null);
    setRoleStatus(null);
    setRoleBusy(true);
    try {
      const updated = await apiFetch<UserMeResponse>("/api/v1/users/me/onboarding-role", {
        method: "PATCH",
        body: JSON.stringify({ role_code: onboardingRole }),
      });
      setProfileRoles(updated.roles);
      setOnboardingRole(resolveInitialOnboardingRole(updated.roles));
      await auth.refreshSession();
      setRoleStatus(
        `Marketplace role updated cleanly. Active server roles: ${updated.roles.join(", ")}.`,
      );
    } catch (err: unknown) {
      setRoleError(
        err instanceof ApiProblemError ? err.problem.detail : "Failed to update onboarding role.",
      );
    } finally {
      setRoleBusy(false);
    }
  }

  async function handleWithdrawConsent() {
    setError(null);
    setStatus(null);
    setBusy(true);
    try {
      await apiFetch<unknown>("/api/v1/users/me/withdraw-consent", {
        method: "POST",
      });
      authSession.clearSession("LOGOUT");
      setStatus("DPDP consent withdrawn and personal data erasure initiated.");
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Consent withdrawal failed.",
      );
    } finally {
      setBusy(false);
      setConfirmWithdraw(false);
    }
  }

  if (!checkedRestore || auth.restoring) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Loading profile...
      </div>
    );
  }

  if (!auth.authenticated) {
    return (
      <div className="rounded-xl border border-amber-200 bg-white p-6">
        <h2 className="text-lg font-bold text-slate-900">Authentication Required</h2>
        <p className="mt-2 text-sm text-slate-600">Sign in to manage your Pan-India profile.</p>
        <Link
          href="/auth?returnTo=/dashboard/profile"
          className="mt-4 inline-block rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white"
        >
          Sign In
        </Link>
      </div>
    );
  }

  const localePreview = resolveMessages(preferredLanguage);

  return (
    <div className="space-y-6">
      <div aria-live="polite">
        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          >
            {error}
          </div>
        )}
        {status && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
            {status}
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => void handleSaveProfile(e)}
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6"
      >
        <h2 className="text-lg font-semibold text-slate-900">
          Identity &amp; Pan-India Location
        </h2>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="prof-full-name" className="block text-xs font-medium text-slate-700">
              Full Name
            </label>
            <input
              id="prof-full-name"
              type="text"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label htmlFor="prof-lang" className="block text-xs font-medium text-slate-700">
              Preferred Language (23 Scheduled Codes)
            </label>
            <select
              id="prof-lang"
              value={preferredLanguage}
              onChange={(e) => setPreferredLanguage(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              {ALLOWED_LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.label}
                </option>
              ))}
            </select>
            {localePreview.isFallbackCatalog && (
              <p className="mt-1 text-xs text-slate-500">
                UI labels currently fall back to English while maintaining saved preference code{" "}
                <code>{preferredLanguage}</code>.
              </p>
            )}
          </div>

          <div>
            <label htmlFor="prof-state" className="block text-xs font-medium text-slate-700">
              State / Union Territory ({states.length})
            </label>
            <select
              id="prof-state"
              value={stateCode}
              onChange={(e) => void handleStateChange(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">Select State / UT</option>
              {states.map((s) => (
                <option key={s.state_code} value={s.state_code}>
                  {s.name_en} ({s.state_code})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="prof-district" className="block text-xs font-medium text-slate-700">
              District
            </label>
            <select
              id="prof-district"
              value={districtCode}
              disabled={!stateCode}
              onChange={(e) => setDistrictCode(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-50"
            >
              <option value="">Select District</option>
              {districts.map((d) => (
                <option key={d.district_code} value={d.district_code}>
                  {d.name_en}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="prof-pincode" className="block text-xs font-medium text-slate-700">
              PIN Code (6 Digits)
            </label>
            <input
              id="prof-pincode"
              type="text"
              maxLength={6}
              value={pincode}
              onChange={(e) => setPincode(e.target.value)}
              placeholder="412201"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>

          <div>
            <label htmlFor="prof-avatar-id" className="block text-xs font-medium text-slate-700">
              Avatar Asset UUID (leave empty to clear)
            </label>
            <div className="mt-1 flex gap-2">
              <input
                id="prof-avatar-id"
                type="text"
                value={avatarAssetId}
                onChange={(e) => setAvatarAssetId(e.target.value)}
                placeholder="Verified private storage asset UUID"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
              {avatarAssetId && (
                <button
                  type="button"
                  onClick={() => setAvatarAssetId("")}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700"
                >
                  Clear
                </button>
              )}
            </div>
          </div>
        </div>

        <button
          type="submit"
          disabled={busy}
          className="rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
        >
          {busy ? "Saving..." : "Save Profile"}
        </button>
      </form>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-lg font-semibold text-slate-900">
          Marketplace Onboarding Role
        </h2>
        <p className="mt-1 text-xs text-slate-600">
          Choose your primary marketplace role so KISHAAN tailors your workflows. Privileged
          verification or administrator roles are assigned exclusively through audited governance.
        </p>
        <p className="mt-2 text-xs text-slate-700">
          Current server roles:{" "}
          <span className="font-semibold text-kishaan-green">
            {profileRoles.join(", ") || auth.roles.join(", ") || "farmer"}
          </span>
        </p>
        <div aria-live="polite" className="mt-3 space-y-2">
          {roleError && (
            <div
              role="alert"
              className="rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-800"
            >
              {roleError}
            </div>
          )}
          {roleStatus && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900">
              {roleStatus}
            </div>
          )}
        </div>
        <form onSubmit={(e) => void handleSaveOnboardingRole(e)} className="mt-4 space-y-3">
          <div>
            <label htmlFor="prof-onboarding-role" className="block text-xs font-medium text-slate-700">
              Select Marketplace Role
            </label>
            <select
              id="prof-onboarding-role"
              value={onboardingRole}
              onChange={(e) => setOnboardingRole(e.target.value as OnboardingRoleCode)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm sm:max-w-md"
            >
              {SELF_SERVICE_ONBOARDING_ROLES.map((item) => (
                <option key={item.code} value={item.code}>
                  {item.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-xs text-slate-500">
              {SELF_SERVICE_ONBOARDING_ROLES.find((r) => r.code === onboardingRole)?.description}
            </p>
          </div>
          <button
            type="submit"
            disabled={roleBusy}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            {roleBusy ? "Updating role..." : "Save Onboarding Role"}
          </button>
        </form>
      </section>

      <section className="rounded-2xl border border-red-200 bg-white p-6">
        <h2 className="text-base font-semibold text-red-900">
          DPDP Act Consent Withdrawal &amp; Account Erasure
        </h2>
        <p className="mt-1 text-xs text-slate-600">
          Revokes all refresh tokens, anonymizes personal profile identifiers, and ends all
          active sessions immediately.
        </p>
        {!confirmWithdraw ? (
          <button
            type="button"
            onClick={() => setConfirmWithdraw(true)}
            className="mt-4 rounded-lg border border-red-300 px-4 py-2 text-sm font-semibold text-red-700 hover:bg-red-50"
          >
            Withdraw DPDP Consent...
          </button>
        ) : (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleWithdrawConsent()}
              className="rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
            >
              Confirm Permanent Withdrawal
            </button>
            <button
              type="button"
              onClick={() => setConfirmWithdraw(false)}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700"
            >
              Cancel
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
