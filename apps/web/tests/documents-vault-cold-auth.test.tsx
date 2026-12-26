import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentsVault } from "@/features/dashboard/DocumentsVault";
import { authSession } from "@/lib/api-client";
import { AuthProvider } from "@/lib/auth-context";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: vi.fn(),
  }),
}));

function makeJsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("M4-3-3C-BLK-01 DocumentsVault Cold-Auth Restoration Component Tests (RT-01..RT-06)", () => {
  beforeEach(() => {
    authSession.clearSession("LOGOUT", { broadcast: false });
    window.localStorage.clear();
  });

  it("RT-01: loads protected assets on cold authenticated reload without flashing empty state", async () => {
    const originalFetch = globalThis.fetch;
    const deferredRefresh = createDeferred<Response>();
    const deferredAssets = createDeferred<Response>();
    let assetsCalls = 0;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        return deferredRefresh.promise;
      }
      if (url === "/api/v1/storage/assets") {
        assetsCalls += 1;
        return deferredAssets.promise;
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      expect(authSession.getSessionSnapshot().authenticated).toBe(false);

      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      expect(screen.getByText("Loading private document vault...")).toBeInTheDocument();
      expect(screen.queryByText("No documents uploaded yet.")).not.toBeInTheDocument();
      expect(assetsCalls).toBe(0);

      deferredRefresh.resolve(
        makeJsonResponse({
          access_token: "cold-reloaded-jwt",
          token_type: "bearer",
          expires_in_seconds: 900,
          user_id: "usr-cold-1",
          roles: ["farmer"],
        }),
      );

      await waitFor(() => {
        expect(assetsCalls).toBe(1);
        expect(screen.getByText("Loading stored assets...")).toBeInTheDocument();
      });
      expect(screen.queryByText("No documents uploaded yet.")).not.toBeInTheDocument();

      deferredAssets.resolve(
        makeJsonResponse({
          items: [
            {
              asset_id: "asset-reloaded-1",
              category: "land_ownership_document",
              original_filename: "reloaded_land_doc.pdf",
              declared_content_type: "application/pdf",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: "clean",
              metadata_stripped: false,
              legal_hold: false,
              declared_size_bytes: 2048,
            },
          ],
          limit: 20,
          offset: 0,
          total: 1,
        }),
      );

      await waitFor(() => {
        expect(screen.getByText("reloaded_land_doc.pdf")).toBeInTheDocument();
        expect(screen.getByText("Clean & Verified")).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: "Download URL" })).toBeEnabled();
      expect(screen.queryByText("No documents uploaded yet.")).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("RT-02: blocks protected asset requests when cold restoration fails (401)", async () => {
    const originalFetch = globalThis.fetch;
    let assetsCalls = 0;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        return makeJsonResponse(
          {
            type: "https://kishaan.in/problems/unauthorized",
            title: "Unauthorized",
            status: 401,
            detail: "Refresh cookie missing or expired.",
            instance: "/api/v1/auth/refresh",
          },
          401,
        );
      }
      if (url === "/api/v1/storage/assets") {
        assetsCalls += 1;
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(assetsCalls).toBe(0);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("RT-03: rejects stale restoration result and blocks asset loading when logout runs mid-restore", async () => {
    const originalFetch = globalThis.fetch;
    const deferredRefresh = createDeferred<Response>();
    let refreshStarted = false;
    let assetsCalls = 0;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        refreshStarted = true;
        return deferredRefresh.promise;
      }
      if (url === "/api/v1/storage/assets") {
        assetsCalls += 1;
        return makeJsonResponse({ items: [], limit: 20, offset: 0, total: 0 });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(refreshStarted).toBe(true);
      });

      authSession.clearSession("LOGOUT", { broadcast: false });

      deferredRefresh.resolve(
        makeJsonResponse({
          access_token: "stale-after-logout-jwt",
          token_type: "bearer",
          expires_in_seconds: 900,
          user_id: "usr-stale-1",
          roles: ["farmer"],
        }),
      );

      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(authSession.getSessionSnapshot().authenticated).toBe(false);
      expect(assetsCalls).toBe(0);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("RT-04: prevents duplicate asset loads across rerenders and UI state updates", async () => {
    const originalFetch = globalThis.fetch;
    let assetsCalls = 0;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        return makeJsonResponse({
          access_token: "rerender-jwt",
          token_type: "bearer",
          expires_in_seconds: 900,
          user_id: "usr-dedup-1",
          roles: ["farmer"],
        });
      }
      if (url === "/api/v1/storage/assets") {
        assetsCalls += 1;
        return makeJsonResponse({
          items: [
            {
              asset_id: "asset-dedup-1",
              category: "land_ownership_document",
              original_filename: "dedup_check.pdf",
              declared_content_type: "application/pdf",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: "pending",
              metadata_stripped: false,
              legal_hold: false,
              declared_size_bytes: 512,
            },
          ],
          limit: 20,
          offset: 0,
          total: 1,
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      const view = render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("dedup_check.pdf")).toBeInTheDocument();
      });
      expect(assetsCalls).toBe(1);

      fireEvent.change(screen.getByLabelText("Document Category"), {
        target: { value: "crop_farm_photo" },
      });
      view.rerender(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );
      await Promise.resolve();
      expect(assetsCalls).toBe(1);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("RT-05: loads assets once without refresh when session is already authenticated on mount", async () => {
    const originalFetch = globalThis.fetch;
    let refreshCalls = 0;
    let assetsCalls = 0;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        refreshCalls += 1;
      }
      if (url === "/api/v1/storage/assets") {
        assetsCalls += 1;
        return makeJsonResponse({
          items: [
            {
              asset_id: "asset-existing-1",
              category: "agricultural_document",
              original_filename: "existing_session_doc.pdf",
              declared_content_type: "application/pdf",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: "clean",
              metadata_stripped: false,
              legal_hold: false,
              declared_size_bytes: 1024,
            },
          ],
          limit: 20,
          offset: 0,
          total: 1,
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      authSession.setSession({
        access_token: "already-auth-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-existing-1",
        roles: ["farmer"],
      });

      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("existing_session_doc.pdf")).toBeInTheDocument();
      });
      expect(refreshCalls).toBe(0);
      expect(assetsCalls).toBe(1);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("RT-06: keeps loading state active until empty response settles cleanly", async () => {
    const originalFetch = globalThis.fetch;
    const deferredAssets = createDeferred<Response>();

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/auth/refresh") {
        return makeJsonResponse({
          access_token: "empty-account-jwt",
          token_type: "bearer",
          expires_in_seconds: 900,
          user_id: "usr-empty-1",
          roles: ["farmer"],
        });
      }
      if (url === "/api/v1/storage/assets") {
        return deferredAssets.promise;
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("Loading stored assets...")).toBeInTheDocument();
      });
      expect(screen.queryByText("No documents uploaded yet.")).not.toBeInTheDocument();

      deferredAssets.resolve(
        makeJsonResponse({
          items: [],
          limit: 20,
          offset: 0,
          total: 0,
        }),
      );

      await waitFor(() => {
        expect(screen.getByText("No documents uploaded yet.")).toBeInTheDocument();
      });
      expect(screen.queryByText("Loading stored assets...")).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
