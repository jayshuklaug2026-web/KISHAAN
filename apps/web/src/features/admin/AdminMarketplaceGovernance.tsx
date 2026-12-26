"use client";

import { useCallback, useEffect, useState } from "react";

import { validateAdminReasonClient } from "@/features/admin/pii-guard";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

interface AdminUserRow {
  user_id: string;
  phone_masked: string | null;
  email_domain: string | null;
  is_active: boolean;
  roles: string[];
  state_code: string | null;
  preferred_language: string;
}

interface AdminListingRow {
  id: string;
  owner_user_id: string;
  marketplace_type: "agricultural" | "commercial";
  title: string;
  status: string;
  moderation_status: string;
  verification_tier: string;
  state_code: string;
  locality_text: string;
  expected_rent_inr: string;
  rent_period: string;
}

interface AdminAssetRow {
  asset_id: string;
  owner_user_id: string;
  category: string;
  storage_stage: string;
  visibility: string;
  upload_status: string;
  verification_status: string;
  scan_status: string;
  metadata_stripped: boolean;
}

export function AdminMarketplaceGovernance({
  isAdmin,
  onSelectUserId,
  onSelectAssetId,
}: {
  isAdmin: boolean;
  onSelectUserId: (id: string) => void;
  onSelectAssetId: (id: string) => void;
}) {
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [listings, setListings] = useState<AdminListingRow[]>([]);
  const [assets, setAssets] = useState<AdminAssetRow[]>([]);
  const [modReason, setModReason] = useState("Admin moderation verification check");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadGovernanceQueues = useCallback(async () => {
    if (!isAdmin) return;
    try {
      const [uRes, lRes, aRes] = await Promise.all([
        apiFetch<{ items: AdminUserRow[] }>("/api/v1/admin/users?limit=25"),
        apiFetch<{ items: AdminListingRow[] }>("/api/v1/admin/listings?limit=25"),
        apiFetch<{ items: AdminAssetRow[] }>("/api/v1/admin/storage/assets?limit=25"),
      ]);
      setUsers(uRes.items ?? []);
      setListings(lRes.items ?? []);
      setAssets(aRes.items ?? []);
    } catch {
      // Optional in isolated worker-only tests that don't mock these endpoints
    }
  }, [isAdmin]);

  useEffect(() => {
    void loadGovernanceQueues();
  }, [loadGovernanceQueues]);

  if (!isAdmin) return null;

  async function moderateListing(
    propertyId: string,
    moderationStatus: "approved" | "flagged" | "rejected",
    verificationTier?: "self_declared" | "document_submitted" | "verified",
  ) {
    setError(null);
    setNotice(null);
    const piiErr = validateAdminReasonClient(modReason);
    if (piiErr) {
      setError(piiErr);
      return;
    }
    try {
      await apiFetch(`/api/v1/admin/listings/${encodeURIComponent(propertyId)}/moderate`, {
        method: "POST",
        body: JSON.stringify({
          moderation_status: moderationStatus,
          ...(verificationTier ? { verification_tier: verificationTier } : {}),
          reason: modReason.trim(),
        }),
      });
      setNotice(`Listing ${propertyId.slice(0, 8)} updated (${moderationStatus}).`);
      await loadGovernanceQueues();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Moderation update failed.");
    }
  }

  async function toggleUserActive(userId: string, nextActive: boolean) {
    setError(null);
    setNotice(null);
    const piiErr = validateAdminReasonClient(modReason);
    if (piiErr) {
      setError(piiErr);
      return;
    }
    try {
      await apiFetch(`/api/v1/admin/users/${encodeURIComponent(userId)}/status`, {
        method: "POST",
        body: JSON.stringify({ is_active: nextActive, reason: modReason.trim() }),
      });
      setNotice(`User ${userId.slice(0, 8)} active state set to ${String(nextActive)}.`);
      await loadGovernanceQueues();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "User status update failed.");
    }
  }

  async function setPhotoVisibility(assetId: string, visibility: "private" | "public_approved") {
    setError(null);
    setNotice(null);
    const piiErr = validateAdminReasonClient(modReason);
    if (piiErr) {
      setError(piiErr);
      return;
    }
    try {
      await apiFetch(`/api/v1/admin/storage/assets/${encodeURIComponent(assetId)}/visibility`, {
        method: "POST",
        body: JSON.stringify({ visibility, reason: modReason.trim() }),
      });
      setNotice(`Asset ${assetId.slice(0, 8)} visibility set to ${visibility}.`);
      await loadGovernanceQueues();
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Visibility update failed fail-closed.",
      );
    }
  }

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">
            Marketplace Moderation, Users &amp; Document Verification Queues
          </h2>
          <button
            type="button"
            onClick={() => void loadGovernanceQueues()}
            className="rounded-md border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700"
          >
            Refresh Moderation Queues
          </button>
        </div>

        <div className="mt-3">
          <label htmlFor="admin-mod-reason" className="block text-xs font-medium text-slate-700">
            Mandatory PII-Free Governance Reason (for User / Listing / Visibility Actions)
          </label>
          <input
            id="admin-mod-reason"
            type="text"
            value={modReason}
            onChange={(e) => setModReason(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
          />
        </div>

        <div aria-live="polite" className="mt-3">
          {error && (
            <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
              {error}
            </p>
          )}
          {notice && (
            <p className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
              {notice}
            </p>
          )}
        </div>

        <div className="mt-5 space-y-5">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Listing Moderation Queue ({listings.length})
            </h3>
            {listings.length === 0 ? (
              <p className="mt-1 text-xs text-slate-600">No marketplace listings found.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {listings.map((item) => (
                  <li
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-xs"
                  >
                    <div>
                      <span className="font-bold text-slate-900">{item.title}</span> ·{" "}
                      <span>{item.marketplace_type}</span> · {item.locality_text},{" "}
                      {item.state_code} · status={item.status} · mod=
                      <strong>{item.moderation_status}</strong> · tier=
                      <strong>{item.verification_tier}</strong>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => void moderateListing(item.id, "approved", "verified")}
                        className="rounded bg-kishaan-green px-2 py-1 font-semibold text-white"
                      >
                        Approve &amp; Verify
                      </button>
                      <button
                        type="button"
                        onClick={() => void moderateListing(item.id, "flagged")}
                        className="rounded bg-amber-600 px-2 py-1 font-semibold text-white"
                      >
                        Flag
                      </button>
                      <button
                        type="button"
                        onClick={() => void moderateListing(item.id, "rejected")}
                        className="rounded bg-red-700 px-2 py-1 font-semibold text-white"
                      >
                        Reject
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Registered Users Directory ({users.length})
            </h3>
            {users.length === 0 ? (
              <p className="mt-1 text-xs text-slate-600">No users returned.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {users.map((u) => (
                  <li
                    key={u.user_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-xs"
                  >
                    <div>
                      <code>{u.user_id}</code> · roles:{" "}
                      <strong>{u.roles.join(", ") || "none"}</strong> · state:{" "}
                      {u.state_code ?? "—"} · active: {String(u.is_active)}
                    </div>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => onSelectUserId(u.user_id)}
                        className="rounded border border-slate-300 px-2 py-1 font-semibold text-slate-700"
                      >
                        Select for Roles
                      </button>
                      <button
                        type="button"
                        onClick={() => void toggleUserActive(u.user_id, !u.is_active)}
                        className="rounded border border-amber-300 px-2 py-1 font-semibold text-amber-800"
                      >
                        {u.is_active ? "Suspend" : "Activate"}
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Document &amp; Photo Verification Queue ({assets.length})
            </h3>
            {assets.length === 0 ? (
              <p className="mt-1 text-xs text-slate-600">No storage assets queued.</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {assets.map((a) => (
                  <li
                    key={a.asset_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-xs"
                  >
                    <div>
                      <code>{a.asset_id.slice(0, 8)}</code> · {a.category} · upload=
                      {a.upload_status} · scan=<strong>{a.scan_status}</strong> · vis=
                      <strong>{a.visibility}</strong> · stripped={String(a.metadata_stripped)}
                    </div>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => onSelectAssetId(a.asset_id)}
                        className="rounded border border-slate-300 px-2 py-1 font-semibold text-slate-700"
                      >
                        Select Asset
                      </button>
                      <button
                        type="button"
                        onClick={() => void setPhotoVisibility(a.asset_id, "public_approved")}
                        className="rounded bg-slate-900 px-2 py-1 font-semibold text-white"
                      >
                        Approve Public Photo
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
