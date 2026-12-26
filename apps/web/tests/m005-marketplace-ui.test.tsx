import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgriMarketplacePanel } from "@/features/agri/AgriMarketplacePanel";
import { AuthPortal } from "@/features/auth/AuthPortal";
import { CommercialMarketplacePanel } from "@/features/commercial/CommercialMarketplacePanel";
import { authSession } from "@/lib/api-client";
import { AuthProvider } from "@/lib/auth-context";

const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

describe("M005 Marketplace, Registration, Compare & Commercial UI", () => {
  beforeEach(() => {
    mockPush.mockReset();
    authSession.clearSession("LOGOUT", { broadcast: false });
  });

  it("shows honest SMS OTP notice and completes email/password registration", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url === "/api/v1/auth/capabilities") {
        return new Response(
          JSON.stringify({
            otp_sms_available: false,
            otp_sms_notice:
              "Live SMS OTP delivery is unavailable until MSG91 & TRAI DLT KYC prerequisites are completed (DEP-05).",
            password_registration_enabled: true,
            password_login_enabled: true,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/auth/register") {
        const parsed = JSON.parse(String(init?.body ?? "{}"));
        expect(parsed.onboarding_role).toBe("landowner");
        return new Response(
          JSON.stringify({
            access_token: "reg-jwt-1",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-reg-1",
            roles: ["landowner"],
          }),
          { status: 201, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <AuthPortal initialReturnTo="/dashboard" initialMode="otp" />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText(/Honest SMS OTP Availability Notice/i)).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole("tab", { name: "Create Account" }));
      fireEvent.change(screen.getByLabelText("Full Name"), { target: { value: "Sita Devi" } });
      fireEvent.change(screen.getByLabelText("Email Address"), {
        target: { value: "sita@kishaan.in" },
      });
      fireEvent.change(screen.getByLabelText(/Password \(12–128 chars/i), {
        target: { value: "Kishaan@Strong2026!" },
      });
      fireEvent.change(screen.getByLabelText("Account Role"), {
        target: { value: "landowner" },
      });
      fireEvent.click(screen.getByRole("checkbox"));
      fireEvent.click(screen.getByRole("button", { name: "Create KISHAAN Account" }));

      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith("/dashboard");
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("renders honest empty state and supports agri compare & commercial filters without fake data", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/agricultural/listings/compare")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "agri-1",
                owner_user_id: "o1",
                marketplace_type: "agricultural",
                title: "Barabanki Wheat Plot",
                description: "Canal irrigated",
                status: "published",
                moderation_status: "approved",
                moderation_notes: null,
                verification_tier: "verified",
                state_code: "IN-UP",
                district_code: null,
                subdistrict_code: null,
                village_code: null,
                locality_text: "Barabanki",
                pincode: "225001",
                latitude: null,
                longitude: null,
                entered_area_value: "2",
                entered_area_unit: "pucca_bigha",
                canonical_area_sqm: "5058.5705",
                expected_rent_inr: "60000",
                rent_period: "annual",
                lease_duration_min_months: 12,
                lease_duration_max_months: 36,
                water_availability: "abundant",
                irrigation_sources: ["canal"],
                water_notes: null,
                soil_type: "Alluvial",
                soil_verified: true,
                soil_ph: "7.0",
                soil_notes: null,
                suitable_crops: ["Wheat"],
                soil_health_card_asset_id: null,
                media: [],
                published_at: "2026-12-26T00:00:00Z",
                created_at: "2026-12-26T00:00:00Z",
                updated_at: "2026-12-26T00:00:00Z",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/agricultural/listings")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "agri-1",
                owner_user_id: "o1",
                marketplace_type: "agricultural",
                title: "Barabanki Wheat Plot",
                description: "Canal irrigated",
                status: "published",
                moderation_status: "approved",
                moderation_notes: null,
                verification_tier: "verified",
                state_code: "IN-UP",
                district_code: null,
                subdistrict_code: null,
                village_code: null,
                locality_text: "Barabanki",
                pincode: "225001",
                latitude: null,
                longitude: null,
                entered_area_value: "2",
                entered_area_unit: "pucca_bigha",
                canonical_area_sqm: "5058.5705",
                expected_rent_inr: "60000",
                rent_period: "annual",
                lease_duration_min_months: 12,
                lease_duration_max_months: 36,
                water_availability: "abundant",
                irrigation_sources: ["canal"],
                water_notes: null,
                soil_type: "Alluvial",
                soil_verified: true,
                soil_ph: "7.0",
                soil_notes: null,
                suitable_crops: ["Wheat"],
                soil_health_card_asset_id: null,
                media: [],
                published_at: "2026-12-26T00:00:00Z",
                created_at: "2026-12-26T00:00:00Z",
                updated_at: "2026-12-26T00:00:00Z",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/commercial/listings")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <AgriMarketplacePanel selectedStateCode="" selectedDistrictCode="" />
          <CommercialMarketplacePanel selectedStateCode="" selectedDistrictCode="" />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("Barabanki Wheat Plot")).toBeInTheDocument();
        expect(
          screen.getByText(/No published commercial or industrial listings match your filters yet/i),
        ).toBeInTheDocument();
      });

      fireEvent.click(screen.getByLabelText("Compare"));
      fireEvent.click(screen.getByRole("button", { name: /Compare Selected \(1\/4\)/i }));

      await waitFor(() => {
        expect(
          screen.getByText("Side-by-Side Agricultural Land Comparison"),
        ).toBeInTheDocument();
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
