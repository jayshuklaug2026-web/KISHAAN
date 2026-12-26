"use client";

import { useEffect, useState } from "react";

import type {
  GeoDistrictItem,
  GeoStateItem,
  GeoSubdistrictItem,
  GeoVillageItem,
} from "@/features/geo/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

export interface SelectedLocation {
  state_code: string;
  district_code: string;
  subdistrict_code: string;
  village_code: string;
}

export function PanIndiaLocationPicker({
  onChange,
}: {
  onChange?: (selection: SelectedLocation) => void;
}) {
  const [states, setStates] = useState<GeoStateItem[]>([]);
  const [districts, setDistricts] = useState<GeoDistrictItem[]>([]);
  const [subdistricts, setSubdistricts] = useState<GeoSubdistrictItem[]>([]);
  const [villages, setVillages] = useState<GeoVillageItem[]>([]);

  const [stateCode, setStateCode] = useState("");
  const [districtCode, setDistrictCode] = useState("");
  const [subdistrictCode, setSubdistrictCode] = useState("");
  const [villageCode, setVillageCode] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiFetch<{ items: GeoStateItem[] }>("/api/v1/geo/states", {
      credentials: "omit",
      skipAuth: true,
    })
      .then((res) => {
        if (active) setStates(res.items);
      })
      .catch((err: unknown) => {
        if (active) {
          setError(
            err instanceof ApiProblemError
              ? err.problem.detail
              : "Unable to load Indian States & Union Territories.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    onChange?.({
      state_code: stateCode,
      district_code: districtCode,
      subdistrict_code: subdistrictCode,
      village_code: villageCode,
    });
  }, [stateCode, districtCode, subdistrictCode, villageCode, onChange]);

  async function handleStateChange(nextState: string) {
    setStateCode(nextState);
    setDistrictCode("");
    setSubdistrictCode("");
    setVillageCode("");
    setDistricts([]);
    setSubdistricts([]);
    setVillages([]);
    setError(null);
    if (!nextState) return;
    try {
      const res = await apiFetch<{ items: GeoDistrictItem[] }>(
        `/api/v1/geo/states/${encodeURIComponent(nextState)}/districts`,
        { credentials: "omit", skipAuth: true },
      );
      setDistricts(res.items);
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to load districts.");
    }
  }

  async function handleDistrictChange(nextDistrict: string) {
    setDistrictCode(nextDistrict);
    setSubdistrictCode("");
    setVillageCode("");
    setSubdistricts([]);
    setVillages([]);
    setError(null);
    if (!nextDistrict) return;
    try {
      const res = await apiFetch<{ items: GeoSubdistrictItem[] }>(
        `/api/v1/geo/districts/${encodeURIComponent(nextDistrict)}/subdistricts?limit=100`,
        { credentials: "omit", skipAuth: true },
      );
      setSubdistricts(res.items);
    } catch (err: unknown) {
      setError(
        err instanceof ApiProblemError ? err.problem.detail : "Failed to load subdistricts.",
      );
    }
  }

  async function handleSubdistrictChange(nextSubdistrict: string) {
    setSubdistrictCode(nextSubdistrict);
    setVillageCode("");
    setVillages([]);
    setError(null);
    if (!nextSubdistrict) return;
    try {
      const res = await apiFetch<{ items: GeoVillageItem[] }>(
        `/api/v1/geo/subdistricts/${encodeURIComponent(nextSubdistrict)}/villages?limit=100`,
        { credentials: "omit", skipAuth: true },
      );
      setVillages(res.items);
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to load villages.");
    }
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="text-base font-semibold text-slate-900">
        Pan-India LGD Jurisdiction Selector (28 States + 8 UTs)
      </h2>
      {error && (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {error}
        </p>
      )}
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="geo-state" className="block text-xs font-medium text-slate-700">
            State / Union Territory ({states.length})
          </label>
          <select
            id="geo-state"
            value={stateCode}
            onChange={(e) => void handleStateChange(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All India (Select State/UT)</option>
            {states.map((s) => (
              <option key={s.state_code} value={s.state_code}>
                {s.name_en} ({s.state_code})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="geo-district" className="block text-xs font-medium text-slate-700">
            District
          </label>
          <select
            id="geo-district"
            value={districtCode}
            disabled={!stateCode}
            onChange={(e) => void handleDistrictChange(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-50"
          >
            <option value="">
              {stateCode ? `Select District (${districts.length})` : "Select a State first"}
            </option>
            {districts.map((d) => (
              <option key={d.district_code} value={d.district_code}>
                {d.name_en}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="geo-subdistrict" className="block text-xs font-medium text-slate-700">
            Sub-District (Tehsil / Taluka / Block / Mandal)
          </label>
          <select
            id="geo-subdistrict"
            value={subdistrictCode}
            disabled={!districtCode}
            onChange={(e) => void handleSubdistrictChange(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-50"
          >
            <option value="">
              {districtCode
                ? `Select Sub-District (${subdistricts.length})`
                : "Select a District first"}
            </option>
            {subdistricts.map((sd) => (
              <option key={sd.subdistrict_code} value={sd.subdistrict_code}>
                {sd.name_en} [{sd.local_admin_term}]
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="geo-village" className="block text-xs font-medium text-slate-700">
            Village / Town / Urban Locality
          </label>
          <select
            id="geo-village"
            value={villageCode}
            disabled={!subdistrictCode}
            onChange={(e) => setVillageCode(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-50"
          >
            <option value="">
              {subdistrictCode
                ? `Select Locality (${villages.length})`
                : "Select a Sub-District first"}
            </option>
            {villages.map((v) => (
              <option key={v.village_code} value={v.village_code}>
                {v.name_en} ({v.locality_type}
                {v.pincode ? `, PIN ${v.pincode}` : ""})
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
}
