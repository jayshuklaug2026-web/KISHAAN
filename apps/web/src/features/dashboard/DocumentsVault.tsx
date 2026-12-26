"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  ApiProblemError,
  apiFetch,
  generateRequestId,
  r2DirectUpload,
} from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { authSession } from "@/lib/api-client";

interface StorageAsset {
  asset_id: string;
  category: string;
  original_filename: string;
  declared_content_type: string;
  detected_content_type?: string | null;
  upload_status: string;
  verification_status: string;
  scan_status: string;
  metadata_stripped?: boolean;
  legal_hold: boolean;
  declared_size_bytes: number;
}

const VALID_VERIFICATION_STATUSES = new Set(["signature_verified", "admin_verified"]);
const IMAGE_CATEGORIES = new Set(["farmer_profile_image", "crop_farm_photo"]);

function isImageAsset(asset: StorageAsset): boolean {
  const mime = (asset.detected_content_type ?? asset.declared_content_type).trim().toLowerCase();
  return mime.startsWith("image/") || IMAGE_CATEGORIES.has(asset.category);
}

function isAssetDownloadable(asset: StorageAsset): boolean {
  if (asset.upload_status !== "verified") return false;
  if (!VALID_VERIFICATION_STATUSES.has(asset.verification_status)) return false;
  if (asset.scan_status !== "clean") return false;
  if (isImageAsset(asset) && asset.metadata_stripped !== true) return false;
  return true;
}

interface ScanPresentation {
  badgeText: string;
  badgeClasses: string;
  detailText: string;
}

function getScanPresentation(asset: StorageAsset): ScanPresentation {
  const imageAsset = isImageAsset(asset);

  if (asset.verification_status === "quarantined" || asset.scan_status === "infected") {
    return {
      badgeText: "Quarantined (Threat Blocked)",
      badgeClasses: "border-red-200 bg-red-50 text-red-900",
      detailText:
        "This asset failed security screening or was quarantined by an administrator. Downloads remain permanently blocked.",
    };
  }

  if (asset.scan_status === "failed") {
    return {
      badgeText: "Scan Failed (Locked)",
      badgeClasses: "border-red-200 bg-red-50 text-red-900",
      detailText:
        "Security scanning could not complete safely. Downloads remain locked pending administrator review.",
    };
  }

  if (asset.scan_status === "pending" || asset.scan_status === "not_scanned") {
    return {
      badgeText: "Scan Pending (Locked)",
      badgeClasses: "border-amber-200 bg-amber-50 text-amber-900",
      detailText: imageAsset
        ? "Security scan and image metadata stripping are in progress. Use Refresh Status to check completion."
        : "Asynchronous malware scan is in progress. Use Refresh Status to check completion.",
    };
  }

  if (asset.scan_status === "clean") {
    if (imageAsset && asset.metadata_stripped !== true) {
      return {
        badgeText: "Sanitizing Image Metadata (Locked)",
        badgeClasses: "border-amber-200 bg-amber-50 text-amber-900",
        detailText:
          "Malware scan is clean, but EXIF/GPS metadata sanitization is still pending. Download stays locked until metadata stripping completes.",
      };
    }

    if (
      asset.upload_status === "verified" &&
      VALID_VERIFICATION_STATUSES.has(asset.verification_status)
    ) {
      return {
        badgeText: imageAsset ? "Clean & Metadata Stripped" : "Clean & Verified",
        badgeClasses: "border-emerald-200 bg-emerald-50 text-emerald-900",
        detailText: imageAsset
          ? "Security scan passed and image metadata stripping completed. Ready for authorized download."
          : "Security scan and signature verification passed. Ready for authorized download.",
      };
    }

    return {
      badgeText: "Verification Incomplete (Locked)",
      badgeClasses: "border-amber-200 bg-amber-50 text-amber-900",
      detailText:
        "Asset upload or signature verification is incomplete. Downloads remain locked until verified.",
    };
  }

  return {
    badgeText: "Unverified Status (Locked)",
    badgeClasses: "border-slate-300 bg-slate-100 text-slate-800",
    detailText:
      "Asset returned an unrecognized security state and remains locked fail-closed.",
  };
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatSafeVaultError(err: unknown, fallback: string): string {
  if (err instanceof ApiProblemError) {
    if (err.problem.status === 401) {
      return "Your session expired. Sign in again to view private vault assets.";
    }
    if (err.problem.status === 403) {
      return "Access denied for the requested storage operation.";
    }
    if (err.problem.status === 503) {
      return "Document storage telemetry is temporarily unavailable. Please try again shortly.";
    }
    return err.problem.detail;
  }
  return fallback;
}

interface InitiateUploadResponse {
  asset_id: string;
  upload_url: string;
  required_headers: Record<string, string>;
  expires_at: string;
}

const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
const ALLOWED_MIME_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
  "application/pdf",
]);

