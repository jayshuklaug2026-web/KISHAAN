import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminConsole } from "@/features/admin/AdminConsole";
import { validateAdminReasonClient } from "@/features/admin/pii-guard";
import { AgriExplorer } from "@/features/agri/AgriExplorer";
import { AuthPortal } from "@/features/auth/AuthPortal";
import { sanitizeReturnTo } from "@/features/auth/redirect";
import { DocumentsVault } from "@/features/dashboard/DocumentsVault";
import { ProfileWorkspace } from "@/features/dashboard/ProfileWorkspace";
import { LandUnitConverterWidget } from "@/features/geo/LandUnitConverterWidget";
import { PanIndiaLocationPicker } from "@/features/geo/PanIndiaLocationPicker";
import { authSession } from "@/lib/api-client";
import { AuthProvider } from "@/lib/auth-context";
import { ALLOWED_LANGUAGE_OPTIONS, resolveMessages } from "@/lib/i18n";

const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

describe("Stage 3D-4 Frontend Auth, Onboarding, Geo, Agri, Vault & Admin UI", () => {
  beforeEach(() => {
    mockPush.mockReset();
    authSession.clearSession("LOGOUT", { broadcast: false });
    window.localStorage.clear();
  });

  it("validates returnTo paths and prevents open redirects", () => {
    expect(sanitizeReturnTo("/dashboard/profile")).toBe("/dashboard/profile");
    expect(sanitizeReturnTo("//evil.example")).toBe("/dashboard");
    expect(sanitizeReturnTo("https://evil.example/phish")).toBe("/dashboard");
    expect(sanitizeReturnTo("/\\evil")).toBe("/dashboard");
    expect(sanitizeReturnTo("/admin@evil.com")).toBe("/dashboard");
  });

  it("supports all 23 scheduled language codes with clean English fallback", () => {
    expect(ALLOWED_LANGUAGE_OPTIONS).toHaveLength(23);
    expect(resolveMessages("hi").locale).toBe("hi");
    expect(resolveMessages("mr").locale).toBe("en");
    expect(resolveMessages("mr").isFallbackCatalog).toBe(true);
  });

  it("enforces +91 OTP validation, password login, loading state, error handling, and logout", async () => {
    const originalFetch = globalThis.fetch;
    const seenRequests: Array<{ url: string; headers: Headers; body: string }> = [];

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      const body = typeof init?.body === "string" ? init.body : "";
      seenRequests.push({ url, headers, body });

      if (url === "/api/v1/auth/otp/request") {
        if (body.includes("+919876543211")) {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/too-many-requests",
              title: "Too Many Requests",
              status: 429,
              detail: "OTP cooldown active.",
              instance: url,
            }),
            {
              status: 429,
              headers: {
                "content-type": "application/problem+json",
                "Retry-After": "45",
              },
            },
          );
        }
        return new Response(
          JSON.stringify({
            message: "If eligible, OTP dispatch initiated.",
          }),
          { status: 202, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/auth/otp/verify") {
        return new Response(
          JSON.stringify({
            access_token: "mem-only-token",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-uuid-1",
            roles: ["farmer"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/auth/login") {
        return new Response(
          JSON.stringify({
            access_token: "pw-jwt-token",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-pw-1",
            roles: ["landowner"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/auth/logout") {
        return new Response(null, { status: 204 });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <AuthPortal initialReturnTo="/dashboard/profile" />
        </AuthProvider>,
      );

      // 429 Retry-After handling
      fireEvent.change(screen.getByLabelText("Indian Mobile Number (+91)"), {
        target: { value: "+919876543211" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Send Verification OTP" }));
      await waitFor(() => {
        expect(screen.getByText("OTP cooldown active.")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Resend OTP in \d+s/i })).toBeDisabled();
      });

      // Switch to Password Login tab cleanly
      fireEvent.click(screen.getByRole("tab", { name: "Password Login" }));
      fireEvent.change(screen.getByLabelText("Email or +91 Mobile Number"), {
        target: { value: "owner@kishaan.in" },
      });
      fireEvent.change(screen.getByLabelText("Password"), {
        target: { value: "StrongPassphrase!2026" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Sign In with Password" }));

      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith("/dashboard/profile");
        expect(screen.getByText(/Active KISHAAN Session/i)).toBeInTheDocument();
      });
      expect(window.localStorage.getItem("kishaan_session_hint")).toBe("1");

      // Sign out clears in-memory JWT & storage hint
      fireEvent.click(screen.getByRole("button", { name: "Sign Out" }));
      await waitFor(() => {
        expect(screen.getByText(/Signed out cleanly across tabs/i)).toBeInTheDocument();
      });
      expect(authSession.getAccessToken()).toBeNull();
      expect(window.localStorage.getItem("kishaan_session_hint")).toBeNull();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("renders Pan-India Geo + Converter and truthful Agricultural Reference unavailable state", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url === "/api/v1/geo/states") {
        return new Response(
          JSON.stringify({
            items: [
              {
                state_code: "IN-MH",
                lgd_code: 27,
                entity_type: "state",
                name_en: "Maharashtra",
                localized_names_json: { en: "Maharashtra", mr: "महाराष्ट्र" },
                source_reference: "LGD",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/geo/states/IN-MH/districts") {
        return new Response(
          JSON.stringify({
            state_code: "IN-MH",
            items: [
              {
                district_code: "IN-LGD-D-490",
                state_code: "IN-MH",
                lgd_code: 490,
                name_en: "Pune",
                localized_names_json: { en: "Pune" },
                agro_climatic_zone: null,
                source_reference: "LGD",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/land-units") && init?.method !== "POST") {
        return new Response(
          JSON.stringify({
            items: [
              {
                unit_code: "bigha",
                display_name: "Bigha",
                state_code: null,
                district_code: null,
                sq_meters_factor: "1",
                source_reference: "Revenue",
                notes: null,
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/land-units/convert") {
        return new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/unsupported-land-unit",
            title: "Unsupported Land Measurement Unit",
            status: 422,
            detail: "Unit 'bigha' requires state_code scope.",
            instance: url,
          }),
          { status: 422, headers: { "content-type": "application/problem+json" } },
        );
      }
      if (url.startsWith("/api/v1/agricultural/")) {
        return new Response(
          JSON.stringify({
            data_status: "unavailable",
            message: "No verified records ingested yet; zero synthetic data generated.",
            items: [],
            total: 0,
            limit: 50,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <>
          <PanIndiaLocationPicker />
          <LandUnitConverterWidget />
          <AgriExplorer />
        </>,
      );

      await waitFor(() => {
        expect(screen.getAllByRole("option", { name: "Maharashtra (IN-MH)" }).length).toBeGreaterThan(0);
      });

      fireEvent.change(screen.getAllByLabelText(/State \/ Union Territory/i)[0]!, {
        target: { value: "IN-MH" },
      });
      await waitFor(() => {
        expect(screen.getAllByRole("option", { name: "Pune" }).length).toBeGreaterThan(0);
      });

      fireEvent.change(screen.getAllByLabelText("From Unit")[0]!, { target: { value: "bigha" } });
      fireEvent.click(screen.getAllByRole("button", { name: "Convert" })[0]!);

      await waitFor(() => {
        expect(screen.getByText("Unit 'bigha' requires state_code scope.")).toBeInTheDocument();
        expect(screen.getAllByText(/data_status: unavailable/i).length).toBe(3);
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("3D4-F01: automatically loads audit logs on cookie-restored admin mount without duplicate calls or 403 leaks", async () => {
    expect(validateAdminReasonClient("Contact admin@kishaan.in")).toContain("Direct PII");
    expect(validateAdminReasonClient("Call 9876543210 now")).toContain("Direct PII");

    const originalFetch = globalThis.fetch;
    let auditCallCount = 0;

    // Scenario A: Clean unauthenticated mount (auth.roles starts []) -> cookie refresh returns ["admin"]
    // Must load /api/v1/admin/audit-logs automatically ONCE without clicking Refresh Logs.
    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        await new Promise((r) => setTimeout(r, 15));
        return new Response(
          JSON.stringify({
            access_token: "restored-admin-jwt",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-admin-1",
            roles: ["admin"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        auditCallCount += 1;
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "audit-1",
                actor_user_id: "usr-admin-1",
                action: "role_grant",
                target_entity: "user",
                target_id: "11111111-1111-1111-1111-111111111111",
                reason: "Verified enterprise buyer onboarding",
                created_at: "2026-12-15T04:00:00Z",
              },
            ],
            limit: 25,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/admin/worker-health") {
        return new Response(
          JSON.stringify({
            overall_status: "unavailable",
            observed_at: "2026-12-23T06:00:00Z",
            stale_after_seconds: 90,
            av_max_signature_age_hours: 24,
            queue_counts: {
              queued: 0,
              leased: 0,
              succeeded: 0,
              failed: 0,
              dead_letter: 0,
              cancelled: 0,
              total: 0,
            },
            workers: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/admin/worker-jobs")) {
        return new Response(
          JSON.stringify({
            items: [],
            limit: 25,
            offset: 0,
            total: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/roles") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            user_id: "11111111-1111-1111-1111-111111111111",
            action: "grant",
            role_code: "business",
            roles: ["farmer", "business"],
            audit_record_id: "audit-2",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      // Do NOT pre-populate authSession: auth.roles starts []!
      const { unmount } = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      expect(screen.getByText(/Verifying administrative privileges/i)).toBeInTheDocument();

      await waitFor(() => {
        expect(screen.getByText(/Verified enterprise buyer onboarding/i)).toBeInTheDocument();
      });
      expect(auditCallCount).toBe(1);

      // Typing & state updates must NOT duplicate initial audit log fetches
      fireEvent.change(screen.getByLabelText("Mandatory PII-Free Reason"), {
        target: { value: "Approved verified FPO" },
      });
      expect(auditCallCount).toBe(1);

      // Drill-down on backend singular target_entity="user" fills UUID input cleanly
      fireEvent.click(screen.getByRole("button", { name: "Use Target UUID" }));
      expect((screen.getByLabelText("Target User UUID") as HTMLInputElement).value).toBe(
        "11111111-1111-1111-1111-111111111111",
      );

      // Submit audited role change
      fireEvent.click(screen.getByRole("button", { name: "Submit Audited Role Change" }));
      await waitFor(() => {
        expect(screen.getByText(/Role updated cleanly \(audit audit-2\)/i)).toBeInTheDocument();
      });
      expect(auditCallCount).toBe(2);
      unmount();

      // Scenario B: Failed session restoration -> Authentication Required, 0 audit calls
      authSession.clearSession("LOGOUT", { broadcast: false });
      auditCallCount = 0;
      globalThis.fetch = async (input) => {
        if (String(input) === "/api/v1/auth/refresh") {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/unauthorized",
              title: "Unauthorized",
              status: 401,
              detail: "Missing refresh session cookie.",
              instance: "/api/v1/auth/refresh",
            }),
            { status: 401, headers: { "content-type": "application/problem+json" } },
          );
        }
        auditCallCount += 1;
        return new Response("Forbidden", { status: 403 });
      };
      const failedRender = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(auditCallCount).toBe(0);
      failedRender.unmount();

      // Scenario C: Non-admin cookie restore -> 403 UI guard, 0 audit calls
      globalThis.fetch = async (input) => {
        if (String(input) === "/api/v1/auth/refresh") {
          return new Response(
            JSON.stringify({
              access_token: "farmer-jwt",
              token_type: "bearer",
              expires_in_seconds: 900,
              user_id: "usr-farmer",
              roles: ["farmer"],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        auditCallCount += 1;
        return new Response("Forbidden", { status: 403 });
      };
      const farmerRender = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(screen.getByText(/403 Forbidden — Administrator Role Required/i)).toBeInTheDocument();
      });
      expect(auditCallCount).toBe(0);
      farmerRender.unmount();

      // Scenario D: Backend 403 on audit-logs surfaces server error clearly
      authSession.setSession({
        access_token: "stale-admin-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-revoked-admin",
        roles: ["admin"],
      });
      globalThis.fetch = async () =>
        new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Insufficient permissions for this operation.",
            instance: "/api/v1/admin/audit-logs",
          }),
          { status: 403, headers: { "content-type": "application/problem+json" } },
        );
      render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(screen.getByText("Insufficient permissions for this operation.")).toBeInTheDocument();
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("3D4-F02 & F04: covers ProfileWorkspace load, save, empty jurisdiction/PIN, UD-3D-04 role selection, and DPDP consent withdrawal", async () => {
    const originalFetch = globalThis.fetch;
    const seenCalls: Array<{ url: string; method: string; body: Record<string, unknown> | null }> = [];
    let currentRoles = ["farmer"];

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const body =
        typeof init?.body === "string"
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
      seenCalls.push({ url, method, body });

      if (url === "/api/v1/users/me" && method === "GET") {
        return new Response(
          JSON.stringify({
            user_id: "usr-prof-1",
            phone_masked: "+91******3210",
            email: null,
            is_phone_verified: true,
            is_active: true,
            roles: currentRoles,
            full_name: "Sita Devi",
            preferred_language: "hi",
            state_code: null,
            district_code: null,
            pincode: null,
            avatar_asset_id: null,
            dpdp_consent_version: "v1.0",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/geo/states") {
        return new Response(
          JSON.stringify({
            items: [
              {
                state_code: "IN-UP",
                lgd_code: 9,
                entity_type: "state",
                name_en: "Uttar Pradesh",
                localized_names_json: { en: "Uttar Pradesh" },
                source_reference: "LGD",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/users/me" && method === "PATCH") {
        return new Response(
          JSON.stringify({
            user_id: "usr-prof-1",
            phone_masked: "+91******3210",
            email: null,
            is_phone_verified: true,
            is_active: true,
            roles: currentRoles,
            full_name: body?.full_name ?? "Sita Devi",
            preferred_language: body?.preferred_language ?? "hi",
            state_code: null,
            district_code: null,
            pincode: null,
            avatar_asset_id: null,
            dpdp_consent_version: "v1.0",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/users/me/onboarding-role" && method === "PATCH") {
        if (body?.role_code === "business") {
          await new Promise((r) => setTimeout(r, 15));
          currentRoles = ["business"];
          return new Response(
            JSON.stringify({
              user_id: "usr-prof-1",
              roles: currentRoles,
              full_name: "Sita Devi",
              preferred_language: "hi",
              is_phone_verified: true,
              is_active: true,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/forbidden",
            title: "Forbidden",
            status: 403,
            detail: "Privileged roles cannot be self-assigned.",
            instance: url,
          }),
          { status: 403, headers: { "content-type": "application/problem+json" } },
        );
      }
      if (url === "/api/v1/auth/refresh" && method === "POST") {
        return new Response(
          JSON.stringify({
            access_token: "refreshed-biz-jwt",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-prof-1",
            roles: currentRoles,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/users/me/withdraw-consent" && method === "POST") {
        return new Response(
          JSON.stringify({ user_id: "usr-prof-1", status: "anonymized" }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      authSession.setSession({
        access_token: "prof-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-prof-1",
        roles: ["farmer"],
      });

      render(
        <AuthProvider>
          <ProfileWorkspace />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect((screen.getByLabelText("Full Name") as HTMLInputElement).value).toBe("Sita Devi");
      });

      // Only farmer, landowner, business allowed in self-service selector (never verifier/admin)
      const roleSelect = screen.getByLabelText("Select Marketplace Role") as HTMLSelectElement;
      const optionValues = Array.from(roleSelect.options).map((o) => o.value);
      expect(optionValues).toEqual(["farmer", "landowner", "business"]);

      // Update profile leaving jurisdiction & PIN empty -> omits blank fields cleanly instead of 422 ""
      fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));
      await waitFor(() => {
        expect(screen.getByText(/Profile and regional preferences updated cleanly/i)).toBeInTheDocument();
      });
      const patchCall = seenCalls.find((c) => c.url === "/api/v1/users/me" && c.method === "PATCH");
      expect(patchCall?.body).not.toHaveProperty("state_code");
      expect(patchCall?.body).not.toHaveProperty("pincode");

      // Trigger HTTP 403 surfaced on onboarding-role without dropping active session
      currentRoles = ["farmer"];
      fireEvent.change(roleSelect, { target: { value: "landowner" } });
      fireEvent.click(screen.getByRole("button", { name: "Save Onboarding Role" }));
      await waitFor(() => {
        expect(screen.getByText("Privileged roles cannot be self-assigned.")).toBeInTheDocument();
      });

      // Select "business" onboarding role -> shows loading state, refreshes token & roles
      fireEvent.change(roleSelect, { target: { value: "business" } });
      fireEvent.click(screen.getByRole("button", { name: "Save Onboarding Role" }));
      expect(screen.getByRole("button", { name: "Updating role..." })).toBeDisabled();

      await waitFor(() => {
        expect(screen.getByText(/Active server roles: business/i)).toBeInTheDocument();
      });
      expect(authSession.getSessionSnapshot().roles).toEqual(["business"]);
      expect(authSession.getAccessToken()).toBe("refreshed-biz-jwt");

      // Two-step DPDP consent withdrawal confirmation & session clearing
      fireEvent.click(screen.getByRole("button", { name: /Withdraw DPDP Consent/i }));
      expect(screen.getByRole("button", { name: "Confirm Permanent Withdrawal" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Confirm Permanent Withdrawal" }));

      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(authSession.getAccessToken()).toBeNull();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("3D4-F04: tests full DocumentsVault upload lifecycle, R2 header isolation, 410/409/failures, download, and delete", async () => {
    const originalFetch = globalThis.fetch;
    const r2Requests: Array<{ url: string; credentials?: RequestCredentials; headers: Headers }> = [];
    let mode: "ok" | "expired_410" | "conflict_409" | "r2_fail" = "ok";

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.startsWith("https://r2-test.kishaan.in/")) {
        r2Requests.push({
          url,
          credentials: init?.credentials,
          headers: new Headers(init?.headers),
        });
        if (mode === "r2_fail") {
          return new Response("Forbidden", { status: 403 });
        }
        return new Response(null, { status: 200, headers: { ETag: '"etag-1"' } });
      }
      if (url === "/api/v1/storage/assets" && method === "GET") {
        return new Response(
          JSON.stringify({
            items: [
              {
                asset_id: "asset-1",
                category: "land_ownership_document",
                original_filename: "khata.pdf",
                declared_content_type: "application/pdf",
                upload_status: "verified",
                verification_status: "signature_verified",
                scan_status: "clean",
                metadata_stripped: false,
                legal_hold: false,
                declared_size_bytes: 1024,
              },
              {
                asset_id: "asset-pending-img",
                category: "farmer_profile_image",
                original_filename: "unscanned.png",
                declared_content_type: "image/png",
                upload_status: "verified",
                verification_status: "signature_verified",
                scan_status: "not_scanned",
                metadata_stripped: false,
                legal_hold: false,
                declared_size_bytes: 512,
              },
            ],
            limit: 20,
            offset: 0,
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/storage/uploads" && method === "POST") {
        return new Response(
          JSON.stringify({
            asset_id: "asset-new-1",
            upload_url: "https://r2-test.kishaan.in/quarantine/new-1?X-Amz-Signature=fake",
            required_headers: {
              "Content-Type": "application/pdf",
              "Authorization": "should-be-stripped",
              "Cookie": "should-be-stripped",
            },
            expires_at: new Date(Date.now() + 300_000).toISOString(),
          }),
          { status: 201, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/storage/uploads/asset-new-1/complete" && method === "POST") {
        if (mode === "expired_410") {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/gone",
              title: "Gone",
              status: 410,
              detail: "Upload expired.",
              instance: url,
            }),
            { status: 410, headers: { "content-type": "application/problem+json" } },
          );
        }
        if (mode === "conflict_409") {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/conflict",
              title: "Conflict",
              status: 409,
              detail: "Verification lease active.",
              instance: url,
            }),
            {
              status: 409,
              headers: {
                "content-type": "application/problem+json",
                "Retry-After": "2",
              },
            },
          );
        }
        return new Response(
          JSON.stringify({
            asset_id: "asset-new-1",
            category: "land_ownership_document",
            original_filename: "deed.pdf",
            declared_content_type: "application/pdf",
            upload_status: "verified",
            verification_status: "signature_verified",
            scan_status: "not_scanned",
            metadata_stripped: false,
            legal_hold: false,
            declared_size_bytes: 5,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/storage/assets/asset-1/download-url" && method === "GET") {
        return new Response(
          JSON.stringify({
            asset_id: "asset-1",
            download_url: "https://r2-test.kishaan.in/verified/khata.pdf?X-Amz-Expires=90",
            expires_in_seconds: 90,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/storage/assets/asset-1" && method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      authSession.setSession({
        access_token: "owner-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-owner",
        roles: ["farmer"],
      });

      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("khata.pdf")).toBeInTheDocument();
      });
      expect(screen.getByText(/scan_status: clean/i)).toBeInTheDocument();
      expect(screen.getByText(/scan_status: not_scanned/i)).toBeInTheDocument();
      const dlButtons = screen.getAllByRole("button", { name: "Download URL" });
      expect(dlButtons[0]).toBeEnabled();
      expect(dlButtons[1]).toBeDisabled();

      // Upload success + verify zero Authorization/Cookie sent to R2
      const file = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d])], "deed.pdf", {
        type: "application/pdf",
      });
      // Provide arrayBuffer polyfill if needed in jsdom
      if (!file.arrayBuffer) {
        Object.defineProperty(file, "arrayBuffer", {
          value: async () => new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]).buffer,
        });
      }
      const input = screen.getByLabelText(/File \(JPEG/i) as HTMLInputElement;
      fireEvent.change(input, { target: { files: [file] } });
      fireEvent.click(screen.getByRole("button", { name: "Upload Document" }));

      await waitFor(() => {
        expect(
          screen.getByText(/Uploaded deed.pdf \(verification: signature_verified/i),
        ).toBeInTheDocument();
      });
      expect(r2Requests[0]?.credentials).toBe("omit");
      expect(r2Requests[0]?.headers.get("Authorization")).toBeNull();
      expect(r2Requests[0]?.headers.get("Cookie")).toBeNull();

      // 410 Gone handling
      mode = "expired_410";
      fireEvent.change(input, { target: { files: [file] } });
      fireEvent.click(screen.getByRole("button", { name: "Upload Document" }));
      await waitFor(() => {
        expect(screen.getByText(/Upload session expired \(410 Gone\)/i)).toBeInTheDocument();
      });

      // 409 Conflict Retry-After handling
      mode = "conflict_409";
      fireEvent.change(input, { target: { files: [file] } });
      fireEvent.click(screen.getByRole("button", { name: "Upload Document" }));
      await waitFor(() => {
        expect(screen.getByText(/Retry verification after 2s/i)).toBeInTheDocument();
      });

      // Direct R2 failure handling
      mode = "r2_fail";
      fireEvent.change(input, { target: { files: [file] } });
      fireEvent.click(screen.getByRole("button", { name: "Upload Document" }));
      await waitFor(() => {
        expect(screen.getByText(/Direct object storage upload failed with status 403/i)).toBeInTheDocument();
      });

      // Download & Delete workflows (eligible clean document vs disabled unscanned image)
      fireEvent.click(screen.getAllByRole("button", { name: "Download URL" })[0]!);
      await waitFor(() => {
        expect(screen.getByText(/Signed attachment URL ready \(expires in 90s\)/i)).toBeInTheDocument();
      });

      fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]!);
      await waitFor(() => {
        expect(screen.getByText("Asset deleted cleanly.")).toBeInTheDocument();
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("REV-01: renders populated, stale, empty-available, RTL localized provenance, and error states in AgriExplorer", async () => {
    const originalFetch = globalThis.fetch;
    let feedScenario: "populated_stale" | "empty_available" | "http_error" = "populated_stale";

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/geo/states") {
        return new Response(
          JSON.stringify({
            items: [
              {
                state_code: "IN-JK",
                lgd_code: 1,
                entity_type: "union_territory",
                name_en: "Jammu and Kashmir",
                localized_names_json: { en: "Jammu and Kashmir", ur: "جموں و کشمیر" },
                source_reference: "LGD",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/geo/states/IN-JK/districts") {
        return new Response(
          JSON.stringify({
            state_code: "IN-JK",
            items: [
              {
                district_code: "IN-LGD-D-10",
                state_code: "IN-JK",
                lgd_code: 10,
                name_en: "Srinagar",
                localized_names_json: { en: "Srinagar", ur: "سری نگر" },
                agro_climatic_zone: null,
                source_reference: "LGD",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/land-units")) {
        return new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (feedScenario === "http_error" && url.startsWith("/api/v1/agricultural/")) {
        return new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/service-unavailable",
            title: "Service Unavailable",
            status: 503,
            detail: "Agricultural reference store is temporarily unavailable.",
            instance: url,
          }),
          { status: 503, headers: { "content-type": "application/problem+json" } },
        );
      }
      if (url.startsWith("/api/v1/agricultural/mandis/prices")) {
        if (feedScenario === "empty_available") {
          return new Response(
            JSON.stringify({
              data_status: "available",
              message: "Verified mandi market feeds active.",
              items: [],
              total: 0,
              limit: 50,
              offset: 0,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            data_status: "available",
            message: "Loaded 1 verified mandi price snapshot.",
            items: [
              {
                id: "mp-1",
                mandi_id: "m-1",
                market_name: "Parimpora Mandi",
                state_code: "IN-JK",
                district_code: "IN-LGD-D-10",
                commodity_raw_name: "Apple",
                variety: "Delicious",
                arrival_date: "2026-12-14",
                min_price_inr_quintal: "3200.00",
                modal_price_inr_quintal: "4100.00",
                max_price_inr_quintal: "4900.00",
                data_source: "eNAM",
                source_reference: "agmarknet.gov.in/2026-12-14",
                ingested_at: "2026-12-15T04:00:00Z",
              },
            ],
            total: 1,
            limit: 50,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/agricultural/schemes")) {
        return new Response(
          JSON.stringify({
            data_status: "available",
            disclaimer:
              "Indicative public scheme summary only. Verify current eligibility via official government portal.",
            message: "Loaded 2 verified government agricultural scheme records.",
            items: [
              {
                id: "sch-1",
                scheme_code: "PM-KISAN",
                scope: "central_all_india",
                state_code: null,
                title_en: "PM-KISAN Samman Nidhi",
                localized_titles_json: { ur: "پی ایم کسان سمان ندھی" },
                summary_en: "Direct income support to landholding farmer families.",
                localized_summaries_json: {},
                benefit_category: "credit",
                eligibility_criteria_json: {},
                official_portal_url: "https://pmkisan.gov.in/Home",
              },
              {
                id: "sch-unsafe",
                scheme_code: "UNSAFE-URL-CHECK",
                scope: "central_all_india",
                state_code: null,
                title_en: "Unsafe Link Sanity Scheme",
                localized_titles_json: {},
                summary_en: "Blocks non-https provenance href.",
                localized_summaries_json: {},
                benefit_category: "subsidy",
                eligibility_criteria_json: {},
                official_portal_url: "javascript:alert(1)",
              },
            ],
            total: 2,
            limit: 50,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/agricultural/weather")) {
        return new Response(
          JSON.stringify({
            data_status: "stale",
            state_code: "IN-JK",
            district_code: "IN-LGD-D-10",
            message: "Returned weather records have passed valid_until freshness threshold (stale).",
            items: [
              {
                id: "wx-1",
                state_code: "IN-JK",
                district_code: "IN-LGD-D-10",
                forecast_date: "2026-12-14",
                provider: "IMD_AGRI",
                temp_min_c: "1.50",
                temp_max_c: "9.00",
                rainfall_mm: "2.40",
                humidity_pct: "72.00",
                source_reference: "IMD GKMS Bulletin Srinagar",
                observed_at: "2026-12-14T06:00:00Z",
                valid_until: "2026-12-14T18:00:00Z",
              },
            ],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <div dir="rtl">
          <AgriExplorer />
        </div>,
      );

      await waitFor(() => {
        expect(screen.getByText(/Apple \(Delicious\) — Parimpora Mandi/i)).toBeInTheDocument();
      });

      // Populated mandi prices + provenance
      expect(screen.getByText(/Modal: ₹4100\.00\/qtl/i)).toBeInTheDocument();
      expect(screen.getByText(/Source: eNAM \(agmarknet\.gov\.in\/2026-12-14\)/i)).toBeInTheDocument();

      // Populated schemes + disclaimer + RTL Urdu localized title + HTTPS-only link sanitization
      expect(screen.getByText(/PM-KISAN Samman Nidhi \(PM-KISAN\)/i)).toBeInTheDocument();
      const urduTitle = screen.getByText("پی ایم کسان سمان ندھی");
      expect(urduTitle).toHaveAttribute("dir", "auto");
      const portalLink = screen.getByRole("link", { name: /Official Portal \(pmkisan\.gov\.in\)/i });
      expect(portalLink).toHaveAttribute("href", "https://pmkisan.gov.in/Home");
      expect(portalLink).toHaveAttribute("rel", "noopener noreferrer");
      expect(screen.queryAllByRole("link").every((a) => !a.getAttribute("href")?.startsWith("javascript:"))).toBe(true);

      // RTL interaction: select State & District -> fetches stale IMD weather row
      fireEvent.change(screen.getByLabelText(/State \/ Union Territory/i), {
        target: { value: "IN-JK" },
      });
      await waitFor(() => {
        expect(screen.getByRole("option", { name: "Srinagar" })).toBeInTheDocument();
      });
      fireEvent.change(screen.getByLabelText("District"), {
        target: { value: "IN-LGD-D-10" },
      });

      await waitFor(() => {
        expect(screen.getByText(/2026-12-14 · IMD_AGRI/i)).toBeInTheDocument();
        expect(screen.getByText(/data_status: stale/i)).toBeInTheDocument();
        expect(screen.getByText(/Source: IMD GKMS Bulletin Srinagar/i)).toBeInTheDocument();
      });

      // Empty-with-available snapshot window renders honest count banner
      feedScenario = "empty_available";
      fireEvent.change(screen.getByLabelText(/State \/ Union Territory/i), {
        target: { value: "" },
      });
      await waitFor(() => {
        expect(screen.getByText("0 matching price snapshots in window.")).toBeInTheDocument();
      });

      // API HTTP 503 clears stale rows and raises accessible alert
      feedScenario = "http_error";
      fireEvent.change(screen.getByLabelText(/State \/ Union Territory/i), {
        target: { value: "IN-JK" },
      });
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "Agricultural reference store is temporarily unavailable.",
        );
      });
      expect(screen.queryByText(/PM-KISAN Samman Nidhi/i)).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("REV-03: clears AdminConsole sensitive state on logout, session replacement, and role loss, and drops stale async responses", async () => {
    const originalFetch = globalThis.fetch;

    let resolvePendingReq1!: (res: Response) => void;
    let resolvePendingReq2!: (res: Response) => void;
    let rejectPendingLogoutError!: (err: unknown) => void;
    let fetchMode: "hang_1" | "hang_2" | "immediate_ok" | "hang_error" = "hang_1";

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        return new Response(
          JSON.stringify({
            access_token: "admin-1-jwt",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-admin-1",
            roles: ["admin"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        if (fetchMode === "hang_1") {
          return new Promise<Response>((resolve) => {
            resolvePendingReq1 = resolve;
          });
        }
        if (fetchMode === "hang_2") {
          return new Promise<Response>((resolve) => {
            resolvePendingReq2 = resolve;
          });
        }
        if (fetchMode === "hang_error") {
          return new Promise<Response>((_resolve, reject) => {
            rejectPendingLogoutError = reject;
          });
        }
        return new Response(
          JSON.stringify({
            items: [
              {
                id: "audit-active-2",
                actor_user_id: "usr-admin-2",
                action: "role_grant",
                target_entity: "user",
                target_id: "22222222-2222-2222-2222-222222222222",
                reason: "ACTIVE-SESSION-2-REASON",
                created_at: "2026-12-15T05:00:00Z",
              },
            ],
            limit: 25,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/admin/worker-health") {
        return new Response(
          JSON.stringify({
            overall_status: "unavailable",
            observed_at: "2026-12-23T06:00:00Z",
            stale_after_seconds: 90,
            av_max_signature_age_hours: 24,
            queue_counts: {
              queued: 0,
              leased: 0,
              succeeded: 0,
              failed: 0,
              dead_letter: 0,
              cancelled: 0,
              total: 0,
            },
            workers: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.startsWith("/api/v1/admin/worker-jobs")) {
        return new Response(
          JSON.stringify({
            items: [],
            limit: 25,
            offset: 0,
            total: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      // Scenario 1: Admin logs out while /audit-logs request is pending -> late 200 must never stick
      const render1 = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(typeof resolvePendingReq1).toBe("function");
      });

      authSession.clearSession("LOGOUT", { broadcast: false });
      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });

      resolvePendingReq1(
        new Response(
          JSON.stringify({
            items: [
              {
                id: "audit-stale-1",
                actor_user_id: "usr-admin-1",
                action: "role_grant",
                target_entity: "user",
                target_id: "11111111-1111-1111-1111-111111111111",
                reason: "STALE-LOGOUT-AUDIT-SECRET",
                created_at: "2026-12-15T04:00:00Z",
              },
            ],
            limit: 25,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
      await Promise.resolve();
      expect(screen.queryByText(/STALE-LOGOUT-AUDIT-SECRET/)).not.toBeInTheDocument();
      render1.unmount();

      // Scenario 2: Admin 1 request pending -> Admin 2 replaces session -> Admin 1 resolves late
      fetchMode = "hang_2";
      authSession.setSession({
        access_token: "admin-1-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-admin-1",
        roles: ["admin"],
      });
      const render2 = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(typeof resolvePendingReq2).toBe("function");
      });

      fetchMode = "immediate_ok";
      authSession.setSession({
        access_token: "admin-2-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-admin-2",
        roles: ["admin"],
      });

      await waitFor(() => {
        expect(screen.getByText(/ACTIVE-SESSION-2-REASON/)).toBeInTheDocument();
      });

      // Now stale Admin 1 response resolves -> must NOT overwrite Admin 2's audit logs
      resolvePendingReq2(
        new Response(
          JSON.stringify({
            items: [
              {
                id: "audit-stale-admin1",
                actor_user_id: "usr-admin-1",
                action: "role_revoke",
                target_entity: "user",
                target_id: "11111111-1111-1111-1111-111111111111",
                reason: "STALE-ADMIN-1-OVERWRITE-ATTEMPT",
                created_at: "2026-12-15T03:00:00Z",
              },
            ],
            limit: 25,
            offset: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
      await Promise.resolve();
      expect(screen.getByText(/ACTIVE-SESSION-2-REASON/)).toBeInTheDocument();
      expect(screen.queryByText(/STALE-ADMIN-1-OVERWRITE-ATTEMPT/)).not.toBeInTheDocument();

      // Scenario 3: Authorization loss (role downgraded to farmer) clears previously loaded audit data
      authSession.setSession({
        access_token: "downgraded-farmer-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-admin-2",
        roles: ["farmer"],
      });
      await waitFor(() => {
        expect(screen.getByText(/403 Forbidden — Administrator Role Required/i)).toBeInTheDocument();
      });
      expect(screen.queryByText(/ACTIVE-SESSION-2-REASON/)).not.toBeInTheDocument();
      render2.unmount();

      // Scenario 4: Pending failure after logout does not leave stale error/sensitive text
      fetchMode = "hang_error";
      authSession.setSession({
        access_token: "admin-3-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-admin-3",
        roles: ["admin"],
      });
      render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(typeof rejectPendingLogoutError).toBe("function");
      });
      authSession.clearSession("LOGOUT", { broadcast: false });
      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      rejectPendingLogoutError(new Error("raw-token-leak-guard"));
      await Promise.resolve();
      expect(screen.queryByText(/raw-token-leak-guard/)).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("REV-05: verifies HTTP error states across OTP verification, ProfileWorkspace save, and DPDP consent withdrawal", async () => {
    const originalFetch = globalThis.fetch;
    let otpMode: "invalid_401" | "locked_429" | "network_err" | "ok" = "invalid_401";

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url === "/api/v1/auth/otp/verify") {
        if (otpMode === "invalid_401") {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/unauthorized",
              title: "Unauthorized",
              status: 401,
              detail: "Invalid or expired OTP code.",
              instance: url,
            }),
            { status: 401, headers: { "content-type": "application/problem+json" } },
          );
        }
        if (otpMode === "locked_429") {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/too-many-requests",
              title: "Too Many Requests",
              status: 429,
              detail: "Too many failed OTP attempts. Please retry later.",
              instance: url,
            }),
            {
              status: 429,
              headers: {
                "content-type": "application/problem+json",
                "Retry-After": "60",
              },
            },
          );
        }
        if (otpMode === "network_err") {
          throw new Error("internal socket ECONNREFUSED 10.0.0.5");
        }
        return new Response(
          JSON.stringify({
            access_token: "otp-ok-jwt",
            token_type: "bearer",
            expires_in_seconds: 900,
            user_id: "usr-otp-1",
            roles: ["farmer"],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }

      if (url === "/api/v1/users/me" && method === "GET") {
        return new Response(
          JSON.stringify({
            user_id: "usr-err-1",
            phone_masked: "+91******3210",
            email: null,
            is_phone_verified: true,
            is_active: true,
            roles: ["farmer"],
            full_name: "Geeta Bai",
            preferred_language: "hi",
            state_code: null,
            district_code: null,
            pincode: null,
            avatar_asset_id: null,
            dpdp_consent_version: "v1.0",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/geo/states") {
        return new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url === "/api/v1/users/me" && method === "PATCH") {
        if (typeof init?.body === "string" && init.body.includes("TriggerFail")) {
          return new Response(
            JSON.stringify({
              type: "https://kishaan.in/problems/validation-error",
              title: "Validation Error",
              status: 422,
              detail: "Preferred language or profile attribute rejected.",
              instance: url,
            }),
            { status: 422, headers: { "content-type": "application/problem+json" } },
          );
        }
        return new Response(
          JSON.stringify({
            user_id: "usr-err-1",
            phone_masked: "+91******3210",
            email: null,
            is_phone_verified: true,
            is_active: true,
            roles: ["farmer"],
            full_name: "Geeta Bai Updated",
            preferred_language: "hi",
            state_code: null,
            district_code: null,
            pincode: null,
            avatar_asset_id: null,
            dpdp_consent_version: "v1.0",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url === "/api/v1/users/me/withdraw-consent" && method === "POST") {
        return new Response(
          JSON.stringify({
            type: "https://kishaan.in/problems/service-unavailable",
            title: "Service Unavailable",
            status: 503,
            detail: "Erasure audit persistence is temporarily unavailable.",
            instance: url,
          }),
          { status: 503, headers: { "content-type": "application/problem+json" } },
        );
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      // 1. AuthPortal OTP verification failure states (401, 429, safe generic Error, and clean retry)
      const authRender = render(
        <AuthProvider>
          <AuthPortal initialReturnTo="/dashboard" />
        </AuthProvider>,
      );

      fireEvent.change(screen.getByLabelText("Indian Mobile Number (+91)"), {
        target: { value: "+919876543210" },
      });
      fireEvent.change(screen.getByLabelText("6-Digit OTP Code"), {
        target: { value: "111111" },
      });
      fireEvent.click(screen.getByRole("checkbox"));
      fireEvent.click(screen.getByRole("button", { name: "Verify OTP & Continue" }));

      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent("Invalid or expired OTP code.");
      });
      expect(mockPush).not.toHaveBeenCalled();
      expect(authSession.getAccessToken()).toBeNull();

      otpMode = "locked_429";
      fireEvent.click(screen.getByRole("button", { name: "Verify OTP & Continue" }));
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "Too many failed OTP attempts. Please retry later.",
        );
      });
      expect(authSession.getAccessToken()).toBeNull();

      otpMode = "network_err";
      fireEvent.click(screen.getByRole("button", { name: "Verify OTP & Continue" }));
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent("OTP verification failed.");
      });
      expect(screen.queryByText(/ECONNREFUSED|10\.0\.0\.5/)).not.toBeInTheDocument();
      expect(mockPush).not.toHaveBeenCalled();

      // Retry after correcting OTP succeeds cleanly
      otpMode = "ok";
      fireEvent.change(screen.getByLabelText("6-Digit OTP Code"), {
        target: { value: "654321" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Verify OTP & Continue" }));
      await waitFor(() => {
        expect(mockPush).toHaveBeenCalledWith("/dashboard");
        expect(screen.getByText(/Active KISHAAN Session/i)).toBeInTheDocument();
      });
      authRender.unmount();

      // 2. ProfileWorkspace save HTTP 422 & withdraw-consent HTTP 503 error states
      authSession.setSession({
        access_token: "prof-err-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-err-1",
        roles: ["farmer"],
      });

      render(
        <AuthProvider>
          <ProfileWorkspace />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect((screen.getByLabelText("Full Name") as HTMLInputElement).value).toBe("Geeta Bai");
      });

      fireEvent.change(screen.getByLabelText("Full Name"), {
        target: { value: "TriggerFail" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));

      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "Preferred language or profile attribute rejected.",
        );
      });
      expect(
        screen.queryByText(/Profile and regional preferences updated cleanly/i),
      ).not.toBeInTheDocument();
      expect((screen.getByLabelText("Full Name") as HTMLInputElement).value).toBe("TriggerFail");

      // Retry valid save -> success banner appears
      fireEvent.change(screen.getByLabelText("Full Name"), {
        target: { value: "Geeta Bai Updated" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));
      await waitFor(() => {
        expect(
          screen.getByText(/Profile and regional preferences updated cleanly/i),
        ).toBeInTheDocument();
      });

      // Consent withdrawal 503 must clear stale success banner and keep active session intact
      fireEvent.click(screen.getByRole("button", { name: /Withdraw DPDP Consent/i }));
      fireEvent.click(screen.getByRole("button", { name: "Confirm Permanent Withdrawal" }));

      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "Erasure audit persistence is temporarily unavailable.",
        );
      });
      expect(
        screen.queryByText(/Profile and regional preferences updated cleanly/i),
      ).not.toBeInTheDocument();
      expect(screen.queryByText(/DPDP consent withdrawn/i)).not.toBeInTheDocument();
      expect(authSession.getAccessToken()).toBe("prof-err-jwt");
      expect(screen.queryByText("Authentication Required")).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
