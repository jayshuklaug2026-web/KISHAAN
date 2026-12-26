"use client";

import { useCallback, useEffect, useState } from "react";

import type { GeoDistrictItem, GeoStateItem, LandUnitItem } from "@/features/geo/types";
import type { AgriListing, RentPeriod, WaterAvailability } from "@/features/marketplace/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

interface VaultAssetOption {
  asset_id: string;
  category: string;
  original_filename: string;
  scan_status: string;
  upload_status: string;
}

const IRRIGATION_OPTIONS = [
  "borewell",
  "canal",
  "drip",
  "sprinkler",
  "river_pond",
  "rainfed",
  "open_well",
] as const;

export function AgriListingsManager() {
  const [states, setStates] = useState<GeoStateItem[]>([]);
  const [districts, setDistricts] = useState<GeoDistrictItem[]>([]);
  const [units, setUnits] = useState<LandUnitItem[]>([]);
  const [vaultAssets, setVaultAssets] = useState<VaultAssetOption[]>([]);
  const [listings, setListings] = useState<AgriListing[]>([]);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [stateCode, setStateCode] = useState("IN-UP");
  const [districtCode, setDistrictCode] = useState("");
  const [localityText, setLocalityText] = useState("");
  const [pincode, setPincode] = useState("");
  const [areaValue, setAreaValue] = useState("2");
  const [areaUnit, setAreaUnit] = useState("acre");
  const [rentInr, setRentInr] = useState("50000");
  const [rentPeriod, setRentPeriod] = useState<RentPeriod>("annual");
  const [minMonths, setMinMonths] = useState("12");
  const [maxMonths, setMaxMonths] = useState("60");
  const [waterAvail, setWaterAvail] = useState<WaterAvailability>("seasonal");
  const [irrigationSources, setIrrigationSources] = useState<string[]>(["borewell"]);
  const [soilType, setSoilType] = useState("");
  const [soilVerified, setSoilVerified] = useState(false);
  const [suitableCropsText, setSuitableCropsText] = useState("");
  const [publishNow, setPublishNow] = useState(true);
  const [attachAssetMap, setAttachAssetMap] = useState<Record<string, string>>({});

  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMine = useCallback(async () => {
    try {
      const res = await apiFetch<{ items: AgriListing[] }>("/api/v1/agricultural/listings/mine");
      setListings(Array.isArray(res.items) ? res.items : []);
    } catch {
      // Handled gracefully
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

    apiFetch<{ items: VaultAssetOption[] }>("/api/v1/storage/assets?limit=50")
      .then((res) => setVaultAssets(res.items ?? []))
      .catch(() => {});
  }, [loadMine]);

  useEffect(() => {
    if (!stateCode) {
      setDistricts([]);
      return;
    }
    apiFetch<{ items: GeoDistrictItem[] }>(
      `/api/v1/geo/states/${encodeURIComponent(stateCode)}/districts`,
      { credentials: "omit", skipAuth: true },
    )
      .then((res) => setDistricts(res.items ?? []))
      .catch(() => setDistricts([]));

    const params = new URLSearchParams({ state_code: stateCode });
    if (districtCode) params.set("district_code", districtCode);
    apiFetch<{ items: LandUnitItem[] }>(`/api/v1/land-units?${params.toString()}`, {
      credentials: "omit",
      skipAuth: true,
    })
      .then((res) => setUnits(res.items ?? []))
      .catch(() => {});
  }, [stateCode, districtCode]);

  function toggleIrrigation(src: string) {
    setIrrigationSources((prev) =>
      prev.includes(src) ? prev.filter((item) => item !== src) : [...prev, src],
    );
  }

  function startEdit(item: AgriListing) {
    setEditingId(item.id);
    setTitle(item.title);
    setDescription(item.description);
    setStateCode(item.state_code);
    setDistrictCode(item.district_code ?? "");
    setLocalityText(item.locality_text);
    setPincode(item.pincode ?? "");
    setAreaValue(item.entered_area_value);
    setAreaUnit(item.entered_area_unit);
    setRentInr(item.expected_rent_inr);
    setRentPeriod(item.rent_period);
    setMinMonths(String(item.lease_duration_min_months));
    setMaxMonths(String(item.lease_duration_max_months));
    setWaterAvail(item.water_availability);
    setIrrigationSources(item.irrigation_sources);
    setSoilType(item.soil_type ?? "");
    setSoilVerified(item.soil_verified);
    setSuitableCropsText(item.suitable_crops.join(", "));
    setError(null);
    setStatus(null);
  }

  function resetForm() {
    setEditingId(null);
    setTitle("");
    setDescription("");
    setLocalityText("");
    setPincode("");
    setSoilType("");
    setSoilVerified(false);
    setSuitableCropsText("");
  }

  async function handleSaveListing(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);
    if (title.trim().length < 4 || localityText.trim().length < 2) {
      setError("Enter a parcel title (min 4 chars) and locality description.");
      return;
    }
    setBusy(true);
    try {
      const suitableCrops = suitableCropsText
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean);

      const basePayload: Record<string, unknown> = {
        title: title.trim(),
        description: description.trim(),
        state_code: stateCode,
        district_code: districtCode || null,
        locality_text: localityText.trim(),
        pincode: pincode.trim() || null,
        entered_area_value: areaValue.trim(),
        entered_area_unit: areaUnit,
        expected_rent_inr: rentInr.trim(),
        rent_period: rentPeriod,
        lease_duration_min_months: Number(minMonths),
        lease_duration_max_months: Number(maxMonths),
        water_availability: waterAvail,
        irrigation_sources: irrigationSources,
        soil_type: soilType.trim() || null,
        soil_verified: soilVerified,
        suitable_crops: suitableCrops,
      };

      if (editingId) {
        await apiFetch(`/api/v1/agricultural/listings/${encodeURIComponent(editingId)}`, {
          method: "PATCH",
          body: JSON.stringify(basePayload),
        });
        setStatus("Agricultural listing updated.");
      } else {
        await apiFetch("/api/v1/agricultural/listings", {
          method: "POST",
          body: JSON.stringify({ ...basePayload, publish_now: publishNow }),
        });
        setStatus("Agricultural listing created cleanly.");
      }
      resetForm();
      await loadMine();
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Failed to save agricultural listing.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function togglePublish(item: AgriListing) {
    setError(null);
    setStatus(null);
    const endpoint = item.status === "published" ? "pause" : "publish";
    try {
      await apiFetch(
        `/api/v1/agricultural/listings/${encodeURIComponent(item.id)}/${endpoint}`,
        { method: "POST" },
      );
      setStatus(endpoint === "publish" ? "Listing published." : "Listing paused.");
      await loadMine();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Status change failed.");
    }
  }

  async function deleteListing(propertyId: string) {
    setError(null);
    setStatus(null);
    try {
      await apiFetch(`/api/v1/agricultural/listings/${encodeURIComponent(propertyId)}`, {
        method: "DELETE",
      });
      setStatus("Listing deleted from active marketplace.");
      await loadMine();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to delete listing.");
    }
  }

  async function handleAttachPhoto(propertyId: string) {
    const assetId = attachAssetMap[propertyId];
    if (!assetId) return;
    setError(null);
    setStatus(null);
    try {
      await apiFetch(`/api/v1/properties/${encodeURIComponent(propertyId)}/media`, {
        method: "POST",
        body: JSON.stringify({ asset_id: assetId, media_role: "photo" }),
      });
      setStatus("Photo asset linked (remains private until security scan & admin approval).");
      await loadMine();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to attach media.");
    }
  }

  return (
    <section className="space-y-5 rounded-2xl border border-emerald-200 bg-white p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-base font-bold text-slate-900">
            Landowner Agricultural Listings ({listings.length})
          </h3>
          <p className="text-xs text-slate-600">
            Create, edit, publish, pause, or attach scanned property photos using exact
            state-scoped land units.
          </p>
        </div>
        {editingId && (
          <button
            type="button"
            onClick={resetForm}
            className="rounded-lg border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700"
          >
            Cancel Edit
          </button>
        )}
      </div>

      <div aria-live="polite">
        {error && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {error}
          </p>
        )}
        {status && (
          <p className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
            {status}
          </p>
        )}
      </div>

      <form onSubmit={(e) => void handleSaveListing(e)} className="grid gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label htmlFor="agri-create-title" className="block text-xs font-medium text-slate-700">
            Parcel Title
          </label>
          <input
            id="agri-create-title"
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. Canal-Irrigated Wheat & Paddy Land in Barabanki"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div className="sm:col-span-2">
          <label htmlFor="agri-create-desc" className="block text-xs font-medium text-slate-700">
            Description (water, access road, fencing, crop history)
          </label>
          <textarea
            id="agri-create-desc"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-state" className="block text-xs font-medium text-slate-700">
            State / Union Territory
          </label>
          <select
            id="agri-create-state"
            value={stateCode}
            onChange={(e) => {
              setStateCode(e.target.value);
              setDistrictCode("");
            }}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            {states.length === 0 ? (
              <option value="IN-UP">Uttar Pradesh (IN-UP)</option>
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
          <label htmlFor="agri-create-district" className="block text-xs font-medium text-slate-700">
            Verified District ({districts.length > 0 ? "LGD loaded" : "optional until LGD CSV seeded"})
          </label>
          <select
            id="agri-create-district"
            value={districtCode}
            disabled={districts.length === 0}
            onChange={(e) => setDistrictCode(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-100"
          >
            <option value="">{districts.length > 0 ? "Select verified district" : "Use locality field below"}</option>
            {districts.map((d) => (
              <option key={d.district_code} value={d.district_code}>
                {d.name_en}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="agri-create-locality" className="block text-xs font-medium text-slate-700">
            Village / Tehsil / Locality Description
          </label>
          <input
            id="agri-create-locality"
            type="text"
            value={localityText}
            onChange={(e) => setLocalityText(e.target.value)}
            placeholder="Dewa Road, Barabanki"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-pin" className="block text-xs font-medium text-slate-700">
            6-Digit PIN Code (optional)
          </label>
          <input
            id="agri-create-pin"
            type="text"
            maxLength={6}
            value={pincode}
            onChange={(e) => setPincode(e.target.value)}
            placeholder="225001"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-area" className="block text-xs font-medium text-slate-700">
            Land Area
          </label>
          <input
            id="agri-create-area"
            type="number"
            step="0.0001"
            min="0.0001"
            value={areaValue}
            onChange={(e) => setAreaValue(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-unit" className="block text-xs font-medium text-slate-700">
            Measurement Unit (State-Scoped)
          </label>
          <select
            id="agri-create-unit"
            value={areaUnit}
            onChange={(e) => setAreaUnit(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            {units.length === 0 ? (
              <>
                <option value="acre">Acre</option>
                <option value="hectare">Hectare</option>
                <option value="sq_m">Square Metre</option>
              </>
            ) : (
              units.map((u) => (
                <option key={`${u.unit_code}-${u.state_code ?? "all"}`} value={u.unit_code}>
                  {u.display_name} ({u.unit_code})
                </option>
              ))
            )}
          </select>
        </div>

        <div>
          <label htmlFor="agri-create-rent" className="block text-xs font-medium text-slate-700">
            Expected Agricultural Rent (INR)
          </label>
          <input
            id="agri-create-rent"
            type="number"
            min="0"
            value={rentInr}
            onChange={(e) => setRentInr(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-period" className="block text-xs font-medium text-slate-700">
            Rent Period
          </label>
          <select
            id="agri-create-period"
            value={rentPeriod}
            onChange={(e) => setRentPeriod(e.target.value as RentPeriod)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="annual">Annual</option>
            <option value="seasonal">Seasonal</option>
            <option value="monthly">Monthly</option>
          </select>
        </div>

        <div>
          <label htmlFor="agri-create-minm" className="block text-xs font-medium text-slate-700">
            Min Lease Months
          </label>
          <input
            id="agri-create-minm"
            type="number"
            min="1"
            value={minMonths}
            onChange={(e) => setMinMonths(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-maxm" className="block text-xs font-medium text-slate-700">
            Max Lease Months
          </label>
          <input
            id="agri-create-maxm"
            type="number"
            min="1"
            value={maxMonths}
            onChange={(e) => setMaxMonths(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="agri-create-water" className="block text-xs font-medium text-slate-700">
            Water Availability
          </label>
          <select
            id="agri-create-water"
            value={waterAvail}
            onChange={(e) => setWaterAvail(e.target.value as WaterAvailability)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="abundant">Abundant</option>
            <option value="seasonal">Seasonal</option>
            <option value="limited">Limited</option>
            <option value="rainfed">Rainfed</option>
          </select>
        </div>

        <div>
          <label htmlFor="agri-create-soil" className="block text-xs font-medium text-slate-700">
            Soil Type (optional)
          </label>
          <input
            id="agri-create-soil"
            type="text"
            value={soilType}
            onChange={(e) => setSoilType(e.target.value)}
            placeholder="Alluvial Loam / Black Cotton"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div className="sm:col-span-2">
          <p className="text-xs font-medium text-slate-700">Irrigation Sources</p>
          <div className="mt-1.5 flex flex-wrap gap-3 text-xs">
            {IRRIGATION_OPTIONS.map((src) => (
              <label key={src} className="flex items-center gap-1.5 capitalize">
                <input
                  type="checkbox"
                  checked={irrigationSources.includes(src)}
                  onChange={() => toggleIrrigation(src)}
                />
                {src.replace("_", " ")}
              </label>
            ))}
          </div>
        </div>

        <div>
          <label htmlFor="agri-create-crops" className="block text-xs font-medium text-slate-700">
            Suitable Crops (comma-separated, optional)
          </label>
          <input
            id="agri-create-crops"
            type="text"
            value={suitableCropsText}
            onChange={(e) => setSuitableCropsText(e.target.value)}
            placeholder="Wheat, Paddy, Mustard"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          />
        </div>

        <div className="flex flex-col justify-end gap-2 text-xs">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={soilVerified}
              onChange={(e) => setSoilVerified(e.target.checked)}
            />
            Verified Soil Health Card report exists
          </label>
          {!editingId && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={publishNow}
                onChange={(e) => setPublishNow(e.target.checked)}
              />
              Publish listing immediately
            </label>
          )}
        </div>

        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            {busy
              ? "Saving..."
              : editingId
                ? "Update Agricultural Listing"
                : "Create Agricultural Listing"}
          </button>
        </div>
      </form>

      {listings.length > 0 && (
        <ul className="space-y-3">
          {listings.map((item) => (
            <li key={item.id} className="rounded-xl border border-slate-200 p-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-bold text-slate-900">{item.title}</p>
                  <p className="text-slate-600">
                    {item.locality_text}, {item.state_code} · {item.entered_area_value}{" "}
                    {item.entered_area_unit} · ₹{item.expected_rent_inr}/{item.rent_period} ·
                    Status: <span className="font-semibold">{item.status}</span> · Moderation:{" "}
                    <span className="font-semibold">{item.moderation_status}</span>
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => startEdit(item)}
                    className="rounded border border-slate-300 px-2.5 py-1 font-semibold text-slate-700"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => void togglePublish(item)}
                    className="rounded border border-kishaan-green px-2.5 py-1 font-semibold text-kishaan-green"
                  >
                    {item.status === "published" ? "Unpublish" : "Publish"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void deleteListing(item.id)}
                    className="rounded border border-red-300 px-2.5 py-1 font-semibold text-red-700"
                  >
                    Delete
                  </button>
                </div>
              </div>

              {vaultAssets.length > 0 && (
                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2">
                  <select
                    aria-label={`Attach photo to ${item.title}`}
                    value={attachAssetMap[item.id] ?? ""}
                    onChange={(e) =>
                      setAttachAssetMap((prev) => ({ ...prev, [item.id]: e.target.value }))
                    }
                    className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                  >
                    <option value="">Attach Vault Photo Asset...</option>
                    {vaultAssets
                      .filter((a) => a.category === "crop_farm_photo" || a.category === "general_attachment")
                      .map((a) => (
                        <option key={a.asset_id} value={a.asset_id}>
                          {a.original_filename} ({a.scan_status})
                        </option>
                      ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => void handleAttachPhoto(item.id)}
                    className="rounded bg-slate-800 px-2.5 py-1 text-xs font-semibold text-white"
                  >
                    Link Photo
                  </button>
                  <span className="text-slate-500">Attached media: {item.media.length}</span>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
