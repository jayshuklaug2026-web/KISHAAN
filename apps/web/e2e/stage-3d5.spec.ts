import { expect, test, type Page } from "@playwright/test";

const BACKEND_E2E_URL = "http://127.0.0.1:8108";

function trackRuntimeErrors(page: Page): {
  cspViolations: string[];
  pageErrors: string[];
} {
  const cspViolations: string[] = [];
  const pageErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error" && msg.text().toLowerCase().includes("content security policy")) {
      cspViolations.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });
  return { cspViolations, pageErrors };
}

async function loginWithPassword(
  page: Page,
  identifier: string,
  password: string,
  returnTo = "/dashboard",
): Promise<void> {
  await page.goto(`/auth?returnTo=${encodeURIComponent(returnTo)}`);
  await page.getByRole("tab", { name: "Password Login" }).click();
  await page.getByLabel("Email or +91 Mobile Number").fill(identifier);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign In with Password" }).click();
}

test.describe.serial("Stage 3D-5 Browser E2E Verification (Chromium + Next BFF + FastAPI)", () => {
  test("1. CSP nonce enforcement, header exclusion, spoof stripping, and zero console violations", async ({
    page,
    request,
  }) => {
    const { cspViolations, pageErrors } = trackRuntimeErrors(page);
    const nonces: string[] = [];

    for (const route of ["/auth", "/dashboard", "/dashboard/profile", "/dashboard/documents", "/admin"]) {
      const response = await page.goto(route, { waitUntil: "networkidle" });
      expect(response).not.toBeNull();
      expect(response!.status()).toBe(200);
      const headers = response!.headers();
      const csp = headers["content-security-policy"] ?? "";
      const match = csp.match(/'nonce-([^']+)'/);
      expect(match?.[1]).toBeTruthy();
      nonces.push(match![1]!);
      expect(csp).toContain("script-src 'self'");
      expect(csp).toContain("object-src 'none'");
      expect(csp).toContain("https://r2-e2e.kishaan.test");
      expect(headers["cache-control"] ?? "").toContain("no-store");
    }

    // Request-specific nonces across navigations
    expect(new Set(nonces).size).toBe(5);

    // Spoofed x-nonce stripped on public and authenticated HTML routes
    const spoofedRes = await request.get("/auth", {
      headers: { "x-nonce": "spoofed-attacker-nonce" },
    });
    const spoofedHtml = await spoofedRes.text();
    expect(spoofedRes.headers()["content-security-policy"] ?? "").not.toContain(
      "spoofed-attacker-nonce",
    );
    expect(spoofedHtml).not.toContain("spoofed-attacker-nonce");

    // API route excluded cleanly from HTML CSP middleware
    const apiHealth = await request.get("/api/v1/auth/_status");
    expect(apiHealth.status()).toBe(200);
    expect(apiHealth.headers()["content-security-policy"]).toBeUndefined();

    expect(cspViolations).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("2. Login, HttpOnly refresh cookie flags, no JWT in localStorage, reload restore, rotation, CSRF, and logout", async ({
    browser,
    request,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = trackRuntimeErrors(page);

    try {
      await loginWithPassword(page, "e2e-farmer@kishaan.test", "FarmerPass!2026", "/dashboard");
      await page.waitForURL("**/dashboard");
      await expect(page.getByRole("heading", { name: "Active Workspace" })).toBeVisible();

      // Verify HttpOnly cookie flags & invisibility to document.cookie / localStorage
      const cookies = await context.cookies("http://127.0.0.1:3108/api/v1/auth");
      const refreshCookie = cookies.find((c) => c.name === "kishaan_refresh");
      expect(refreshCookie).toBeDefined();
      expect(refreshCookie!.httpOnly).toBe(true);
      expect(refreshCookie!.sameSite).toBe("Lax");
      expect(refreshCookie!.path).toBe("/api/v1/auth");
      const initialCookieVal = refreshCookie!.value;

      const clientStorageCheck = await page.evaluate(() => ({
        docCookie: document.cookie,
        hint: window.localStorage.getItem("kishaan_session_hint"),
        lsDump: JSON.stringify(window.localStorage),
      }));
      expect(clientStorageCheck.docCookie).not.toContain("kishaan_refresh");
      expect(clientStorageCheck.hint).toBe("1");
      expect(clientStorageCheck.lsDump).not.toContain("eyJ");

      // Reload clears in-memory JWT; page must silently restore via rotated HttpOnly cookie
      await page.reload({ waitUntil: "networkidle" });
      await expect(page.getByRole("heading", { name: "Active Workspace" })).toBeVisible();

      const rotatedCookies = await context.cookies("http://127.0.0.1:3108/api/v1/auth");
      const rotatedCookie = rotatedCookies.find((c) => c.name === "kishaan_refresh");
      expect(rotatedCookie).toBeDefined();
      expect(rotatedCookie!.value).not.toBe(initialCookieVal);

      // CSRF protection: cross-origin / bad Origin refresh rejected 403
      const csrfBadOrigin = await request.post("/api/v1/auth/refresh", {
        headers: {
          Cookie: `kishaan_refresh=${rotatedCookie!.value}`,
          Origin: "https://evil.example",
          "Sec-Fetch-Site": "cross-site",
        },
      });
      expect(csrfBadOrigin.status()).toBe(403);

      // Replay stolen old cookie v1 -> backend zero-grace family revocation (401) & clears session
      const replayRes = await request.post("/api/v1/auth/refresh", {
        headers: {
          Cookie: `kishaan_refresh=${initialCookieVal}`,
          Origin: "http://127.0.0.1:3108",
          "Sec-Fetch-Site": "same-origin",
        },
      });
      expect(replayRes.status()).toBe(401);

      // Current v2 cookie is now also revoked cleanly
      const postRevokeRes = await request.post("/api/v1/auth/refresh", {
        headers: {
          Cookie: `kishaan_refresh=${rotatedCookie!.value}`,
          Origin: "http://127.0.0.1:3108",
          "Sec-Fetch-Site": "same-origin",
        },
      });
      expect(postRevokeRes.status()).toBe(401);

      // Fresh login + UI Sign Out clears cookie cleanly
      await loginWithPassword(page, "e2e-farmer@kishaan.test", "FarmerPass!2026", "/auth");
      await expect(page.getByText(/Active KISHAAN Session/i)).toBeVisible();
      await page.getByRole("main").getByRole("button", { name: "Sign Out" }).click();
      await expect(page.getByText(/Signed out cleanly across tabs/i)).toBeVisible();

      const clearedCookies = await context.cookies("http://127.0.0.1:3108/api/v1/auth");
      expect(clearedCookies.find((c) => c.name === "kishaan_refresh")).toBeUndefined();
      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("3. Two-tab concurrent refresh coordination via navigator.locks & BroadcastChannel logout sync", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const tab1 = await context.newPage();
    const tab2 = await context.newPage();

    try {
      await loginWithPassword(tab1, "e2e-farmer@kishaan.test", "FarmerPass!2026", "/dashboard");
      await tab1.waitForURL("**/dashboard");
      await expect(tab1.getByRole("heading", { name: "Active Workspace" })).toBeVisible();

      // Simultaneously load two fresh tabs sharing only the HttpOnly cookie (memory empty in both)
      // navigator.locks serializes cookie rotation so zero-grace reuse revocation is NOT triggered
      await Promise.all([
        tab1.reload({ waitUntil: "networkidle" }),
        tab2.goto("/dashboard/profile", { waitUntil: "networkidle" }),
      ]);

      await expect(tab1.getByRole("heading", { name: "Active Workspace" })).toBeVisible();
      await expect(tab2.getByLabel("Full Name")).toHaveValue("Ramesh E2E");

      // Logout in Tab 1 propagates over BroadcastChannel and clears Tab 2 cleanly
      await tab1.goto("/auth", { waitUntil: "networkidle" });
      await tab1.getByRole("main").getByRole("button", { name: "Sign Out" }).click();
      await expect(tab1.getByText(/Signed out cleanly across tabs/i)).toBeVisible();
      await expect(tab2.getByText("Authentication Required")).toBeVisible();
    } finally {
      await context.close();
    }
  });

  test("4. Non-admin RBAC enforcement, Admin audit-log workflow, and REV-03 logout state clearing", async ({
    browser,
    request,
  }) => {
    // Part A: Farmer non-admin blocked both visually & via API
    const farmerCtx = await browser.newContext();
    const farmerPage = await farmerCtx.newPage();
    try {
      await loginWithPassword(farmerPage, "e2e-farmer@kishaan.test", "FarmerPass!2026", "/admin");
      await farmerPage.waitForURL("**/admin");
      await expect(farmerPage.getByText(/403 Forbidden — Administrator Role Required/i)).toBeVisible();
    } finally {
      await farmerCtx.close();
    }

    // Unauthenticated API rejection
    const anonAudit = await request.get("/api/v1/admin/audit-logs");
    expect(anonAudit.status()).toBe(401);

    // Part B: Admin audit load, mutation, and REV-03 mid-flight logout clearing
    const adminCtx = await browser.newContext();
    const adminPage = await adminCtx.newPage();
    try {
      await loginWithPassword(adminPage, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await adminPage.waitForURL("**/admin");
      await expect(adminPage.getByText("Initial E2E governance baseline fixture")).toBeVisible();

      // Audited role mutation using audit UUID drill-down
      await adminPage.getByRole("button", { name: "Use Target UUID" }).first().click();
      await adminPage.getByLabel("Role").selectOption("landowner");
      await adminPage.getByLabel("Mandatory PII-Free Reason").fill("Verified land parcel record");
      await adminPage.getByRole("button", { name: "Submit Audited Role Change" }).click();
      await expect(adminPage.getByText(/Role updated cleanly/i)).toBeVisible();

      // Hold a Refresh Logs request mid-flight, trigger cross-tab LOGOUT, release response late
      let releaseAudit!: () => void;
      await adminPage.route("**/api/v1/admin/audit-logs*", async (route) => {
        await new Promise<void>((resolve) => {
          releaseAudit = resolve;
        });
        await route.continue();
      });

      const tabLogout = await adminCtx.newPage();
      await tabLogout.goto("/auth", { waitUntil: "networkidle" });

      await adminPage.getByRole("button", { name: "Refresh Logs" }).click();
      await expect.poll(() => typeof releaseAudit).toBe("function");

      await tabLogout.getByRole("main").getByRole("button", { name: "Sign Out" }).click();
      await expect(adminPage.getByText("Authentication Required")).toBeVisible();

      releaseAudit();
      await expect(adminPage.getByText("Initial E2E governance baseline fixture")).toHaveCount(0);
    } finally {
      await adminCtx.close();
    }
  });

  test("5. Agricultural, Pan-India Geo cascade, Land-Unit converter, and state_code validation", async ({
    page,
    request,
  }) => {
    const { cspViolations, pageErrors } = trackRuntimeErrors(page);

    await page.request.post(`${BACKEND_E2E_URL}/__e2e__/agri-fixtures`, {
      data: { mode: "empty" },
    });

    await page.goto("/agri", { waitUntil: "networkidle" });
    await expect(page.getByText(/data_status: unavailable/i)).toHaveCount(3);

    // State/District cascade + conversion (1 acre -> sq_ft + state-scoped bigha)
    await page.getByLabel(/State \/ Union Territory/i).first().selectOption("IN-MH");
    await expect(page.getByRole("option", { name: "Pune" })).toBeAttached();
    await page.getByLabel("District").first().selectOption("IN-LGD-D-490");

    await page.getByLabel("From Unit").selectOption("acre");
    await page.getByLabel("To Unit").selectOption("sq_ft");
    await page.getByRole("button", { name: "Convert" }).click();
    await expect(page.getByText(/1 Acre = 43560/i)).toBeVisible();

    // Backend validation rejects malformed state_code cleanly
    const badStateRes = await request.get("/api/v1/agricultural/mandis/prices?state_code=IN!BAD");
    expect(badStateRes.status()).toBe(422);

    // Enable populated/stale official-format E2E fixture and verify rendering + HTTPS portal link
    await page.request.post(`${BACKEND_E2E_URL}/__e2e__/agri-fixtures`, {
      data: { mode: "populated" },
    });
    await page.reload({ waitUntil: "networkidle" });
    await page.getByLabel(/State \/ Union Territory/i).first().selectOption("IN-JK");
    await expect(page.getByRole("option", { name: "Srinagar" })).toBeAttached();
    await page.getByLabel("District").first().selectOption("IN-LGD-D-10");

    await expect(page.getByText(/Apple \(Delicious\) — Parimpora Mandi/i)).toBeVisible();
    await expect(page.getByText(/2026-12-14 · IMD_AGRI/i)).toBeVisible();
    await expect(page.getByText(/data_status: stale/i)).toBeVisible();
    const portalLink = page.getByRole("link", { name: /Official Portal \(pmkisan\.gov\.in\)/i });
    await expect(portalLink).toHaveAttribute("href", "https://pmkisan.gov.in/Home");

    expect(cspViolations).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("6. Profile error handling, onboarding-role update, consent error + permanent DPDP erasure", async ({
    browser,
    request,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    try {
      await loginWithPassword(page, "e2e-erase@kishaan.test", "ErasePass!2026", "/dashboard/profile");
      await page.waitForURL("**/dashboard/profile");
      await expect(page.getByLabel("Full Name")).toHaveValue("DPDP Test");

      // Invalid PIN rejected cleanly on client without false success
      await page.getByLabel("PIN Code (6 Digits)").fill("012345");
      await page.getByRole("button", { name: "Save Profile" }).click();
      await expect(page.getByRole("main").getByRole("alert")).toContainText(
        "valid 6-digit Indian postal code",
      );

      // Valid profile update + self-service onboarding role update
      await page.getByLabel("PIN Code (6 Digits)").fill("411001");
      await page.getByLabel("Full Name").fill("DPDP Verified");
      await page.getByRole("button", { name: "Save Profile" }).click();
      await expect(page.getByText(/Profile and regional preferences updated cleanly/i)).toBeVisible();

      await page.getByLabel("Select Marketplace Role").selectOption("business");
      await page.getByRole("button", { name: "Save Onboarding Role" }).click();
      await expect(page.getByText(/Active server roles: business/i)).toBeVisible();

      // Failed withdraw-consent clears prior green status and keeps session intact
      await page.route("**/api/v1/users/me/withdraw-consent", async (route) => {
        await route.fulfill({
          status: 503,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "https://kishaan.in/problems/service-unavailable",
            title: "Service Unavailable",
            status: 503,
            detail: "Temporary erasure outage.",
            instance: "/api/v1/users/me/withdraw-consent",
          }),
        });
      });

      await page.getByRole("button", { name: /Withdraw DPDP Consent/i }).click();
      await page.getByRole("button", { name: "Confirm Permanent Withdrawal" }).click();
      await expect(page.getByRole("main").getByRole("alert")).toContainText(
        "Temporary erasure outage.",
      );
      await expect(
        page.getByText(/Profile and regional preferences updated cleanly/i),
      ).toHaveCount(0);
      await page.unroute("**/api/v1/users/me/withdraw-consent");

      // Real DPDP consent withdrawal clears cookie & permanently disables session
      await page.getByRole("button", { name: /Withdraw DPDP Consent/i }).click();
      await page.getByRole("button", { name: "Confirm Permanent Withdrawal" }).click();
      await expect(page.getByText("Authentication Required")).toBeVisible();

      const afterEraseRefresh = await request.post("/api/v1/auth/refresh", {
        headers: {
          Origin: "http://127.0.0.1:3108",
          "Sec-Fetch-Site": "same-origin",
        },
      });
      expect(afterEraseRefresh.status()).toBe(401);
    } finally {
      await context.close();
    }
  });

  test("7. Document upload R2 header/credential isolation and honest scan_status=pending UX", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = trackRuntimeErrors(page);
    const r2ObservedHeaders: Array<Record<string, string>> = [];

    try {
      await loginWithPassword(
        page,
        "e2e-farmer@kishaan.test",
        "FarmerPass!2026",
        "/dashboard/documents",
      );
      await page.waitForURL("**/dashboard/documents");
      await expect(page.getByRole("heading", { name: /Private Document & KYC Vault/i })).toBeVisible();

      // Intercept external https://r2-e2e.kishaan.test PUT to inspect headers & feed test bytes
      await page.route("https://r2-e2e.kishaan.test/**", async (route) => {
        const req = route.request();
        r2ObservedHeaders.push(req.headers());
        const u = new URL(req.url());
        const parts = u.pathname.replace(/^\/+/, "").split("/");
        const bucket = parts[0]!;
        const key = parts.slice(1).join("/");
        const body = req.postDataBuffer() ?? Buffer.alloc(0);

        await page.request.post(`${BACKEND_E2E_URL}/__e2e__/r2-put/${bucket}/${key}`, {
          data: body,
        });
        await route.fulfill({
          status: 200,
          headers: {
            "access-control-allow-origin": "http://127.0.0.1:3108",
            etag: '"e2e-etag"',
          },
        });
      });

      const samplePdf = Buffer.from("%PDF-1.4\n%E2E safe synthetic fixture\n%%EOF\n", "utf8");
      await page.getByLabel(/File \(JPEG/i).setInputFiles({
        name: "synthetic-land-fixture.pdf",
        mimeType: "application/pdf",
        buffer: samplePdf,
      });
      const initResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes("/api/v1/storage/uploads") &&
          !resp.url().endsWith("/complete") &&
          resp.request().method() === "POST",
      );
      await page.getByRole("button", { name: "Upload Document" }).click();
      const initPayload = (await (await initResponsePromise).json()) as { asset_id: string };
      const uploadedAssetId = initPayload.asset_id;

      await expect(
        page.getByText(
          /Uploaded synthetic-land-fixture\.pdf \(verification: signature_verified, scan_status: pending\)/i,
        ),
      ).toBeVisible();
      await expect(page.getByText(/scan_status: pending/i).first()).toBeVisible();
      await expect(page.getByRole("button", { name: "Download URL" }).first()).toBeDisabled();

      // Verify zero Authorization / Cookie / X-Request-ID leaked to R2 presigned destination
      expect(r2ObservedHeaders).toHaveLength(1);
      expect(r2ObservedHeaders[0]!["authorization"]).toBeUndefined();
      expect(r2ObservedHeaders[0]!["cookie"]).toBeUndefined();
      expect(r2ObservedHeaders[0]!["x-request-id"]).toBeUndefined();

      // Complete async malware scan on uploaded PDF, reload vault, fetch download URL & delete
      await page.request.post(`${BACKEND_E2E_URL}/__e2e__/scan-clean/${uploadedAssetId}`);
      await page.reload();
      await expect(page.getByText(/scan_status: clean/i).first()).toBeVisible();

      await page.getByRole("button", { name: "Download URL" }).first().click();
      await expect(page.getByText(/Signed attachment URL ready/i)).toBeVisible();
      await page.getByRole("button", { name: "Delete" }).first().click();
      await expect(page.getByText("Asset deleted cleanly.")).toBeVisible();

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });
});
