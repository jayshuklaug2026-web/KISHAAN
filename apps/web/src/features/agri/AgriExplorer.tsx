"use client";

import { useEffect, useState } from "react";

import { AgriMarketplacePanel } from "@/features/agri/AgriMarketplacePanel";
import { LandUnitConverterWidget } from "@/features/geo/LandUnitConverterWidget";
import {
  PanIndiaLocationPicker,
  type SelectedLocation,
} from "@/features/geo/PanIndiaLocationPicker";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

type DataStatus = "available" | "stale" | "unavailable";

interface MandiPriceSnapshotItem {
  id: string;
  mandi_id: string;
  market_name: string;
  state_code: string;
  district_code: string;
  commodity_raw_name: string;
  variety?: string | null;
  arrival_date: string;
  min_price_inr_quintal: string | number;
  modal_price_inr_quintal: string | number;
  max_price_inr_quintal: string | number;
  data_source: string;
  source_reference: string;
}

interface WeatherObservationItem {
  id: string;
  state_code: string;
  district_code: string;
  forecast_date: string;
  provider: string;
  temp_min_c?: string | number | null;
  temp_max_c?: string | number | null;
  rainfall_mm?: string | number | null;
  humidity_pct?: string | number | null;
  source_reference: string;
  observed_at: string;
  valid_until: string;
}

interface AgriSchemeItem {
  id: string;
  scheme_code: string;
  scope: string;
  state_code?: string | null;
  title_en: string;
  localized_titles_json: Record<string, string>;
  summary_en: string;
  benefit_category: string;
  official_portal_url: string;
}

interface AgriFeedState<TItem> {
  dataStatus: DataStatus;
  message: string;
  disclaimer?: string;
  items: TItem[];
}

interface FeedEnvelope<TItem> {
  data_status: DataStatus;
  message: string;
  disclaimer?: string;
  items: TItem[];
}

