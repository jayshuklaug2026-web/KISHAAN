"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { EnquiryForm } from "@/features/marketplace/EnquiryModal";
import {
  type CommercialCategory,
  type CommercialListing,
  formatSqmToHectares,
  tierBadgeLabel,
  type ZoningCluStatus,
} from "@/features/marketplace/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";
import { useOptionalAuth } from "@/lib/auth-context";

const CATEGORY_LABELS: Record<CommercialCategory, string> = {
  warehouse: "Warehouse",
  dark_store: "Dark Store",
  retail_outlet: "Retail Outlet",
  industrial_plot: "Industrial Plot",
  factory_premises: "Factory Premises",
  logistics_facility: "Logistics Facility",
  cold_storage: "Cold Storage",
};

export function CommercialMarketplacePanel({
  selectedStateCode,
  selectedDistrictCode,
}: {
  selectedStateCode: string;
  selectedDistrictCode: string;
}) {
  const auth = useOptionalAuth();
  const [queryText, setQueryText] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<"" | CommercialCategory>("");
  const [zoningFilter, setZoningFilter] = useState<"" | ZoningCluStatus>("");
  const [maxRentInr, setMaxRentInr] = useState("");
  const [minClearHeight, setMinClearHeight] = useState("");
  const [minPowerKva, setMinPowerKva] = useState("");

  const [listings, setListings] = useState<CommercialListing[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeListing, setActiveListing] = useState<CommercialListing | null>(null);

  const loadListings = useCallback(async () => {
    setLoading(true);
    setError(null);
    const params = new URLSearchParams();
    if (selectedStateCode) params.set("state_code", selectedStateCode);
    if (selectedDistrictCode) params.set("district_code", selectedDistrictCode);
    if (queryText.trim()) params.set("q", queryText.trim());
    if (categoryFilter) params.set("commercial_category", categoryFilter);
    if (zoningFilter) params.set("zoning_clu_status", zoningFilter);
    if (maxRentInr.trim()) params.set("max_rent_inr", maxRentInr.trim());
    if (minClearHeight.trim()) params.set("min_clear_height_m", minClearHeight.trim());
    if (minPowerKva.trim()) params.set("min_power_kva", minPowerKva.trim());
    const qs = params.toString() ? `?${params.toString()}` : "";

    try {
      const res = await apiFetch<{ items: CommercialListing[]; total: number }>(
        `/api/v1/commercial/listings${qs}`,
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
    categoryFilter,
    zoningFilter,
    maxRentInr,
    minClearHeight,
    minPowerKva,
  ]);

  useEffect(() => {
    void loadListings();
  }, [loadListings]);

  useEffect(() => {
    if (auth && !auth.authenticated) {
      void auth.tryRestore({ protectedRoute: false });
    }
    // Restore optional user session on public commercial navigation
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function saveListing(propertyId: string) {
    if (!auth?.authenticated) {
      setError("Sign in to bookmark commercial properties.");
      return;
    }
    try {
      await apiFetch(`/api/v1/properties/${encodeURIComponent(propertyId)}/save`, {
        method: "POST",
      });
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Could not save property.");
    }
  }

  return (
    <section className="space-y-5 rounded-2xl border border-blue-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">
            Commercial &amp; Industrial Property Listings ({total})
          </h2>
          <p className="text-xs text-slate-600">
            Separated industrial/commercial vertical (warehouses, dark stores, industrial plots,
            retail, factories, and logistics hubs).
          </p>
        </div>
        <Link
          href="/dashboard"
          className="rounded-lg border border-kishaan-industrial px-3 py-1.5 text-xs font-semibold text-kishaan-industrial hover:bg-blue-50"
        >
          List Commercial Facility
        </Link>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void loadListings();
        }}
        className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-6"
      >
        <div>
          <label htmlFor="comm-q" className="block text-xs font-medium text-slate-700">
            Keyword / Hub
          </label>
          <input
            id="comm-q"
            type="text"
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            placeholder="MIDC, NH-48, Chakan..."
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="comm-category" className="block text-xs font-medium text-slate-700">
            Category
          </label>
          <select
            id="comm-category"
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value as "" | CommercialCategory)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="">All Categories</option>
            {Object.entries(CATEGORY_LABELS).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="comm-zoning" className="block text-xs font-medium text-slate-700">
            CLU / Zoning
          </label>
          <select
            id="comm-zoning"
            value={zoningFilter}
            onChange={(e) => setZoningFilter(e.target.value as "" | ZoningCluStatus)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="">Any Zoning</option>
            <option value="industrial">Industrial</option>
            <option value="commercial">Commercial</option>
            <option value="logistics">Logistics</option>
            <option value="mixed_use">Mixed Use</option>
            <option value="pending_clu">Pending CLU</option>
          </select>
        </div>
        <div>
          <label htmlFor="comm-rent" className="block text-xs font-medium text-slate-700">
            Max Rent (INR)
          </label>
          <input
            id="comm-rent"
            type="number"
            min="0"
            value={maxRentInr}
            onChange={(e) => setMaxRentInr(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="comm-height" className="block text-xs font-medium text-slate-700">
            Min Height (m)
          </label>
          <input
            id="comm-height"
            type="number"
            min="1"
            step="0.5"
            value={minClearHeight}
            onChange={(e) => setMinClearHeight(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="comm-kva" className="block text-xs font-medium text-slate-700">
            Min Power (kVA)
          </label>
          <input
            id="comm-kva"
            type="number"
            min="0"
            value={minPowerKva}
            onChange={(e) => setMinPowerKva(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-6">
          <button
            type="submit"
            disabled={loading}
            className="rounded-lg bg-kishaan-industrial px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
          >
            {loading ? "Searching..." : "Search Commercial"}
          </button>
          <button
            type="button"
            onClick={() => {
              setQueryText("");
              setCategoryFilter("");
              setZoningFilter("");
              setMaxRentInr("");
              setMinClearHeight("");
              setMinPowerKva("");
            }}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700"
          >
            Reset Filters
          </button>
        </div>
      </form>

      {error && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </p>
      )}

      {listings.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center">
          <p className="text-sm font-semibold text-slate-900">
            No published commercial or industrial listings match your filters yet.
          </p>
          <p className="mt-1 text-xs text-slate-600">
            Verified database records only — zero placeholder listings are displayed.
          </p>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {listings.map((item) => {
            const tier = tierBadgeLabel(item.verification_tier);
            return (
              <article
                key={item.id}
                className="flex flex-col justify-between rounded-xl border border-slate-200 p-4"
              >
                <div>
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <span className="inline-block rounded bg-blue-50 px-2 py-0.5 text-[11px] font-semibold text-kishaan-industrial">
                        {CATEGORY_LABELS[item.commercial_category]}
                      </span>
                      <h3 className="mt-1 text-base font-bold text-slate-900">{item.title}</h3>
                    </div>
                    <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${tier.classes}`}>
                      {tier.text}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">
                    {item.locality_text}, {item.state_code} · Zoning:{" "}
                    <span className="uppercase">{item.zoning_clu_status}</span>
                  </p>
                  <dl className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-700">
                    <div>
                      <dt className="text-[11px] text-slate-500">Plot / Area</dt>
                      <dd className="font-semibold">
                        {item.entered_area_value} {item.entered_area_unit} (
                        {formatSqmToHectares(item.canonical_area_sqm)})
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Expected Rent</dt>
                      <dd className="font-semibold text-kishaan-industrial">
                        ₹{item.expected_rent_inr} / {item.rent_period}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Clear Height / Docks</dt>
                      <dd>
                        {item.clear_height_m ? `${item.clear_height_m} m` : "—"} ·{" "}
                        {item.dock_count ?? 0} docks
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Power Load</dt>
                      <dd>{item.power_load_kva ? `${item.power_load_kva} kVA` : "—"}</dd>
                    </div>
                  </dl>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                  <button
                    type="button"
                    onClick={() => setActiveListing(item)}
                    className="rounded-lg bg-kishaan-industrial px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    Inspect &amp; Enquire
                  </button>
                  <button
                    type="button"
                    onClick={() => void saveListing(item.id)}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700"
                  >
                    Save
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {activeListing && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="comm-detail-title"
          className="rounded-2xl border-2 border-kishaan-industrial bg-white p-5 shadow-md"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 id="comm-detail-title" className="text-lg font-bold text-slate-900">
                {activeListing.title}
              </h3>
              <p className="text-xs text-slate-600">
                {CATEGORY_LABELS[activeListing.commercial_category]} · {activeListing.locality_text},{" "}
                {activeListing.state_code}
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
            {activeListing.description || "No additional commercial details provided."}
          </p>
          <div className="mt-4">
            <EnquiryForm
              propertyId={activeListing.id}
              propertyTitle={activeListing.title}
              returnToPath="/commercial"
            />
          </div>
        </div>
      )}

      <div className="rounded-xl border border-blue-200 bg-blue-50/70 p-4 text-xs text-slate-700">
        <p className="font-semibold text-slate-900">
          LocationSense &amp; CommercialMatch AI Status: Unavailable
        </p>
        <p className="mt-1">
          Highway/rail proximity ML scoring remains disabled until licensed transport GIS datasets
          and trained scoring artifacts are deployed.
        </p>
      </div>
    </section>
  );
}
