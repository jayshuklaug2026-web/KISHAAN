export type RentPeriod = "monthly" | "seasonal" | "annual";
export type ListingStatus = "draft" | "published" | "paused" | "archived";
export type ModerationStatus = "pending_review" | "approved" | "flagged" | "rejected";
export type VerificationTier = "self_declared" | "document_submitted" | "verified";
export type WaterAvailability = "abundant" | "seasonal" | "limited" | "rainfed";
export type CommercialCategory =
  | "warehouse"
  | "dark_store"
  | "retail_outlet"
  | "industrial_plot"
  | "factory_premises"
  | "logistics_facility"
  | "cold_storage";
export type ZoningCluStatus =
  | "industrial"
  | "commercial"
  | "logistics"
  | "mixed_use"
  | "pending_clu";

export interface PropertyMediaItem {
  id: string;
  asset_id: string;
  media_role: "photo" | "soil_card" | "land_document" | "commercial_doc";
  sort_order: number;
  upload_status: string;
  verification_status: string;
  scan_status: string;
  visibility: string;
  metadata_stripped: boolean;
  public_viewable: boolean;
  created_at: string;
}

export interface AgriListing {
  id: string;
  owner_user_id: string;
  marketplace_type: "agricultural";
  title: string;
  description: string;
  status: ListingStatus;
  moderation_status: ModerationStatus;
  moderation_notes: string | null;
  verification_tier: VerificationTier;
  state_code: string;
  district_code: string | null;
  subdistrict_code: string | null;
  village_code: string | null;
  locality_text: string;
  pincode: string | null;
  latitude: string | number | null;
  longitude: string | number | null;
  entered_area_value: string;
  entered_area_unit: string;
  canonical_area_sqm: string;
  expected_rent_inr: string;
  rent_period: RentPeriod;
  lease_duration_min_months: number;
  lease_duration_max_months: number;
  water_availability: WaterAvailability;
  irrigation_sources: string[];
  water_notes: string | null;
  soil_type: string | null;
  soil_verified: boolean;
  soil_ph: string | null;
  soil_notes: string | null;
  suitable_crops: string[];
  soil_health_card_asset_id: string | null;
  media: PropertyMediaItem[];
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CommercialListing {
  id: string;
  owner_user_id: string;
  marketplace_type: "commercial";
  title: string;
  description: string;
  status: ListingStatus;
  moderation_status: ModerationStatus;
  moderation_notes: string | null;
  verification_tier: VerificationTier;
  commercial_category: CommercialCategory;
  state_code: string;
  district_code: string | null;
  subdistrict_code: string | null;
  village_code: string | null;
  locality_text: string;
  pincode: string | null;
  entered_area_value: string;
  entered_area_unit: string;
  canonical_area_sqm: string;
  expected_rent_inr: string;
  rent_period: RentPeriod;
  lease_duration_min_months: number;
  lease_duration_max_months: number;
  built_up_area_sqm: string | null;
  clear_height_m: string | null;
  floor_load_ton_sqm: string | null;
  dock_count: number | null;
  power_load_kva: string | null;
  zoning_clu_status: ZoningCluStatus;
  road_access_width_m: string | null;
  highway_proximity_km: string | null;
  compliance_notes: string | null;
  media: PropertyMediaItem[];
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EnquiryItem {
  id: string;
  property_id: string;
  property_title: string;
  marketplace_type: "agricultural" | "commercial";
  state_code: string;
  locality_text: string;
  requester_user_id: string;
  owner_user_id: string;
  status: "submitted" | "viewed" | "responded" | "shortlisted" | "declined" | "withdrawn";
  message: string;
  proposed_rent_inr: string | null;
  proposed_duration_months: number | null;
  owner_response: string | null;
  responded_at: string | null;
  created_at: string;
  updated_at: string;
  legal_disclaimer: string;
}

export interface SavedPropertyItem {
  property_id: string;
  marketplace_type: "agricultural" | "commercial";
  title: string;
  status: ListingStatus;
  moderation_status: ModerationStatus;
  verification_tier: VerificationTier;
  state_code: string;
  district_code: string | null;
  locality_text: string;
  entered_area_value: string;
  entered_area_unit: string;
  canonical_area_sqm: string;
  expected_rent_inr: string;
  rent_period: RentPeriod;
  lease_duration_min_months: number;
  lease_duration_max_months: number;
  saved_at: string;
}

export interface NotificationItem {
  id: string;
  notification_type:
    | "enquiry_received"
    | "enquiry_updated"
    | "listing_moderated"
    | "verification_updated"
    | "system";
  title: string;
  body: string;
  entity_type: string | null;
  entity_id: string | null;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export function formatSqmToHectares(sqmStr: string): string {
  const num = Number(sqmStr);
  if (!Number.isFinite(num) || num <= 0) return "—";
  return `${(num / 10000).toFixed(2)} ha (${(num / 4046.8564224).toFixed(2)} ac)`;
}

export function tierBadgeLabel(tier: VerificationTier): { text: string; classes: string } {
  switch (tier) {
    case "verified":
      return { text: "Verified", classes: "bg-emerald-100 text-emerald-900" };
    case "document_submitted":
      return { text: "Docs Submitted", classes: "bg-blue-100 text-blue-900" };
    default:
      return { text: "Self-Declared", classes: "bg-slate-100 text-slate-700" };
  }
}
