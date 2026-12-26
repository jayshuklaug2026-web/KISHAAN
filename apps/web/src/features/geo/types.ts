export interface GeoStateItem {
  state_code: string;
  lgd_code: number;
  entity_type: "state" | "union_territory";
  name_en: string;
  localized_names_json: Record<string, string>;
  source_reference: string;
}

export interface GeoDistrictItem {
  district_code: string;
  state_code: string;
  lgd_code: number;
  name_en: string;
  localized_names_json: Record<string, string>;
  agro_climatic_zone: string | null;
  source_reference: string;
}

export interface GeoSubdistrictItem {
  subdistrict_code: string;
  district_code: string;
  state_code: string;
  lgd_code: number;
  local_admin_term:
    | "tehsil"
    | "taluka"
    | "block"
    | "mandal"
    | "subdivision"
    | "circle"
    | "rev_circle"
    | "other";
  name_en: string;
  localized_names_json: Record<string, string>;
  source_reference: string;
}

export interface GeoVillageItem {
  village_code: string;
  subdistrict_code: string;
  district_code: string;
  state_code: string;
  lgd_code: number;
  locality_type: "village" | "town" | "ward" | "urban_locality";
  pincode: string | null;
  name_en: string;
  localized_names_json: Record<string, string>;
  source_reference: string;
}

export interface LandUnitItem {
  unit_code: string;
  display_name: string;
  state_code: string | null;
  district_code: string | null;
  sq_meters_factor: string;
  source_reference: string;
  notes: string | null;
}

export interface LandUnitConvertResponse {
  input_value: string;
  output_value: string;
  canonical_sq_meters: string;
  from_unit: LandUnitItem;
  to_unit: LandUnitItem;
}
