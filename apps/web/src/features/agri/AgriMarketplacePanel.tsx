"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { EnquiryForm } from "@/features/marketplace/EnquiryModal";
import {
  type AgriListing,
  formatSqmToHectares,
  tierBadgeLabel,
  type WaterAvailability,
} from "@/features/marketplace/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";
import { useOptionalAuth } from "@/lib/auth-context";

export function AgriMarketplacePanel({
  selectedStateCode,
  selectedDistrictCode,
}: {
  selectedStateCode: string;
  selectedDistrictCode: string;
}) {
  const auth = useOptionalAuth();
  const [queryText, setQueryText] = useState("");
  const [maxRentInr, setMaxRentInr] = useState("");
  const [minAreaSqm, setMinAreaSqm] = useState("");
  const [minLeaseMonths, setMinLeaseMonths] = useState("");
  const [waterFilter, setWaterFilter] = useState<"" | WaterAvailability>("");

  const [listings, setListings] = useState<AgriListing[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [savedIds, setSavedIds] = useState<Set<string>>(new Set());
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [compareItems, setCompareItems] = useState<AgriListing[] | null>(null);
  const [activeListing, setActiveListing] = useState<AgriListing | null>(null);
  const [mediaPreviewUrls, setMediaPreviewUrls] = useState<Record<string, string>>({});

  const loadListings = useCallback(async () => {
    setLoading(true);
    setError(null);
    const params = new URLSearchParams();
    if (selectedStateCode) params.set("state_code", selectedStateCode);
    if (selectedDistrictCode) params.set("district_code", selectedDistrictCode);
    if (queryText.trim()) params.set("q", queryText.trim());
    if (maxRentInr.trim()) params.set("max_rent_inr", maxRentInr.trim());
    if (minAreaSqm.trim()) params.set("min_area_sqm", minAreaSqm.trim());
    if (minLeaseMonths.trim()) params.set("min_lease_months", minLeaseMonths.trim());
    if (waterFilter) params.set("water_availability", waterFilter);
    const qs = params.toString() ? `?${params.toString()}` : "";

    try {
      const res = await apiFetch<{ items: AgriListing[]; total: number }>(
        `/api/v1/agricultural/listings${qs}`,
        { credentials: "omit", skipAuth: true },
      );
      setListings(Array.isArray(res.items) ? res.items : []);
      setTotal(typeof res.total === "number" ? res.total : 0);
    } catch (err: unknown) {
      if (err instanceof ApiProblemError && err.problem.status !== 404) {
        setError(err.problem.detail);
      } else {
        setListings([]);
        setTotal(0);
      }
    } finally {
      setLoading(false);
    }
  }, [
    selectedStateCode,
    selectedDistrictCode,
    queryText,
    maxRentInr,
    minAreaSqm,
    minLeaseMonths,
    waterFilter,
  ]);

  useEffect(() => {
    void loadListings();
  }, [loadListings]);

  useEffect(() => {
    if (auth && !auth.authenticated) {
      void auth.tryRestore({ protectedRoute: false });
    }
    // Restore optional user session on public marketplace navigation
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!auth?.authenticated) {
      setSavedIds(new Set());
      return;
    }
    apiFetch<{ items: Array<{ property_id: string }> }>("/api/v1/properties/saved")
      .then((res) => {
        setSavedIds(new Set((res.items ?? []).map((item) => item.property_id)));
      })
      .catch(() => {
        // Non-blocking
      });
  }, [auth?.authenticated]);

  async function toggleSave(propertyId: string) {
    if (!auth?.authenticated) {
      setError("Sign in first to save favourite agricultural listings.");
      return;
    }
    const isSaved = savedIds.has(propertyId);
    try {
      if (isSaved) {
        await apiFetch(`/api/v1/properties/${encodeURIComponent(propertyId)}/save`, {
          method: "DELETE",
        });
        setSavedIds((prev) => {
          const next = new Set(prev);
          next.delete(propertyId);
          return next;
        });
      } else {
        await apiFetch(`/api/v1/properties/${encodeURIComponent(propertyId)}/save`, {
          method: "POST",
        });
        setSavedIds((prev) => new Set(prev).add(propertyId));
      }
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Could not update favourite.");
    }
  }

  function toggleCompare(propertyId: string) {
    setCompareItems(null);
    setCompareIds((prev) => {
      if (prev.includes(propertyId)) return prev.filter((id) => id !== propertyId);
      if (prev.length >= 4) return prev;
      return [...prev, propertyId];
    });
  }

  async function runCompare() {
    if (compareIds.length === 0) return;
    const qs = compareIds.map((id) => `ids=${encodeURIComponent(id)}`).join("&");
    try {
      const res = await apiFetch<{ items: AgriListing[] }>(
        `/api/v1/agricultural/listings/compare?${qs}`,
        { credentials: "omit", skipAuth: true },
      );
      setCompareItems(res.items ?? []);
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Comparison failed.");
    }
  }

  async function loadApprovedPhoto(propertyId: string, mediaId: string) {
    try {
      const res = await apiFetch<{ download_url: string }>(
        `/api/v1/properties/${encodeURIComponent(propertyId)}/media/${encodeURIComponent(mediaId)}/view-url`,
        { skipAuth: !auth?.authenticated },
      );
      setMediaPreviewUrls((prev) => ({ ...prev, [mediaId]: res.download_url }));
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError
          ? err.problem.detail
          : "Photo preview unavailable until storage and security scan complete.",
      );
    }
  }

  return (
    <section className="space-y-5 rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">
            Published Agricultural Land Listings ({total})
          </h2>
          <p className="text-xs text-slate-600">
            Backed strictly by real database records. Zero synthetic or fabricated parcels.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {compareIds.length > 0 && (
            <button
              type="button"
              onClick={() => void runCompare()}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white"
            >
              Compare Selected ({compareIds.length}/4)
            </button>
          )}
          <Link
            href="/dashboard"
            className="rounded-lg border border-kishaan-green px-3 py-1.5 text-xs font-semibold text-kishaan-green hover:bg-emerald-50"
          >
            List / Manage Farmland
          </Link>
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void loadListings();
        }}
        className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-5"
      >
        <div>
          <label htmlFor="agri-search-q" className="block text-xs font-medium text-slate-700">
            Location / Keyword
          </label>
          <input
            id="agri-search-q"
            type="text"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            placeholder="Village, canal, crop..."
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="agri-min-area" className="block text-xs font-medium text-slate-700">
            Min Area (sq m)
          </label>
          <input
            id="agri-min-area"
            type="number"
            min="1"
            value={minAreaSqm}
            onChange={(e) => setMinAreaSqm(e.target.value)}
            placeholder="e.g. 4000"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="agri-max-rent" className="block text-xs font-medium text-slate-700">
            Max Rent (INR)
          </label>
          <input
            id="agri-max-rent"
            type="number"
            min="0"
            value={maxRentInr}
            onChange={(e) => setMaxRentInr(e.target.value)}
            placeholder="e.g. 150000"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="agri-min-lease" className="block text-xs font-medium text-slate-700">
            Min Lease (months)
          </label>
          <input
            id="agri-min-lease"
            type="number"
            min="1"
            value={minLeaseMonths}
            onChange={(e) => setMinLeaseMonths(e.target.value)}
            placeholder="e.g. 12"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="agri-water" className="block text-xs font-medium text-slate-700">
            Water Availability
          </label>
          <select
            id="agri-water"
            value={waterFilter}
            onChange={(e) => setWaterFilter(e.target.value as "" | WaterAvailability)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="">Any Water Profile</option>
            <option value="abundant">Abundant</option>
            <option value="seasonal">Seasonal</option>
            <option value="limited">Limited</option>
            <option value="rainfed">Rainfed</option>
          </select>
        </div>
        <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-5">
          <button
            type="submit"
            disabled={loading}
            className="rounded-lg bg-kishaan-green px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
          >
            {loading ? "Searching..." : "Search Farmland"}
          </button>
          <button
            type="button"
            onClick={() => {
              setQueryText("");
              setMaxRentInr("");
              setMinAreaSqm("");
              setMinLeaseMonths("");
              setWaterFilter("");
            }}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700"
          >
            Reset Filters
          </button>
        </div>
      </form>

      {error && (
        <p role="status" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </p>
      )}

      {listings.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center">
          <p className="text-sm font-semibold text-slate-900">
            No published agricultural listings match the current filters.
          </p>
          <p className="mt-1 text-xs text-slate-600">
            KISHAAN displays verified database records only. Register or sign in as a Landowner to
            publish an authentic parcel.
          </p>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {listings.map((item) => {
            const tier = tierBadgeLabel(item.verification_tier);
            const saved = savedIds.has(item.id);
            const compared = compareIds.includes(item.id);
            return (
              <article
                key={item.id}
                className="flex flex-col justify-between rounded-xl border border-slate-200 p-4"
              >
                <div>
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <h3 className="text-base font-bold text-slate-900">{item.title}</h3>
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${tier.classes}`}>
                      {tier.text}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">
                    {item.locality_text}, {item.state_code}
                    {item.pincode ? ` · PIN ${item.pincode}` : ""}
                  </p>
                  <dl className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-700">
                    <div>
                      <dt className="text-[11px] text-slate-500">Area</dt>
                      <dd className="font-semibold">
                        {item.entered_area_value} {item.entered_area_unit} (
                        {formatSqmToHectares(item.canonical_area_sqm)})
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Expected Rent</dt>
                      <dd className="font-semibold text-kishaan-green">
                        ₹{item.expected_rent_inr} / {item.rent_period}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Lease Duration</dt>
                      <dd>
                        {item.lease_duration_min_months}–{item.lease_duration_max_months} months
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Water Profile</dt>
                      <dd className="capitalize">{item.water_availability}</dd>
                    </div>
                  </dl>
                  {item.soil_type && (
                    <p className="mt-2 text-xs text-slate-600">
                      Soil: {item.soil_type} ({item.soil_verified ? "Verified" : "Owner-reported"})
                    </p>
                  )}
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                  <button
                    type="button"
                    onClick={() => setActiveListing(item)}
                    className="rounded-lg bg-kishaan-green px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    View Details &amp; Enquire
                  </button>
                  <button
                    type="button"
                    onClick={() => void toggleSave(item.id)}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                      saved
                        ? "border-emerald-600 bg-emerald-50 text-emerald-900"
                        : "border-slate-300 text-slate-700"
                    }`}
                  >
                    {saved ? "Saved" : "Save"}
                  </button>
                  <label className="ml-auto flex items-center gap-1.5 text-xs text-slate-700">
                    <input
                      type="checkbox"
                      checked={compared}
                      onChange={() => toggleCompare(item.id)}
                      disabled={!compared && compareIds.length >= 4}
                      className="h-4 w-4 rounded border-slate-300 text-kishaan-green"
                    />
                    Compare
                  </label>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {compareItems && compareItems.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-900">
              Side-by-Side Agricultural Land Comparison
            </h3>
            <button
              type="button"
              onClick={() => setCompareItems(null)}
              className="text-xs font-semibold text-slate-600 underline"
            >
              Close Comparison
            </button>
          </div>
          <table className="mt-3 min-w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200">
                <th className="py-2 pr-4 font-semibold text-slate-700">Attribute</th>
                {compareItems.map((it) => (
                  <th key={it.id} className="py-2 pr-4 font-semibold text-slate-900">
                    {it.title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              <tr>
                <td className="py-2 pr-4 font-medium text-slate-600">Location</td>
                {compareItems.map((it) => (
                  <td key={it.id} className="py-2 pr-4">
                    {it.locality_text}, {it.state_code}
                  </td>
                ))}
              </tr>
              <tr>
                <td className="py-2 pr-4 font-medium text-slate-600">Canonical Area</td>
                {compareItems.map((it) => (
                  <td key={it.id} className="py-2 pr-4">
                    {it.entered_area_value} {it.entered_area_unit} ({formatSqmToHectares(it.canonical_area_sqm)})
                  </td>
                ))}
              </tr>
              <tr>
                <td className="py-2 pr-4 font-medium text-slate-600">Rent</td>
                {compareItems.map((it) => (
                  <td key={it.id} className="py-2 pr-4">
                    ₹{it.expected_rent_inr} / {it.rent_period}
                  </td>
                ))}
              </tr>
              <tr>
                <td className="py-2 pr-4 font-medium text-slate-600">Water / Irrigation</td>
                {compareItems.map((it) => (
                  <td key={it.id} className="py-2 pr-4">
                    {it.water_availability} ({it.irrigation_sources.join(", ") || "unspecified"})
                  </td>
                ))}
              </tr>
              <tr>
                <td className="py-2 pr-4 font-medium text-slate-600">Soil &amp; Tier</td>
                {compareItems.map((it) => (
                  <td key={it.id} className="py-2 pr-4">
                    {it.soil_type || "Not specified"} · {it.verification_tier}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}

      {activeListing && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="agri-detail-title"
          className="rounded-2xl border-2 border-kishaan-green bg-white p-5 shadow-md"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 id="agri-detail-title" className="text-lg font-bold text-slate-900">
                {activeListing.title}
              </h3>
              <p className="text-xs text-slate-600">
                {activeListing.locality_text}, {activeListing.state_code} ·{" "}
                {activeListing.entered_area_value} {activeListing.entered_area_unit} (
                {activeListing.canonical_area_sqm} sq m)
              </p>
            </div>
            <button
              type="button"
              onClick={() => setActiveListing(null)}
              className="rounded-md border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700"
            >
              Close
            </button>
          </div>

          <p className="mt-3 text-sm text-slate-700">
            {activeListing.description || "No additional parcel description provided."}
          </p>

          <div className="mt-4 grid gap-3 text-xs sm:grid-cols-3">
            <div className="rounded-lg bg-slate-50 p-3">
              <p className="font-semibold text-slate-800">Water &amp; Irrigation</p>
              <p className="mt-1 capitalize">{activeListing.water_availability}</p>
              <p className="mt-0.5 text-slate-600">
                Sources: {activeListing.irrigation_sources.join(", ") || "Not listed"}
              </p>
            </div>
            <div className="rounded-lg bg-slate-50 p-3">
              <p className="font-semibold text-slate-800">Soil Profile</p>
              <p className="mt-1">
                {activeListing.soil_type || "Unverified / Not provided"}
                {activeListing.soil_ph ? ` · pH ${activeListing.soil_ph}` : ""}
              </p>
              <p className="mt-0.5 text-slate-600">
                {activeListing.soil_verified ? "Verified report attached" : "Self-declared"}
              </p>
            </div>
            <div className="rounded-lg bg-slate-50 p-3">
              <p className="font-semibold text-slate-800">Lease Terms</p>
              <p className="mt-1 font-semibold text-kishaan-green">
                ₹{activeListing.expected_rent_inr} / {activeListing.rent_period}
              </p>
              <p className="mt-0.5 text-slate-600">
                {activeListing.lease_duration_min_months}–{activeListing.lease_duration_max_months} months
              </p>
            </div>
          </div>

          {activeListing.media.length > 0 && (
            <div className="mt-4">
              <p className="text-xs font-semibold text-slate-800">Approved Property Photos</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {activeListing.media.map((m) => (
                  <div key={m.id} className="rounded-lg border border-slate-200 p-2 text-xs">
                    {mediaPreviewUrls[m.id] ? (
                      <a
                        href={mediaPreviewUrls[m.id]}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-semibold text-kishaan-green underline"
                      >
                        Open Verified Photo ({m.id.slice(0, 8)})
                      </a>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void loadApprovedPhoto(activeListing.id, m.id)}
                        className="font-semibold text-kishaan-green underline"
                      >
                        Load Clean Photo ({m.id.slice(0, 8)})
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="mt-4">
            <EnquiryForm
              propertyId={activeListing.id}
              propertyTitle={activeListing.title}
              returnToPath="/agri"
            />
          </div>
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-700">
        <p className="font-semibold text-slate-900">
          AI/ML CropSense &amp; SoilSense Advisory Status: Unavailable
        </p>
        <p className="mt-1">
          Per KISHAAN&apos;s No-Fake-AI policy, automated crop recommendations, soil predictions, and
          land price estimates remain disabled until trained model artifacts and licensed ICAR/IMD
          datasets are deployed.
        </p>
      </div>
    </section>
  );
}
