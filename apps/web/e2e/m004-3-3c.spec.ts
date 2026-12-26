import { expect, test, type Page } from "@playwright/test";

const BACKEND_E2E_URL = "http://127.0.0.1:8108";

interface WorkerFixtureResult {
  preset: string;
  worker_ids: string[];
  job_ids: Record<string, string>;
  asset_ids: Record<string, string>;
}

function attachRuntimeMonitors(page: Page): {
  cspViolations: string[];
  consoleErrors: string[];
  pageErrors: string[];
} {
  const cspViolations: string[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      const text = msg.text();
      consoleErrors.push(text);
      if (text.toLowerCase().includes("content security policy")) {
        cspViolations.push(text);
      }
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });
  return { cspViolations, consoleErrors, pageErrors };
}

async function seedWorkerFixtures(
  page: Page,
  preset: "empty" | "healthy" | "degraded" | "mixed_health" | "jobs_matrix" | "retry_suite",
): Promise<WorkerFixtureResult> {
  const resp = await page.request.post(`${BACKEND_E2E_URL}/__e2e__/worker-fixtures`, {
    data: { preset },
  });
  expect(resp.status()).toBe(200);
  return (await resp.json()) as WorkerFixtureResult;
}

async function loginWithPassword(
  page: Page,
  identifier: string,
  password: string,
  returnTo = "/admin",
): Promise<void> {
  await page.goto(`/auth?returnTo=${encodeURIComponent(returnTo)}`);
  await page.getByRole("tab", { name: "Password Login" }).click();
  await page.getByLabel("Email or +91 Mobile Number").fill(identifier);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign In with Password" }).click();
}