async function computeSha256Hex(file: File): Promise<string> {
  const buffer = await file.arrayBuffer();
  const digest = await globalThis.crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export function DocumentsVault() {
  const auth = useAuth();
  const [checkedRestore, setCheckedRestore] = useState(false);
  const [assets, setAssets] = useState<StorageAsset[]>([]);
  const [category, setCategory] = useState("land_ownership_document");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [initialSettledKey, setInitialSettledKey] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const assetsAbortRef = useRef<AbortController | null>(null);
  const assetsSeqRef = useRef(0);
  const refreshingRef = useRef(false);
  const loadedContextKeyRef = useRef<string | null>(null);
  const currentContextKey = auth.authenticated
    ? `${auth.generation}:${auth.userId ?? ""}`
    : null;
  const prevContextKeyRef = useRef<string | null>(currentContextKey);
  const latestAuthRef = useRef({
    authenticated: auth.authenticated,
    userId: auth.userId,
    generation: auth.generation,
  });
  latestAuthRef.current = {
    authenticated: auth.authenticated,
    userId: auth.userId,
    generation: auth.generation,
  };

  const clearVaultSessionState = useCallback(() => {
    assetsAbortRef.current?.abort();
    assetsAbortRef.current = null;
    assetsSeqRef.current += 1;
    refreshingRef.current = false;
    loadedContextKeyRef.current = null;
    setAssets([]);
    setSelectedFile(null);
    setBusy(false);
    setRefreshing(false);
    setInitialSettledKey(null);
    setStatus(null);
    setError(null);
  }, []);

  const isValidVaultContext = useCallback(
    (reqSeq: number, capturedGeneration: number, capturedUserId: string | null): boolean => {
      if (assetsSeqRef.current !== reqSeq) {
        return false;
      }
      const live = latestAuthRef.current;
      if (
        !live.authenticated ||
        live.generation !== capturedGeneration ||
        live.userId !== capturedUserId
      ) {
        return false;
      }
      const snap = authSession.getSessionSnapshot();
      return (
        snap.authenticated &&
        snap.generation === capturedGeneration &&
        snap.userId === capturedUserId
      );
    },
    [],
  );

  const refreshAssets = useCallback(
    async (options?: { announceSuccess?: boolean; throwOnError?: boolean }): Promise<boolean> => {
      const snap = authSession.getSessionSnapshot();
      const live = latestAuthRef.current;
      if (!live.authenticated || !snap.authenticated) {
        clearVaultSessionState();
        return false;
      }

      assetsAbortRef.current?.abort();
      const controller = new AbortController();
      assetsAbortRef.current = controller;
      const reqSeq = ++assetsSeqRef.current;
      const capturedGeneration = snap.generation;
      const capturedUserId = snap.userId;

      refreshingRef.current = true;
      setRefreshing(true);
      try {
        const res = await apiFetch<{ items: StorageAsset[] }>("/api/v1/storage/assets", {
          signal: controller.signal,
        });
        if (!isValidVaultContext(reqSeq, capturedGeneration, capturedUserId)) {
          return false;
        }
        setAssets(Array.isArray(res.items) ? res.items : []);
        if (options?.announceSuccess) {
          setError(null);
          setStatus("Asset statuses refreshed cleanly.");
        }
        return true;
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          !isValidVaultContext(reqSeq, capturedGeneration, capturedUserId)
        ) {
          return false;
        }
        if (options?.throwOnError) {
          throw err;
        }
        setError(formatSafeVaultError(err, "Failed to load assets."));
        return false;
      } finally {
        if (
          assetsSeqRef.current === reqSeq &&
          authSession.getSessionSnapshot().generation === capturedGeneration
        ) {
          refreshingRef.current = false;
          setRefreshing(false);
          if (authSession.getSessionSnapshot().authenticated && latestAuthRef.current.authenticated) {
            setInitialSettledKey(`${capturedGeneration}:${capturedUserId ?? ""}`);
          }
        }
      }
    },
    [clearVaultSessionState, isValidVaultContext],
  );

  useEffect(() => {
    let active = true;
    auth.tryRestore({ protectedRoute: true }).finally(() => {
      if (active) setCheckedRestore(true);
    });
    return () => {
      active = false;
      assetsAbortRef.current?.abort();
      assetsAbortRef.current = null;
      assetsSeqRef.current += 1;
    };
    // Initial protected session restoration on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const prevKey = prevContextKeyRef.current;
    if ((prevKey !== null && prevKey !== currentContextKey) || currentContextKey === null) {
      clearVaultSessionState();
    }
    prevContextKeyRef.current = currentContextKey;
  }, [currentContextKey, clearVaultSessionState]);

  useEffect(() => {
    if (!checkedRestore || !auth.authenticated || currentContextKey === null) {
      loadedContextKeyRef.current = null;
      return;
    }
    const snap = authSession.getSessionSnapshot();
    if (
      !snap.authenticated ||
      snap.generation !== auth.generation ||
      snap.userId !== auth.userId
    ) {
      return;
    }
    if (loadedContextKeyRef.current === currentContextKey) {
      return;
    }
    loadedContextKeyRef.current = currentContextKey;
    void refreshAssets();
  }, [
    checkedRestore,
    auth.authenticated,
    auth.generation,
    auth.userId,
    currentContextKey,
    refreshAssets,
  ]);

  async function handleManualRefresh() {
    if (busy || refreshingRef.current) {
      return;
    }
    setError(null);
    await refreshAssets({ announceSuccess: true });
  }

  async function handleUpload(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);

    if (!selectedFile) {
      setError("Select a JPEG, PNG, WebP, or PDF file to upload.");
      return;
    }
    if (!ALLOWED_MIME_TYPES.has(selectedFile.type)) {
      setError(`Unsupported file type '${selectedFile.type || "unknown"}'.`);
      return;
    }
    if (selectedFile.size <= 0 || selectedFile.size > MAX_UPLOAD_BYTES) {
      setError("File size must be greater than 0 bytes and at most 15 MiB.");
      return;
    }

    setBusy(true);
    try {
      const sha256 = await computeSha256Hex(selectedFile);
      const init = await apiFetch<InitiateUploadResponse>("/api/v1/storage/uploads", {
        method: "POST",
        headers: { "Idempotency-Key": generateRequestId() },
        body: JSON.stringify({
          category,
          declared_content_type: selectedFile.type,
          declared_size_bytes: selectedFile.size,
          original_filename: selectedFile.name,
          declared_sha256: sha256,
        }),
      });

      const msRemaining = new Date(init.expires_at).getTime() - Date.now();
      if (msRemaining < 15_000) {
        setError("Presigned upload URL expired cleanly; initiate a fresh upload session.");
        return;
      }

      await r2DirectUpload(init.upload_url, selectedFile, {
        requiredHeaders: init.required_headers,
      });

      const completed = await apiFetch<StorageAsset>(
        `/api/v1/storage/uploads/${encodeURIComponent(init.asset_id)}/complete`,
        { method: "POST" },
      );
      setStatus(
        `Uploaded ${completed.original_filename} (verification: ${completed.verification_status}, scan_status: ${completed.scan_status}).`,
      );
      setSelectedFile(null);
      await refreshAssets();
    } catch (err: unknown) {
      if (err instanceof ApiProblemError) {
        if (err.problem.status === 410) {
          setError("Upload session expired (410 Gone). Please re-initiate your upload.");
        } else if (err.problem.status === 409 && err.retryAfterSeconds) {
          setError(
            `${err.problem.detail} Retry verification after ${err.retryAfterSeconds}s.`,
          );
        } else {
          setError(err.problem.detail);
        }
      } else {
        setError("Upload workflow failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleDownload(assetId: string) {
    setError(null);
    try {
      const res = await apiFetch<{ download_url: string; expires_in_seconds: number }>(
        `/api/v1/storage/assets/${encodeURIComponent(assetId)}/download-url`,
      );
      // Presigned URLs and raw storage keys are never displayed in rendered UI text.
      setStatus(`Signed attachment URL ready (expires in ${res.expires_in_seconds}s).`);
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Unable to fetch download URL.",
      );
    }
  }

  async function handleDelete(assetId: string) {
    setError(null);
    setStatus(null);
    try {
      await apiFetch<undefined>(`/api/v1/storage/assets/${encodeURIComponent(assetId)}`, {
        method: "DELETE",
      });
      setStatus("Asset deleted cleanly.");
      await refreshAssets();
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError
          ? err.problem.detail
          : "Unable to delete asset (may be under retention or legal hold).",
      );
    }
  }

  if (!checkedRestore || auth.restoring) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Loading private document vault...
      </div>
    );
  }

  if (!auth.authenticated) {
    return (
      <div className="rounded-xl border border-amber-200 bg-white p-6">
        <h2 className="text-lg font-bold text-slate-900">Authentication Required</h2>
        <Link
          href="/auth?returnTo=/dashboard/documents"
          className="mt-4 inline-block rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white"
        >
          Sign In
        </Link>
      </div>
    );
  }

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
        onSubmit={(e) => void handleUpload(e)}
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6"
      >
        <h2 className="text-lg font-semibold text-slate-900">
          Direct R2 Quarantine Upload
        </h2>
        <p className="text-xs text-slate-600">
          Note: Uploaded assets are scanned asynchronously and remain blocked from downloads
          and profile avatar binding until <code>scan_status: &quot;clean&quot;</code> (and image
          metadata sanitization completes).
        </p>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="doc-category" className="block text-xs font-medium text-slate-700">
              Document Category
            </label>
            <select
              id="doc-category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="land_ownership_document">Land Ownership Document</option>
              <option value="agricultural_document">Agricultural Document</option>
              <option value="identity_verification_evidence">Identity Verification Evidence</option>
              <option value="application_supporting_document">Application Supporting Document</option>
              <option value="farmer_profile_image">Profile Avatar Image</option>
              <option value="crop_farm_photo">Crop / Farm Photo</option>
              <option value="general_attachment">General Attachment</option>
            </select>
          </div>

          <div>
            <label htmlFor="doc-file" className="block text-xs font-medium text-slate-700">
              File (JPEG / PNG / WebP / PDF, max 15 MiB)
            </label>
            <input
              id="doc-file"
              type="file"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
              className="mt-1 w-full text-sm text-slate-700"
            />
          </div>
        </div>

        <button
          type="submit"
          disabled={busy}
          className="rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
        >
          {busy ? "Uploading..." : "Upload Document"}
        </button>
      </form>

      <section
        aria-labelledby="vault-assets-heading"
        className="rounded-2xl border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="vault-assets-heading" className="text-base font-semibold text-slate-900">
            My Stored Assets
          </h2>
          <button
            type="button"
            disabled={busy || refreshing}
            onClick={() => void handleManualRefresh()}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {refreshing ? "Refreshing Status..." : "Refresh Status"}
          </button>
        </div>

        {(refreshing || (auth.authenticated && currentContextKey !== null && initialSettledKey !== currentContextKey)) &&
        assets.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">Loading stored assets...</p>
        ) : assets.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">No documents uploaded yet.</p>
        ) : (
          <ul className="mt-4 space-y-3">
            {assets.map((asset) => {
              const downloadable = isAssetDownloadable(asset);
              const scanInfo = getScanPresentation(asset);
              const imageAsset = isImageAsset(asset);
              return (
                <li
                  key={asset.asset_id}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 p-4"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-semibold text-slate-900">
                        {asset.original_filename}
                      </p>
                      <span
                        className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-semibold ${scanInfo.badgeClasses}`}
                      >
                        {scanInfo.badgeText}
                      </span>
                      {asset.legal_hold && (
                        <span className="inline-flex rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-900">
                          LEGAL HOLD
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-600">
                      {asset.category} · upload: {asset.upload_status} · verification:{" "}
                      {asset.verification_status} · scan_status: {asset.scan_status}
                      {imageAsset
                        ? ` · metadata_stripped: ${asset.metadata_stripped === true ? "yes" : "no"}`
                        : ""}
                    </p>
                    <p className="text-xs text-slate-600">{scanInfo.detailText}</p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={!downloadable}
                      onClick={() => void handleDownload(asset.asset_id)}
                      className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      Download URL
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDelete(asset.asset_id)}
                      className="rounded-md border border-red-300 px-3 py-1.5 text-xs font-semibold text-red-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-700"
                    >
                      Delete
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