function sanitizeHttpsPortalUrl(rawUrl: string): string | null {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

function pickLocalizedTitle(titles: Record<string, string>): string | null {
  const preferredKeys = ["ur", "ks", "sd", "hi", "mr", "pa", "ta", "te", "kn", "bn", "gu"];
  for (const code of preferredKeys) {
    if (titles[code]) return titles[code];
  }
  const firstOther = Object.entries(titles).find(([key, val]) => key !== "en" && val.trim().length > 0);
  return firstOther ? firstOther[1] : null;
}

export function AgriExplorer() {
  const [location, setLocation] = useState<SelectedLocation>({
    state_code: "",
    district_code: "",
    subdistrict_code: "",
    village_code: "",
  });
  const [mandiFeed, setMandiFeed] = useState<AgriFeedState<MandiPriceSnapshotItem>>({
    dataStatus: "unavailable",
    message:
      "Official live eNAM/Agmarknet mandi price feeds have not been ingested yet. Zero synthetic prices are displayed.",
    items: [],
  });
  const [weatherFeed, setWeatherFeed] = useState<AgriFeedState<WeatherObservationItem>>({
    dataStatus: "unavailable",
    message:
      "Select a State & District to check official IMD meteorological availability. Zero synthetic forecasts are displayed.",
    items: [],
  });
  const [schemeFeed, setSchemeFeed] = useState<AgriFeedState<AgriSchemeItem>>({
    dataStatus: "unavailable",
    message:
      "Checking verified Central & State agricultural welfare scheme availability...",
    items: [],
  });
  const [feedError, setFeedError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function loadReferenceFeeds() {
      setFeedError(null);
      const stateQs = location.state_code
        ? `?state_code=${encodeURIComponent(location.state_code)}`
        : "";
      try {
        const [prices, schemes] = await Promise.all([
          apiFetch<FeedEnvelope<MandiPriceSnapshotItem>>(
            `/api/v1/agricultural/mandis/prices${
              location.state_code
                ? `?state_code=${encodeURIComponent(location.state_code)}${
                    location.district_code
                      ? `&district_code=${encodeURIComponent(location.district_code)}`
                      : ""
                  }`
                : ""
            }`,
            { credentials: "omit", skipAuth: true },
          ),
          apiFetch<FeedEnvelope<AgriSchemeItem>>(`/api/v1/agricultural/schemes${stateQs}`, {
            credentials: "omit",
            skipAuth: true,
          }),
        ]);
        if (!active) return;
        setMandiFeed({
          dataStatus: prices.data_status,
          message: prices.message,
          items: Array.isArray(prices.items) ? prices.items : [],
        });
        setSchemeFeed({
          dataStatus: schemes.data_status,
          message: schemes.message,
          disclaimer: schemes.disclaimer,
          items: Array.isArray(schemes.items) ? schemes.items : [],
        });

        if (location.state_code && location.district_code) {
          const weather = await apiFetch<FeedEnvelope<WeatherObservationItem>>(
            `/api/v1/agricultural/weather?state_code=${encodeURIComponent(
              location.state_code,
            )}&district_code=${encodeURIComponent(location.district_code)}`,
            { credentials: "omit", skipAuth: true },
          );
          if (!active) return;
          setWeatherFeed({
            dataStatus: weather.data_status,
            message: weather.message,
            items: Array.isArray(weather.items) ? weather.items : [],
          });
        } else {
          setWeatherFeed({
            dataStatus: "unavailable",
            message:
              "Select a State and District to query official IMD meteorological availability.",
            items: [],
          });
        }
      } catch (err: unknown) {
        if (!active) return;
        setMandiFeed({
          dataStatus: "unavailable",
          message: "Unable to load mandi price feed.",
          items: [],
        });
        setWeatherFeed({
          dataStatus: "unavailable",
          message: "Unable to load weather observation feed.",
          items: [],
        });
        setSchemeFeed({
          dataStatus: "unavailable",
          message: "Unable to load agricultural scheme feed.",
          items: [],
        });
        setFeedError(
          err instanceof ApiProblemError
            ? err.problem.detail
            : "Agricultural reference endpoints are currently unavailable.",
        );
      }
    }
    void loadReferenceFeeds();
    return () => {
      active = false;
    };
  }, [location.state_code, location.district_code]);

  function badgeClass(status: DataStatus): string {
    if (status === "available") return "bg-emerald-100 text-emerald-900";
    if (status === "stale") return "bg-orange-100 text-orange-900";
    return "bg-amber-100 text-amber-900";
  }

  return (
    <div className="space-y-6">
      <PanIndiaLocationPicker onChange={setLocation} />
      <AgriMarketplacePanel
        selectedStateCode={location.state_code}
        selectedDistrictCode={location.district_code}
      />
      <LandUnitConverterWidget
        stateCode={location.state_code}
        districtCode={location.district_code}
      />

      <section className="rounded-xl border border-amber-200 bg-amber-50/70 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">
            Agricultural Reference Feeds (Crops, Mandi Prices, Weather &amp; Schemes)
          </h2>
          <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
            Scope: {location.state_code ? location.state_code : "Pan-India"}
          </span>
        </div>

        {feedError && (
          <p role="alert" className="mt-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {feedError}
          </p>
        )}

        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-amber-200/80 bg-white p-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold text-slate-900">eNAM / Agmarknet Mandis</p>
              <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${badgeClass(mandiFeed.dataStatus)}`}>
                data_status: {mandiFeed.dataStatus}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-slate-700">{mandiFeed.message}</p>
            {mandiFeed.dataStatus !== "unavailable" && mandiFeed.items.length === 0 && (
              <p className="mt-1 text-[11px] text-slate-500">0 matching price snapshots in window.</p>
            )}
            {mandiFeed.items.length > 0 && (
              <ul className="mt-2 space-y-2 border-t border-slate-100 pt-2">
                {mandiFeed.items.slice(0, 5).map((item) => (
                  <li key={item.id} className="rounded border border-slate-100 bg-slate-50/70 p-2 text-[11px] text-slate-700">
                    <p className="font-semibold text-slate-900">
                      {item.commodity_raw_name}
                      {item.variety ? ` (${item.variety})` : ""} — {item.market_name}
                    </p>
                    <p className="mt-0.5">
                      Modal: ₹{String(item.modal_price_inr_quintal)}/qtl (Min ₹
                      {String(item.min_price_inr_quintal)} – Max ₹
                      {String(item.max_price_inr_quintal)}) · {item.arrival_date}
                    </p>
                    <p className="mt-0.5 text-[10px] text-slate-500">
                      Source: {item.data_source} ({item.source_reference})
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-lg border border-amber-200/80 bg-white p-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold text-slate-900">IMD Weather Observations</p>
              <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${badgeClass(weatherFeed.dataStatus)}`}>
                data_status: {weatherFeed.dataStatus}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-slate-700">{weatherFeed.message}</p>
            {weatherFeed.items.length > 0 && (
              <ul className="mt-2 space-y-2 border-t border-slate-100 pt-2">
                {weatherFeed.items.slice(0, 5).map((obs) => (
                  <li key={obs.id} className="rounded border border-slate-100 bg-slate-50/70 p-2 text-[11px] text-slate-700">
                    <p className="font-semibold text-slate-900">
                      {obs.forecast_date} · {obs.provider}
                    </p>
                    <p className="mt-0.5">
                      Temp: {obs.temp_min_c ?? "—"}°C – {obs.temp_max_c ?? "—"}°C · Rain:{" "}
                      {obs.rainfall_mm ?? "—"} mm
                    </p>
                    <p className="mt-0.5 text-[10px] text-slate-500">
                      Source: {obs.source_reference} · Valid until {obs.valid_until}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-lg border border-amber-200/80 bg-white p-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold text-slate-900">Government Welfare Schemes</p>
              <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${badgeClass(schemeFeed.dataStatus)}`}>
                data_status: {schemeFeed.dataStatus}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-slate-700">{schemeFeed.message}</p>
            {schemeFeed.disclaimer && (
              <p className="mt-1 text-[10px] text-slate-500">{schemeFeed.disclaimer}</p>
            )}
            {schemeFeed.items.length > 0 && (
              <ul className="mt-2 space-y-2 border-t border-slate-100 pt-2">
                {schemeFeed.items.slice(0, 5).map((scheme) => {
                  const safeUrl = sanitizeHttpsPortalUrl(scheme.official_portal_url);
                  const localizedTitle = pickLocalizedTitle(scheme.localized_titles_json);
                  return (
                    <li key={scheme.id} className="rounded border border-slate-100 bg-slate-50/70 p-2 text-[11px] text-slate-700">
                      <p className="font-semibold text-slate-900">
                        {scheme.title_en} ({scheme.scheme_code})
                      </p>
                      {localizedTitle && (
                        <p dir="auto" className="mt-0.5 text-[11px] text-slate-700">
                          {localizedTitle}
                        </p>
                      )}
                      <p className="mt-0.5 text-[10px] text-slate-600">{scheme.summary_en}</p>
                      <p className="mt-1 text-[10px] text-slate-500">
                        {scheme.benefit_category} · {scheme.scope}
                        {safeUrl && (
                          <>
                            {" "}
                            ·{" "}
                            <a
                              href={safeUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-medium text-kishaan-green underline"
                            >
                              Official Portal ({new URL(safeUrl).hostname})
                            </a>
                          </>
                        )}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