test.describe.serial("M004-3-3C Playwright Chromium Verification (TC-33C-01..09)", () => {
  test.afterAll(async ({ request }) => {
    await request.post(`${BACKEND_E2E_URL}/__e2e__/worker-fixtures`, {
      data: { preset: "empty" },
    });
  });

  test("TC-33C-01: Worker Health telemetry rendering (healthy, stale, degraded, empty, safe error)", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      // 1. Empty state -> overall_status: unavailable
      await seedWorkerFixtures(page, "empty");
      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      await expect(
        page.getByRole("heading", { name: "Background Worker Health & Queue Telemetry" }),
      ).toBeVisible();
      await expect(page.getByText("Overall Worker Status: Unavailable")).toBeVisible();
      await expect(
        page.getByText("No worker heartbeats recorded yet. Background processing may be offline."),
      ).toBeVisible();

      // 2. Healthy worker heartbeat -> overall_status: healthy
      await seedWorkerFixtures(page, "healthy");
      await page.getByRole("button", { name: "Refresh Worker Health" }).click();
      await expect(page.getByText("Overall Worker Status: Healthy")).toBeVisible();
      await expect(page.getByText("worker-e2e-healthy-1")).toBeVisible();
      await expect(page.getByText("State: healthy", { exact: true })).toBeVisible();
      await expect(page.getByText("AV Signatures: Fresh")).toBeVisible();

      // 3. Mixed healthy + degraded + stale workers -> overall_status: degraded + exact badges
      await seedWorkerFixtures(page, "mixed_health");
      await page.getByRole("button", { name: "Refresh Worker Health" }).click();
      await expect(page.getByText("Overall Worker Status: Degraded")).toBeVisible();
      await expect(page.getByText("worker-e2e-degraded-2")).toBeVisible();
      await expect(page.getByText("State: degraded", { exact: true })).toBeVisible();
      await expect(page.getByText("AV Signatures: Stale or Disabled")).toBeVisible();
      await expect(page.getByText("worker-e2e-stale-3")).toBeVisible();
      await expect(page.getByText("State: stale (Stale)")).toBeVisible();

      // 4. API 503 error handled safely without internal leakage
      await page.route("**/api/v1/admin/worker-health", async (route) => {
        await route.fulfill({
          status: 503,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "https://kishaan.in/problems/service-unavailable",
            title: "Service Unavailable",
            status: 503,
            detail: "Internal SQL traceback sqlite3.OperationalError leaked if unsanitized",
            instance: "/api/v1/admin/worker-health",
          }),
        });
      });
      await page.getByRole("button", { name: "Refresh Worker Health" }).click();
      await expect(
        page.getByText("Service temporarily unavailable while reading or auditing worker records."),
      ).toBeVisible();
      await expect(page.getByText(/OperationalError/i)).toHaveCount(0);
      await page.unroute("**/api/v1/admin/worker-health");

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-02: Worker job listing, pagination, filters, empty results, and payload/secret sanitization", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      const fixture = await seedWorkerFixtures(page, "jobs_matrix");
      const dlqJobId = fixture.job_ids["matrix_dlq_27"]!;

      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      await expect(
        page.getByRole("heading", { name: "Worker Jobs & DLQ Retry Workbench" }),
      ).toBeVisible();
      await expect(page.getByText("Showing 25 of 28 matching jobs (offset 0)")).toBeVisible();

      // Sensitive payload keys & secrets scrubbed; raw values never rendered in DOM
      await expect(page.locator("li", { hasText: dlqJobId })).toBeVisible();
      await expect(page.getByText("[AV_SCAN_TIMEOUT]")).toBeVisible();
      await expect(page.getByText(/\[REDACTED_URL\]/)).toBeVisible();
      await expect(page.getByText(/\[REDACTED_CREDENTIAL\]/)).toBeVisible();
      await expect(page.getByText(/secret-internal-bucket-leak-check/i)).toHaveCount(0);
      await expect(page.getByText(/top-secret-key-leak-check/i)).toHaveCount(0);
      await expect(page.getByText(/topsecretjwt123/i)).toHaveCount(0);
      await expect(page.getByText(/deadbeef/i)).toHaveCount(0);

      // Pagination works across Next Page / Previous Page
      await page.getByRole("button", { name: "Next Page" }).click();
      await expect(page.getByText("Showing 3 of 28 matching jobs (offset 25)")).toBeVisible();
      await page.getByRole("button", { name: "Previous Page" }).click();
      await expect(page.getByText("Showing 25 of 28 matching jobs (offset 0)")).toBeVisible();

      // Status filter: queued
      await page.getByLabel("Filter by Job Status").selectOption("queued");
      await expect(page.getByText("Showing 3 of 3 matching jobs (offset 0)")).toBeVisible();
      await expect(page.getByText("Status: queued").first()).toBeVisible();

      // Status filter: succeeded
      await page.getByLabel("Filter by Job Status").selectOption("succeeded");
      await expect(page.getByText("Showing 22 of 22 matching jobs (offset 0)")).toBeVisible();
      await expect(page.getByText("Status: succeeded").first()).toBeVisible();

      // Job Type filter: purge_r2_object + dead_letter
      await page.getByLabel("Filter by Job Status").selectOption("dead_letter");
      await page.getByLabel("Filter by Job Type").selectOption("purge_r2_object");
      await expect(page.getByText("Showing 2 of 2 matching jobs (offset 0)")).toBeVisible();
      await expect(page.getByText("Purge Reason: superseded_original").first()).toBeVisible();

      // Empty filter result
      await page.getByLabel("Filter by Job Type").selectOption("reconcile_storage");
      await expect(page.getByText("No worker jobs matched the selected filters.")).toBeVisible();

      // Safe 503 error state on Refresh Worker Jobs
      await page.route("**/api/v1/admin/worker-jobs*", async (route) => {
        await route.fulfill({
          status: 503,
          contentType: "application/problem+json",
          body: JSON.stringify({
            type: "https://kishaan.in/problems/service-unavailable",
            title: "Service Unavailable",
            status: 503,
            detail: "Raw PG connection string postgresql://user:pass@db/kishaan",
            instance: "/api/v1/admin/worker-jobs",
          }),
        });
      });
      await page.getByRole("button", { name: "Refresh Worker Jobs" }).click();
      await expect(
        page.getByText("Service temporarily unavailable while reading or auditing worker records."),
      ).toBeVisible();
      await expect(page.getByText(/postgresql:\/\//i)).toHaveCount(0);
      await page.unroute("**/api/v1/admin/worker-jobs*");

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-03: Successful dead-letter retry hits real ASGI backend, records audit, and updates UI", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      const fixture = await seedWorkerFixtures(page, "retry_suite");
      const eligibleJobId = fixture.job_ids["eligible_dlq"]!;
      const reasonText = "Transient AV timeout resolved during E2E test";

      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      const targetRow = page.locator("li", { hasText: eligibleJobId });
      await expect(targetRow).toBeVisible();
      await expect(targetRow.getByText("Status: dead_letter")).toBeVisible();

      await targetRow.getByRole("button", { name: "Retry Job" }).click();
      const dialog = page.getByRole("dialog", { name: "Confirm Audited Worker Job Retry" });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText(eligibleJobId)).toBeVisible();

      await dialog.getByLabel("Mandatory PII-Free Retry Reason").fill(reasonText);

      // Observe the real ASGI POST response (zero route interception/mocking)
      const retryResponsePromise = page.waitForResponse(
        (resp) =>
          resp.url().includes(`/api/v1/admin/worker-jobs/${eligibleJobId}/retry`) &&
          resp.request().method() === "POST",
      );
      await dialog.getByRole("button", { name: "Confirm Audited Retry" }).click();
      const retryResp = await retryResponsePromise;
      expect(retryResp.status()).toBe(200);
      const retryBody = (await retryResp.json()) as {
        job: { id: string; status: string; retryable: boolean };
        audit_record_id: string;
      };
      expect(retryBody.job.id).toBe(eligibleJobId);
      expect(retryBody.job.status).toBe("queued");
      expect(retryBody.job.retryable).toBe(false);
      expect(retryBody.audit_record_id).toBeTruthy();

      await expect(dialog).toHaveCount(0);
      await expect(
        page.getByText(
          new RegExp(
            `Retry requested for job ${eligibleJobId} \\(status: queued; audit ${retryBody.audit_record_id}\\)`,
          ),
        ),
      ).toBeVisible();

      // Job row transitions to queued & non-retryable, and immutable audit record appears
      const updatedRow = page.locator("li", { hasText: eligibleJobId });
      await expect(updatedRow.getByText("Status: queued")).toBeVisible();
      await expect(updatedRow.getByText("Attempts: 0/5")).toBeVisible();
      await expect(updatedRow.getByText("Not retryable")).toBeVisible();

      const auditEntry = page.locator("li", { hasText: reasonText });
      await expect(auditEntry).toContainText("worker_job_retry");
      await expect(auditEntry).toContainText(eligibleJobId);

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-04: Ineligible and domain-blocked retries fail closed with real 409 Conflict responses", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      const fixture = await seedWorkerFixtures(page, "retry_suite");
      const conflictJobs: Array<{ key: string; label: string }> = [
        { key: "deleted_dlq", label: "deleted storage object" },
        { key: "unverified_dlq", label: "unverified upload" },
        { key: "revoked_dlq", label: "revoked DPDP consent" },
        { key: "infected_dlq", label: "infected/quarantined object" },
        { key: "clean_dlq", label: "already verified clean state" },
        { key: "purge_dpo_dlq", label: "superseded_original without DPO approval" },
      ];
      const queuedJobId = fixture.job_ids["queued_ineligible"]!;

      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      // Non-DLQ queued job cannot be retried via UI controls
      const queuedRow = page.locator("li", { hasText: queuedJobId });
      await expect(queuedRow).toBeVisible();
      await expect(queuedRow.getByText("Not retryable")).toBeVisible();
      await expect(queuedRow.getByRole("button", { name: "Retry Job" })).toHaveCount(0);

      for (const candidate of conflictJobs) {
        const jobId = fixture.job_ids[candidate.key]!;
        const row = page.locator("li", { hasText: jobId });
        await expect(row, `Row missing for ${candidate.label}`).toBeVisible();
        await row.getByRole("button", { name: "Retry Job" }).click();

        const dialog = page.getByRole("dialog", { name: "Confirm Audited Worker Job Retry" });
        await expect(dialog).toBeVisible();
        await dialog
          .getByLabel("Mandatory PII-Free Retry Reason")
          .fill(`Compliance retry verification for ${candidate.label}`);

        const retryPromise = page.waitForResponse(
          (resp) =>
            resp.url().includes(`/api/v1/admin/worker-jobs/${jobId}/retry`) &&
            resp.request().method() === "POST",
        );
        await dialog.getByRole("button", { name: "Confirm Audited Retry" }).click();
        const resp = await retryPromise;
        expect(resp.status(), `Expected 409 Conflict for ${candidate.label}`).toBe(409);

        await expect(dialog.getByRole("alert")).toContainText(
          "Retry conflict: this job is no longer eligible or is protected by retention, legal-hold, quarantine, consent, or duplicate-job constraints.",
        );
        await dialog.getByRole("button", { name: "Cancel" }).click();
        await expect(dialog).toHaveCount(0);
        await expect(row.getByText("Status: dead_letter")).toBeVisible();
      }

      // Also verify queued job direct POST returns exact 409 Conflict from backend
      const adminLoginResp = await page.request.post("/api/v1/auth/login", {
        data: {
          identifier: "e2e-admin@kishaan.test",
          password: "AdminPass!2026",
        },
      });
      expect(adminLoginResp.status()).toBe(200);
      const adminToken = ((await adminLoginResp.json()) as { access_token: string }).access_token;
      const queuedRetryResp = await page.request.post(
        `/api/v1/admin/worker-jobs/${queuedJobId}/retry`,
        {
          headers: { Authorization: `Bearer ${adminToken}` },
          data: { reason: "Attempting invalid queued requeue" },
        },
      );
      expect(queuedRetryResp.status()).toBe(409);

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-05: Modal keyboard navigation, Tab/Shift+Tab focus trap, Escape/Cancel, and Refresh Jobs fallback", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      const fixture = await seedWorkerFixtures(page, "retry_suite");
      const eligibleJobId = fixture.job_ids["eligible_dlq"]!;

      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      // Filter strictly to dead_letter so successful retry removes originating trigger from DOM
      await page.getByLabel("Filter by Job Status").selectOption("dead_letter");
      const row = page.locator("li", { hasText: eligibleJobId });
      const triggerBtn = row.getByRole("button", { name: "Retry Job" });
      await expect(triggerBtn).toBeVisible();

      // Open via keyboard Enter
      await triggerBtn.focus();
      await page.keyboard.press("Enter");

      const dialog = page.getByRole("dialog", { name: "Confirm Audited Worker Job Retry" });
      await expect(dialog).toBeVisible();

      // Initial focus inside #dlq-retry-reason
      await expect(dialog.locator("#dlq-retry-reason")).toBeFocused();

      // Tab cycles through Cancel -> Confirm Audited Retry -> wraps back to #dlq-retry-reason
      await page.keyboard.press("Tab");
      await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(dialog.getByRole("button", { name: "Confirm Audited Retry" })).toBeFocused();
      await page.keyboard.press("Tab");
      await expect(dialog.locator("#dlq-retry-reason")).toBeFocused();

      // Shift+Tab cycles backward cleanly and stays inside dialog
      await page.keyboard.press("Shift+Tab");
      await expect(dialog.getByRole("button", { name: "Confirm Audited Retry" })).toBeFocused();
      const insideDialog = await page.evaluate(() => {
        const dlg = document.querySelector('[role="dialog"]');
        return Boolean(dlg && dlg.contains(document.activeElement));
      });
      expect(insideDialog).toBe(true);

      // Escape closes modal and restores focus to originating Retry Job trigger
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);
      await expect(triggerBtn).toBeFocused();

      // Cancel also restores focus to originating Retry Job trigger
      await triggerBtn.click();
      await expect(dialog).toBeVisible();
      await dialog.getByRole("button", { name: "Cancel" }).click();
      await expect(dialog).toHaveCount(0);
      await expect(triggerBtn).toBeFocused();

      // Complete retry while filtered to dead_letter -> originating trigger unmounts -> Refresh Worker Jobs receives focus
      await triggerBtn.click();
      await expect(dialog).toBeVisible();
      await dialog
        .getByLabel("Mandatory PII-Free Retry Reason")
        .fill("Verified post-retry Refresh Jobs fallback focus");
      await dialog.getByRole("button", { name: "Confirm Audited Retry" }).click();
      await expect(dialog).toHaveCount(0);
      const jobsRegion = page.getByRole("region", { name: "Worker Jobs & DLQ Retry Workbench" });
      await expect(jobsRegion.locator("li", { hasText: eligibleJobId })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Refresh Worker Jobs" })).toBeFocused();

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-06: Admin logout clears worker health, job list, retry dialog, and blocks API reuse", async ({
    browser,
    request,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      const fixture = await seedWorkerFixtures(page, "retry_suite");
      const eligibleJobId = fixture.job_ids["eligible_dlq"]!;

      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");

      await expect(page.getByText("Overall Worker Status: Degraded")).toBeVisible();
      await expect(page.locator("li", { hasText: eligibleJobId }).first()).toBeVisible();

      // Open retry modal to confirm open dialog state is also cleared on logout
      await page.locator("li", { hasText: eligibleJobId }).getByRole("button", { name: "Retry Job" }).click();
      await expect(page.getByRole("dialog", { name: "Confirm Audited Worker Job Retry" })).toBeVisible();

      // Sign out from a second tab in the same browser context
      const logoutTab = await context.newPage();
      await logoutTab.goto("/auth", { waitUntil: "networkidle" });
      await logoutTab.getByRole("main").getByRole("button", { name: "Sign Out" }).click();
      await expect(logoutTab.getByText(/Signed out cleanly across tabs/i)).toBeVisible();

      await expect(page.getByText("Authentication Required")).toBeVisible();
      await expect(page.getByText("Overall Worker Status: Degraded")).toHaveCount(0);
      await expect(page.getByText(eligibleJobId)).toHaveCount(0);
      await expect(page.getByRole("dialog")).toHaveCount(0);

      const postLogoutHealth = await request.get("/api/v1/admin/worker-health");
      expect(postLogoutHealth.status()).toBe(401);

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-07: Strict 401/403 authentication and administrator RBAC enforcement", async ({
    browser,
    request,
  }) => {
    // 1. Unauthenticated requests -> 401 Unauthorized
    const dummyId = "00000000-0000-4000-8000-000000000001";
    expect((await request.get("/api/v1/admin/worker-health")).status()).toBe(401);
    expect((await request.get("/api/v1/admin/worker-jobs")).status()).toBe(401);
    expect(
      (
        await request.post(`/api/v1/admin/worker-jobs/${dummyId}/retry`, {
          data: { reason: "Unauthorized retry check" },
        })
      ).status(),
    ).toBe(401);

    // 2. Authenticated farmer -> 403 Forbidden in /admin UI and across worker admin APIs
    const farmerCtx = await browser.newContext();
    const farmerPage = await farmerCtx.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(farmerPage);

    try {
      await seedWorkerFixtures(farmerPage, "retry_suite");
      await loginWithPassword(farmerPage, "e2e-farmer@kishaan.test", "FarmerPass!2026", "/admin");
      await farmerPage.waitForURL("**/admin");

      await expect(
        farmerPage.getByText(/403 Forbidden — Administrator Role Required/i),
      ).toBeVisible();
      await expect(
        farmerPage.getByRole("heading", { name: "Background Worker Health & Queue Telemetry" }),
      ).toHaveCount(0);

      // Verify Bearer token obtained via login is still rejected 403 on worker admin endpoints
      const loginResp = await farmerPage.request.post("/api/v1/auth/login", {
        data: {
          identifier: "e2e-farmer@kishaan.test",
          password: "FarmerPass!2026",
        },
      });
      expect(loginResp.status()).toBe(200);
      const tokenPayload = (await loginResp.json()) as { access_token: string };
      const authHeader = { Authorization: `Bearer ${tokenPayload.access_token}` };

      expect(
        (await farmerPage.request.get("/api/v1/admin/worker-health", { headers: authHeader })).status(),
      ).toBe(403);
      expect(
        (await farmerPage.request.get("/api/v1/admin/worker-jobs", { headers: authHeader })).status(),
      ).toBe(403);
      expect(
        (
          await farmerPage.request.post(`/api/v1/admin/worker-jobs/${dummyId}/retry`, {
            headers: authHeader,
            data: { reason: "Non-admin RBAC verification" },
          })
        ).status(),
      ).toBe(403);

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await farmerCtx.close();
    }
  });

  test("TC-33C-08: Frozen DocumentsVault manual Refresh Status transitions pending -> clean without page reload", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, pageErrors } = attachRuntimeMonitors(page);

    try {
      await loginWithPassword(
        page,
        "e2e-farmer@kishaan.test",
        "FarmerPass!2026",
        "/dashboard/documents",
      );
      await page.waitForURL("**/dashboard/documents");
      await expect(
        page.getByRole("heading", { name: /Private Document & KYC Vault/i }),
      ).toBeVisible();

      // Intercept external R2 presigned PUT URL to forward bytes into FakeR2
      await page.route("https://r2-e2e.kishaan.test/**", async (route) => {
        const req = route.request();
        const u = new URL(req.url());
        const parts = u.pathname.replace(/^\/+/, "").split("/");
        const bucket = parts[0]!;
        const key = parts.slice(1).join("/");
        await page.request.post(`${BACKEND_E2E_URL}/__e2e__/r2-put/${bucket}/${key}`, {
          data: req.postDataBuffer() ?? Buffer.alloc(0),
        });
        await route.fulfill({
          status: 200,
          headers: {
            "access-control-allow-origin": "http://127.0.0.1:3108",
            etag: '"e2e-refresh-etag"',
          },
        });
      });

      const samplePdf = Buffer.from("%PDF-1.4\n%E2E Refresh Status test\n%%EOF\n", "utf8");
      await page.getByLabel(/File \(JPEG/i).setInputFiles({
        name: "synthetic-refresh-fixture.pdf",
        mimeType: "application/pdf",
        buffer: samplePdf,
      });

      const initPromise = page.waitForResponse(
        (resp) =>
          resp.url().includes("/api/v1/storage/uploads") &&
          !resp.url().endsWith("/complete") &&
          resp.request().method() === "POST",
      );
      await page.getByRole("button", { name: "Upload Document" }).click();
      const { asset_id: uploadedAssetId } = (await (await initPromise).json()) as {
        asset_id: string;
      };

      const assetCard = page.locator("li", { hasText: "synthetic-refresh-fixture.pdf" }).first();
      await expect(assetCard.getByText("Scan Pending (Locked)")).toBeVisible();
      await expect(assetCard.getByText(/scan_status: pending/i)).toBeVisible();
      await expect(assetCard.getByRole("button", { name: "Download URL" })).toBeDisabled();

      // Track main-frame navigations to verify manual Refresh Status performs NO page reload
      let mainFrameNavigations = 0;
      page.on("framenavigated", (frame) => {
        if (frame === page.mainFrame()) {
          mainFrameNavigations += 1;
        }
      });

      // Mark scanned clean in harness without reloading the browser tab
      await page.request.post(`${BACKEND_E2E_URL}/__e2e__/scan-clean/${uploadedAssetId}`);

      const refreshBtn = page.getByRole("button", { name: "Refresh Status" });
      await expect(refreshBtn).toBeEnabled();
      await refreshBtn.click();

      await expect(page.getByText("Asset statuses refreshed cleanly.")).toBeVisible();
      await expect(assetCard.getByText("Clean & Verified")).toBeVisible();
      await expect(assetCard.getByText(/scan_status: clean/i)).toBeVisible();
      await expect(assetCard.getByRole("button", { name: "Download URL" })).toBeEnabled();
      expect(mainFrameNavigations).toBe(0);

      // Verify clean download + manual Refresh Status error state -> recovery
      await assetCard.getByRole("button", { name: "Download URL" }).click();
      await expect(page.getByText(/Signed attachment URL ready/i)).toBeVisible();

      await page.route("**/api/v1/storage/assets", async (route) => {
        if (route.request().method() === "GET") {
          await route.fulfill({
            status: 503,
            contentType: "application/problem+json",
            body: JSON.stringify({
              type: "https://kishaan.in/problems/service-unavailable",
              title: "Service Unavailable",
              status: 503,
              detail: "Simulated vault refresh outage.",
              instance: "/api/v1/storage/assets",
            }),
          });
          return;
        }
        await route.continue();
      });
      await page.getByRole("button", { name: "Refresh Status" }).click();
      await expect(
        page.getByText("Document storage telemetry is temporarily unavailable. Please try again shortly."),
      ).toBeVisible();
      await page.unroute("**/api/v1/storage/assets");

      // Cleanup synthetic uploaded asset
      await assetCard.getByRole("button", { name: "Delete" }).click();
      await expect(page.getByText("Asset deleted cleanly.")).toBeVisible();

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });

  test("TC-33C-09: Production nonce CSP enforcement, script nonces, and zero browser runtime/CSP errors", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const { cspViolations, consoleErrors, pageErrors } = attachRuntimeMonitors(page);

    try {
      await seedWorkerFixtures(page, "healthy");

      // Check /admin SSR response CSP header & nonces after admin login
      await loginWithPassword(page, "e2e-admin@kishaan.test", "AdminPass!2026", "/admin");
      await page.waitForURL("**/admin");
      await expect(page.getByText("Overall Worker Status: Healthy")).toBeVisible();

      const adminDocResponse = await page.goto("/admin", { waitUntil: "networkidle" });
      expect(adminDocResponse).not.toBeNull();
      expect(adminDocResponse!.status()).toBe(200);
      const adminCsp = adminDocResponse!.headers()["content-security-policy"] ?? "";
      const adminNonce = adminCsp.match(/'nonce-([^']+)'/)?.[1];
      const adminScriptSrc = adminCsp.match(/script-src[^;]*/)?.[0] ?? "";
      expect(adminNonce).toBeTruthy();
      expect(adminScriptSrc).toContain("'self'");
      expect(adminScriptSrc).toContain(`'nonce-${adminNonce}'`);
      expect(adminScriptSrc).toContain("'strict-dynamic'");
      expect(adminScriptSrc).not.toContain("'unsafe-inline'");
      expect(adminScriptSrc).not.toContain("'unsafe-eval'");

      // Check /dashboard/documents obtains a distinct per-response nonce
      const vaultDocResponse = await page.goto("/dashboard/documents", {
        waitUntil: "networkidle",
      });
      expect(vaultDocResponse).not.toBeNull();
      expect(vaultDocResponse!.status()).toBe(200);
      const vaultCsp = vaultDocResponse!.headers()["content-security-policy"] ?? "";
      const vaultNonce = vaultCsp.match(/'nonce-([^']+)'/)?.[1];
      const vaultScriptSrc = vaultCsp.match(/script-src[^;]*/)?.[0] ?? "";
      expect(vaultNonce).toBeTruthy();
      expect(vaultNonce).not.toBe(adminNonce);
      expect(vaultScriptSrc).toContain(`'nonce-${vaultNonce}'`);
      expect(vaultScriptSrc).not.toContain("'unsafe-inline'");
      expect(vaultCsp).toContain("object-src 'none'");
      expect(vaultCsp).not.toContain("'unsafe-eval'");

      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
      expect(consoleErrors).toEqual([]);
    } finally {
      await context.close();
    }
  });
});
