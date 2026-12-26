"use client";

import { useEffect, useState } from "react";

import type { LandUnitConvertResponse, LandUnitItem } from "@/features/geo/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

export function LandUnitConverterWidget({
  stateCode = "",
  districtCode = "",
}: {
  stateCode?: string;
  districtCode?: string;
}) {
  const [units, setUnits] = useState<LandUnitItem[]>([]);
  const [valueInput, setValueInput] = useState("1");
  const [fromUnit, setFromUnit] = useState("acre");
  const [toUnit, setToUnit] = useState("sq_ft");
  const [result, setResult] = useState<LandUnitConvertResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams();
    if (stateCode) params.set("state_code", stateCode);
    if (stateCode && districtCode) params.set("district_code", districtCode);
    const qs = params.toString() ? `?${params.toString()}` : "";

    apiFetch<{ items: LandUnitItem[] }>(`/api/v1/land-units${qs}`, {
      credentials: "omit",
      skipAuth: true,
    })
      .then((res) => {
        if (!active) return;
        setUnits(res.items);
      })
      .catch(() => {
        // Conversion submit surfaces exact RFC 9457 error cleanly
      });

    return () => {
      active = false;
    };
  }, [stateCode, districtCode]);

  async function handleConvert(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const payload = {
        value: valueInput.trim(),
        from_unit: fromUnit.trim(),
        to_unit: toUnit.trim(),
        ...(stateCode ? { state_code: stateCode } : {}),
        ...(stateCode && districtCode ? { district_code: districtCode } : {}),
        precision: 6,
      };
      const converted = await apiFetch<LandUnitConvertResponse>(
        "/api/v1/land-units/convert",
        {
          method: "POST",
          credentials: "omit",
          skipAuth: true,
          body: JSON.stringify(payload),
        },
      );
      setResult(converted);
    } catch (err: unknown) {
      setResult(null);
      setError(
        err instanceof ApiProblemError
          ? err.problem.detail
          : "Land unit conversion failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="text-base font-semibold text-slate-900">
        Exact Regional Land Unit Converter
      </h2>
      <p className="mt-1 text-xs text-slate-600">
        Uses statutory SI/revenue multipliers. Regional units like Bigha require matching
        state/district scope and never guess pan-India defaults.
      </p>

      <form onSubmit={(e) => void handleConvert(e)} className="mt-4 grid gap-4 sm:grid-cols-4">
        <div>
          <label htmlFor="conv-value" className="block text-xs font-medium text-slate-700">
            Area Value
          </label>
          <input
            id="conv-value"
            type="text"
            value={valueInput}
            onChange={(e) => setValueInput(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label htmlFor="conv-from" className="block text-xs font-medium text-slate-700">
            From Unit
          </label>
          <select
            id="conv-from"
            value={fromUnit}
            onChange={(e) => setFromUnit(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            {units.length === 0 ? (
              <>
                <option value="acre">Acre</option>
                <option value="hectare">Hectare</option>
                <option value="sq_ft">Square Foot</option>
              </>
            ) : (
              units.map((u) => (
                <option key={`from-${u.unit_code}-${u.state_code ?? "all"}`} value={u.unit_code}>
                  {u.display_name} ({u.unit_code})
                </option>
              ))
            )}
          </select>
        </div>

        <div>
          <label htmlFor="conv-to" className="block text-xs font-medium text-slate-700">
            To Unit
          </label>
          <select
            id="conv-to"
            value={toUnit}
            onChange={(e) => setToUnit(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            {units.length === 0 ? (
              <>
                <option value="sq_ft">Square Foot</option>
                <option value="acre">Acre</option>
                <option value="hectare">Hectare</option>
              </>
            ) : (
              units.map((u) => (
                <option key={`to-${u.unit_code}-${u.state_code ?? "all"}`} value={u.unit_code}>
                  {u.display_name} ({u.unit_code})
                </option>
              ))
            )}
          </select>
        </div>

        <div className="flex items-end">
          <button
            type="submit"
            disabled={busy}
            className="w-full rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
          >
            {busy ? "Converting..." : "Convert"}
          </button>
        </div>
      </form>

      <div aria-live="polite" className="mt-4">
        {error && (
          <div
            role="alert"
            className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
          >
            {error}
          </div>
        )}
        {result && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-950">
            <p className="font-semibold">
              {result.input_value} {result.from_unit.display_name} = {result.output_value}{" "}
              {result.to_unit.display_name}
            </p>
            <p className="mt-1 text-xs text-emerald-800">
              Canonical SI: {result.canonical_sq_meters} sq m · Source:{" "}
              {result.from_unit.source_reference}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
