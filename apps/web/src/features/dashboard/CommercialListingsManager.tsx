"use client";

import { useCallback, useEffect, useState } from "react";

import type { GeoStateItem } from "@/features/geo/types";
import type {
  CommercialCategory,
  CommercialListing,
  RentPeriod,
  ZoningCluStatus,
} from "@/features/marketplace/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

export function CommercialListingsManager() {
  const [states, setStates] = useState<GeoStateItem[]>([]);
  const [listings, setListings] = useState<CommercialListing[]>([]);

  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<CommercialCategory>("warehouse");
  const [zoning, setZoning] = useState<ZoningCluStatus>("industrial");
  const [stateCode, setStateCode] = useState("IN-MH");
  const [localityText, setLocalityText] = useState("");
  const [areaValue, setAreaValue] = useState("10000");
  const [areaUnit, setAreaUnit] = useState("sq_ft");
  const [rentInr, setRentInr] = useState("180000");
  const [rentPeriod, setRentPeriod] = useState<RentPeriod>("monthly");
  const [clearHeight, setClearHeight] = useState("");
  const [powerKva, setPowerKva] = useState("");
  const [dockCount, setDockCount] = useState("");
  const [publishNow, setPublishNow] = useState(true);

  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMine = useCallback(async () => {
    try {
      const res = await apiFetch<{ items: CommercialListing[] }>("/api/v1/commercial/listings/mine");
      setListings(Array.isArray(res.items) ? res.items : []);
    } catch {
      // Non-blocking
    }
  }, []);

  useEffect(() => {
    void loadMine();
    apiFetch<{ items: GeoStateItem[] }>("/api/v1/geo/states", {
      credentials: "omit",
      skipAuth: true,
    })
      .then((res) => setStates(res.items ?? []))
      .catch(() => {});
  }, [loadMine]);

  async function handleCreate(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);
    if (title.trim().length < 4 || localityText.trim().length < 2) {
      setError("Enter a commercial property title and locality.");
      return;
    }
    setBusy(true);
    try {
      const payload: Record<string, unknown> = {
        title: title.trim(),
        commercial_category: category,
        zoning_clu_status: zoning,
        state_code: stateCode,
        locality_text: localityText.trim(),
        entered_area_value: areaValue.trim(),
        entered_area_unit: areaUnit,
        expected_rent_inr: rentInr.trim(),
        rent_period: rentPeriod,
        publish_now: publishNow,
      };
      if (clearHeight.trim()) payload.clear_height_m = clearHeight.trim();
      if (powerKva.trim()) payload.power_load_kva = powerKva.trim();
      if (dockCount.trim()) payload.dock_count = Number(dockCount);

      await apiFetch("/api/v1/commercial/listings", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setTitle("");
      setLocalityText("");
      setStatus("Commercial listing created cleanly.");
      await loadMine();
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Failed to create commercial listing.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function togglePublish(item: CommercialListing) {
    const endpoint = item.status === "published" ? "pause" : "publish";
    await apiFetch(`/api/v1/commercial/listings/${encodeURIComponent(item.id)}/${endpoint}`, {
      method: "POST",
    });
    await loadMine();
  }

  async function deleteListing(id: string) {
    await apiFetch(`/api/v1/commercial/listings/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    await loadMine();
  }

  return (
    <section className="space-y-4 rounded-2xl border border-blue-200 bg-white p-6">
      <div>
        <h3 className="text-base font-bold text-slate-900">
          Commercial &amp; Industrial Properties ({listings.length})
        </h3>
        <p className="text-xs text-slate-600">
          Separated vertical for warehouses, dark stores, industrial plots, retail, factories,
          and cold-chain facilities.
        </p>
      </div>

      <div aria-live="polite">
        {error && (
          <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {error}
          </p>
        )}
        {status && (
          <p className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
            {status}
          </p>
        )}
      </div>

      <form onSubmit={(e) => void handleCreate(e)} className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-3">
        <div className="sm:col-span-2">
          <label htmlFor="comm-create-title" className="block text-xs font-medium text-slate-700">
            Facility Title
          </label>
          <input
            id="comm-create-title"
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. Chakan Logistics Warehouse Bay"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="comm-create-cat" className="block text-xs font-medium text-slate-700">
            Category
          </label>
          <select
            id="comm-create-cat"
            value={category}
            onChange={(e) => setCategory(e.target.value as CommercialCategory)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="warehouse">Warehouse</option>
            <option value="dark_store">Dark Store</option>
            <option value="retail_outlet">Retail Outlet</option>
            <option value="industrial_plot">Industrial Plot</option>
            <option value="factory_premises">Factory Premises</option>
            <option value="logistics_facility">Logistics Facility</option>
            <option value="cold_storage">Cold Storage</option>
          </select>
        </div>

        <div>
          <label htmlFor="comm-create-state" className="block text-xs font-medium text-slate-700">
            State / UT
          </label>
          <select
            id="comm-create-state"
            value={stateCode}
            onChange={(e) => setStateCode(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            {states.length === 0 ? (
              <option value="IN-MH">Maharashtra (IN-MH)</option>
            ) : (
              states.map((s) => (
                <option key={s.state_code} value={s.state_code}>
                  {s.name_en} ({s.state_code})
                </option>
              ))
            )}
          </select>
        </div>

        <div>
          <label htmlFor="comm-create-loc" className="block text-xs font-medium text-slate-700">
            Industrial Park / Locality
          </label>
          <input
            id="comm-create-loc"
            type="text"
            value={localityText}
            onChange={(e) => setLocalityText(e.target.value)}
            placeholder="MIDC Phase II, Pune"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>

        <div>
          <label htmlFor="comm-create-zoning" className="block text-xs font-medium text-slate-700">
            Zoning / CLU
          </label>
          <select
            id="comm-create-zoning"
            value={zoning}
            onChange={(e) => setZoning(e.target.value as ZoningCluStatus)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="industrial">Industrial</option>
            <option value="commercial">Commercial</option>
            <option value="logistics">Logistics</option>
            <option value="mixed_use">Mixed Use</option>
            <option value="pending_clu">Pending CLU</option>
          </select>
        </div>

        <div>
          <label htmlFor="comm-create-area" className="block text-xs font-medium text-slate-700">
            Area Value
          </label>
          <input
            id="comm-create-area"
            type="number"
            min="1"
            value={areaValue}
            onChange={(e) => setAreaValue(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>

        <div>
          <label htmlFor="comm-create-unit" className="block text-xs font-medium text-slate-700">
            Area Unit
          </label>
          <select
            id="comm-create-unit"
            value={areaUnit}
            onChange={(e) => setAreaUnit(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="sq_ft">Square Foot</option>
            <option value="sq_m">Square Metre</option>
            <option value="acre">Acre</option>
            <option value="hectare">Hectare</option>
          </select>
        </div>

        <div>
          <label htmlFor="comm-create-rent" className="block text-xs font-medium text-slate-700">
            Expected Commercial Rent (INR)
          </label>
          <input
            id="comm-create-rent"
            type="number"
            min="0"
            value={rentInr}
            onChange={(e) => setRentInr(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>

        <div>
          <label htmlFor="comm-create-period" className="block text-xs font-medium text-slate-700">
            Rent Period
          </label>
          <select
            id="comm-create-period"
            value={rentPeriod}
            onChange={(e) => setRentPeriod(e.target.value as RentPeriod)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="monthly">Monthly</option>
            <option value="annual">Annual</option>
          </select>
        </div>

        <div>
          <label htmlFor="comm-create-height" className="block text-xs font-medium text-slate-700">
            Clear Height (m)
          </label>
          <input
            id="comm-create-height"
            type="number"
            step="0.5"
            value={clearHeight}
            onChange={(e) => setClearHeight(e.target.value)}
            placeholder="10"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
          />
        </div>

        <div>
          <label htmlFor="comm-create-kva" className="block text-xs font-medium text-slate-700">
            Power (kVA) / Docks
          </label>
          <div className="mt-1 flex gap-2">
            <input
              id="comm-create-kva"
              type="number"
              value={powerKva}
              onChange={(e) => setPowerKva(e.target.value)}
              placeholder="kVA"
              className="w-1/2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm"
            />
            <input
              aria-label="Dock count"
              type="number"
              value={dockCount}
              onChange={(e) => setDockCount(e.target.value)}
              placeholder="Docks"
              className="w-1/2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm"
            />
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 sm:col-span-3">
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={publishNow}
              onChange={(e) => setPublishNow(e.target.checked)}
            />
            Publish immediately
          </label>
          <button
            type="submit"
            disabled={busy}
            className="rounded-lg bg-kishaan-industrial px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
          >
            {busy ? "Creating..." : "Create Commercial Listing"}
          </button>
        </div>
      </form>

      {listings.length > 0 && (
        <ul className="space-y-2">
          {listings.map((item) => (
            <li
              key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3 text-xs"
            >
              <div>
                <span className="font-bold text-slate-900">{item.title}</span> ·{" "}
                <span>{item.commercial_category}</span> · {item.locality_text}, {item.state_code}{" "}
                · Status: <strong>{item.status}</strong> ({item.moderation_status})
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => void togglePublish(item)}
                  className="rounded border border-kishaan-industrial px-2 py-1 font-semibold text-kishaan-industrial"
                >
                  {item.status === "published" ? "Unpublish" : "Publish"}
                </button>
                <button
                  type="button"
                  onClick={() => void deleteListing(item.id)}
                  className="rounded border border-red-300 px-2 py-1 font-semibold text-red-700"
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
