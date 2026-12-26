import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminConsole } from "@/features/admin/AdminConsole";
import { DocumentsVault } from "@/features/dashboard/DocumentsVault";
import { authSession } from "@/lib/api-client";
import { AuthProvider } from "@/lib/auth-context";

const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockPush,
  }),
}));

function makeJsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function makeProblemResponse(
  status: number,
  detail: string,
  instance = "/api/v1/admin/worker-jobs",
): Response {
  return new Response(
    JSON.stringify({
      type: `https://kishaan.in/problems/http-${status}`,
      title: `HTTP ${status}`,
      status,
      detail,
      instance,
    }),
    {
      status,
      headers: { "content-type": "application/problem+json" },
    },
  );
}

function seedAdminSession(userId = "usr-admin-1", roles: string[] = ["admin"]): void {
  authSession.setSession({
    access_token: `jwt-${userId}`,
    token_type: "bearer",
    expires_in_seconds: 900,
    user_id: userId,
    roles,
  });
}

function seedOwnerSession(userId = "usr-owner-1"): void {
  authSession.setSession({
    access_token: `jwt-${userId}`,
    token_type: "bearer",
    expires_in_seconds: 900,
    user_id: userId,
    roles: ["farmer"],
  });
}

function makeWorkerHealth(overrides: Record<string, unknown> = {}) {
  return {
    overall_status: "healthy",
    observed_at: "2026-12-23T06:00:00Z",
    stale_after_seconds: 90,
    av_max_signature_age_hours: 24,
    queue_counts: {
      queued: 2,
      leased: 1,
      succeeded: 10,
      failed: 1,
      dead_letter: 1,
      cancelled: 0,
      total: 15,
    },
    workers: [
      {
        worker_id: "worker-primary-1",
        status: "healthy",
        effective_status: "healthy",
        is_stale: false,
        started_at: "2026-12-23T05:00:00Z",
        last_heartbeat_at: "2026-12-23T05:59:50Z",
        last_reconcile_at: "2026-12-23T05:55:00Z",
        av_engine_version: "ClamAV 1.4.2",
        av_signature_date: "2026-12-23T04:00:00Z",
        av_freshness_ok: true,
        inflight_jobs: 1,
        version: "0.4.0",
      },
    ],
    ...overrides,
  };
}

function makeWorkerJob(overrides: Record<string, unknown> = {}) {
  return {
    id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1",
    job_type: "scan_and_sanitize_asset",
    status: "dead_letter",
    priority: 10,
    attempts: 5,
    max_attempts: 5,
    available_at: "2026-12-23T05:40:00Z",
    locked_until: null,
    worker_id: "worker-primary-1",
    last_error_code: "AV_TRANSIENT",
    last_error_detail: "ClamAV socket timed out after 30s",
    request_id: "req-job-001",
    target_asset_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2",
    purge_reason: null,
    retryable: true,
    created_at: "2026-12-23T05:30:00Z",
    updated_at: "2026-12-23T05:45:00Z",
    completed_at: null,
    ...overrides,
  };
}

describe("M004-3-3B AdminConsole Worker Health, Jobs, DLQ Retry, Accessibility & Async Tests", () => {
  beforeEach(() => {
    mockPush.mockReset();
    authSession.clearSession("LOGOUT", { broadcast: false });
    window.localStorage.clear();
  });

  it("renders worker health healthy, degraded/stale/unfresh-AV, unavailable/empty, loading, and safe error states", async () => {
    const originalFetch = globalThis.fetch;
    let healthMode:
      | "healthy"
      | "degraded"
      | "unavailable_empty"
      | "pending_loading"
      | "err_503"
      | "err_403"
      | "err_401" = "healthy";
    let resolvePendingHealth!: (res: Response) => void;

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        return makeJsonResponse({ items: [], limit: 25, offset: 0 });
      }
      if (url.startsWith("/api/v1/admin/worker-jobs")) {
        return makeJsonResponse({ items: [], limit: 25, offset: 0, total: 0 });
      }
      if (url === "/api/v1/admin/worker-health") {
        if (healthMode === "healthy") {
          return makeJsonResponse(makeWorkerHealth());
        }
        if (healthMode === "degraded") {
          return makeJsonResponse(
            makeWorkerHealth({
              overall_status: "degraded",
              workers: [
                {
                  worker_id: "worker-stale-2",
                  status: "healthy",
                  effective_status: "stale",
                  is_stale: true,
                  started_at: "2026-12-23T04:00:00Z",
                  last_heartbeat_at: "2026-12-23T05:00:00Z",
                  last_reconcile_at: null,
                  av_engine_version: null,
                  av_signature_date: null,
                  av_freshness_ok: false,
                  inflight_jobs: 0,
                  version: "0.4.0",
                },
              ],
            }),
          );
        }
        if (healthMode === "unavailable_empty") {
          return makeJsonResponse(
            makeWorkerHealth({
              overall_status: "unavailable",
              workers: [],
            }),
          );
        }
        if (healthMode === "pending_loading") {
          return new Promise<Response>((resolve) => {
            resolvePendingHealth = resolve;
          });
        }
        if (healthMode === "err_503") {
          return makeProblemResponse(503, "postgresql+asyncpg://raw:leak@internal-db/kishaan");
        }
        if (healthMode === "err_403") {
          return makeProblemResponse(403, "raw backend stack detail should not leak");
        }
        return makeProblemResponse(401, "raw jwt verification traceback should not leak");
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      seedAdminSession();
      render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      // Healthy state
      await waitFor(() => {
        expect(screen.getByText("Overall Worker Status: Healthy")).toBeInTheDocument();
      });
      expect(screen.getByText("worker-primary-1")).toBeInTheDocument();
      expect(screen.getByText("State: healthy")).toBeInTheDocument();
      expect(screen.getByText("AV Signatures: Fresh")).toBeInTheDocument();
      expect(screen.getByText("Total Jobs")).toBeInTheDocument();
      expect(screen.getByText("15")).toBeInTheDocument();

      // Degraded + stale heartbeat + AV Stale or Disabled
      healthMode = "degraded";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(screen.getByText("Overall Worker Status: Degraded")).toBeInTheDocument();
      });
      expect(screen.getByText("worker-stale-2")).toBeInTheDocument();
      expect(screen.getByText("State: stale (Stale)")).toBeInTheDocument();
      expect(screen.getByText("AV Signatures: Stale or Disabled")).toBeInTheDocument();

      // Unavailable + empty heartbeats
      healthMode = "unavailable_empty";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(screen.getByText("Overall Worker Status: Unavailable")).toBeInTheDocument();
      });
      expect(screen.getByText(/No worker heartbeats recorded yet/i)).toBeInTheDocument();

      // Error 503 hides raw DSN/exception string
      healthMode = "err_503";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(
          screen.getByText(/Service temporarily unavailable while reading or auditing worker records/i),
        ).toBeInTheDocument();
      });
      expect(screen.queryByText(/postgresql\+asyncpg/i)).not.toBeInTheDocument();

      // Error 403 hides raw detail
      healthMode = "err_403";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(
          screen.getByText(/Insufficient authorization: administrator role is required/i),
        ).toBeInTheDocument();
      });
      expect(screen.queryByText(/raw backend stack detail/i)).not.toBeInTheDocument();

      // Error 401 hides raw detail
      healthMode = "err_401";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(
          screen.getByText(/Authentication required or session expired/i),
        ).toBeInTheDocument();
      });
      expect(screen.queryByText(/raw jwt verification traceback/i)).not.toBeInTheDocument();

      // Loading state while workerHealth is cleared (workerHealth was cleared by error above)
      healthMode = "pending_loading";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Health" }));
      await waitFor(() => {
        expect(screen.getByText("Loading worker health telemetry...")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Refreshing Health..." })).toBeDisabled();
      });
      resolvePendingHealth(makeJsonResponse(makeWorkerHealth()));
      await waitFor(() => {
        expect(screen.getByText("Overall Worker Status: Healthy")).toBeInTheDocument();
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("filters and paginates worker jobs cleanly while excluding all forbidden sensitive fields", async () => {
    const originalFetch = globalThis.fetch;
    const seenJobUrls: string[] = [];

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        return makeJsonResponse({ items: [], limit: 25, offset: 0 });
      }
      if (url === "/api/v1/admin/worker-health") {
        return makeJsonResponse(makeWorkerHealth());
      }
      if (url.startsWith("/api/v1/admin/worker-jobs")) {
        seenJobUrls.push(url);
        const parsed = new URL(url, "http://127.0.0.1");
        const offset = Number(parsed.searchParams.get("offset") ?? "0");
        const status = parsed.searchParams.get("status");
        const jobType = parsed.searchParams.get("job_type");

        if (status === "dead_letter" && jobType === "purge_r2_object") {
          return makeJsonResponse({
            items: [
              makeWorkerJob({
                id: "dddddddd-dddd-4ddd-8ddd-ddddddddddd4",
                job_type: "purge_r2_object",
                status: "dead_letter",
                purge_reason: "superseded_original",
                target_asset_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee5",
                retryable: true,
                // Adversarial forbidden extras simulating overly permissive payload
                payload_json: { secret_field: "SENTINEL_PAYLOAD_SECRET" },
                bucket: "kishaan-secret-bucket",
                object_key: "quarantine/2026/12/secret-key.pdf",
                idempotency_key: "purge:kishaan-secret-bucket:secret-key",
                lease_token: "lease-tok-secret-999",
                original_filename: "aadhaar_front_secret.jpg",
                presigned_url: "https://r2-presigned.example/secret?X-Amz-Signature=sig999",
              }),
            ],
            limit: 25,
            offset: 0,
            total: 1,
          });
        }

        const pageItems = Array.from({ length: offset === 0 ? 25 : 2 }, (_, idx) =>
          makeWorkerJob({
            id: `11111111-1111-4111-8111-0000000000${String(offset + idx).padStart(2, "0")}`,
            retryable: idx === 0,
            status: idx === 0 ? "dead_letter" : "succeeded",
            payload_json: { nested: "SENTINEL_PAYLOAD_SECRET" },
            bucket: "kishaan-secret-bucket",
            object_key: "private/secret/object.pdf",
            idempotency_key: "idemp-secret-key",
            lease_token: "lease-token-secret",
            original_filename: "secret_deed.pdf",
            download_url: "https://r2-presigned.example/secret?X-Amz-Signature=sig999",
          }),
        );
        return makeJsonResponse({
          items: pageItems,
          limit: 25,
          offset,
          total: 27,
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      seedAdminSession();
      const { container } = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText(/Showing 25 of 27 matching jobs \(offset 0\)/i)).toBeInTheDocument();
      });
      expect(seenJobUrls[0]).toBe("/api/v1/admin/worker-jobs?limit=25&offset=0");
      expect(screen.getByRole("button", { name: "Previous Page" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Next Page" })).toBeEnabled();

      // Next page -> offset=25
      fireEvent.click(screen.getByRole("button", { name: "Next Page" }));
      await waitFor(() => {
        expect(screen.getByText(/Showing 2 of 27 matching jobs \(offset 25\)/i)).toBeInTheDocument();
      });
      expect(seenJobUrls[1]).toBe("/api/v1/admin/worker-jobs?limit=25&offset=25");
      expect(screen.getByRole("button", { name: "Next Page" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Previous Page" })).toBeEnabled();

      // Filter by status & job_type resets offset to 0
      fireEvent.change(screen.getByLabelText("Filter by Job Status"), {
        target: { value: "dead_letter" },
      });
      fireEvent.change(screen.getByLabelText("Filter by Job Type"), {
        target: { value: "purge_r2_object" },
      });

      await waitFor(() => {
        expect(screen.getByText(/Purge Reason: superseded_original/i)).toBeInTheDocument();
      });
      expect(seenJobUrls[seenJobUrls.length - 1]).toBe(
        "/api/v1/admin/worker-jobs?limit=25&offset=0&status=dead_letter&job_type=purge_r2_object",
      );

      // Strict exclusion verification against injected forbidden fields
      const html = container.innerHTML;
      for (const forbidden of [
        "SENTINEL_PAYLOAD_SECRET",
        "kishaan-secret-bucket",
        "quarantine/2026/12/secret-key.pdf",
        "private/secret/object.pdf",
        "purge:kishaan-secret-bucket:secret-key",
        "idemp-secret-key",
        "lease-tok-secret-999",
        "lease-token-secret",
        "aadhaar_front_secret.jpg",
        "secret_deed.pdf",
        "https://r2-presigned.example/secret",
        "X-Amz-Signature=sig999",
      ]) {
        expect(html).not.toContain(forbidden);
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("enforces DLQ retry eligibility, confirmation dialog accessibility/focus trap, PII guard, duplicate protection, and error codes", async () => {
    const originalFetch = globalThis.fetch;
    type RetryMode =
      | "pending_success"
      | "err_401"
      | "err_403"
      | "err_404"
      | "err_409"
      | "err_422"
      | "err_503";
    let retryRequests = 0;
    let retryBehavior: RetryMode = "err_409";
    let jobRetried = false;
    let resolveRetry!: (res: Response) => void;
    let healthCalls = 0;
    let jobsCalls = 0;
    let auditCalls = 0;

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        auditCalls += 1;
        return makeJsonResponse({ items: [], limit: 25, offset: 0 });
      }
      if (url === "/api/v1/admin/worker-health") {
        healthCalls += 1;
        return makeJsonResponse(makeWorkerHealth());
      }
      if (url.startsWith("/api/v1/admin/worker-jobs") && (init?.method ?? "GET") === "GET") {
        jobsCalls += 1;
        return makeJsonResponse({
          items: [
            makeWorkerJob({
              id: "job-retryable-1",
              status: jobRetried ? "queued" : "dead_letter",
              attempts: jobRetried ? 0 : 5,
              retryable: !jobRetried,
            }),
            makeWorkerJob({
              id: "job-locked-status-flag",
              status: "dead_letter",
              // Explicitly tests frontend gating strictly checks retryable === true
              retryable: false,
            }),
            makeWorkerJob({
              id: "job-queued-2",
              status: "queued",
              attempts: 0,
              retryable: false,
            }),
          ],
          limit: 25,
          offset: 0,
          total: 3,
        });
      }
      if (url === "/api/v1/admin/worker-jobs/job-retryable-1/retry" && init?.method === "POST") {
        retryRequests += 1;
        if (retryBehavior === "pending_success") {
          return new Promise<Response>((resolve) => {
            resolveRetry = resolve;
          });
        }
        const statusMap: Record<string, number> = {
          err_401: 401,
          err_403: 403,
          err_404: 404,
          err_409: 409,
          err_422: 422,
          err_503: 503,
        };
        const code = statusMap[retryBehavior] ?? 500;
        return makeProblemResponse(code, `INTERNAL_RAW_LEAK_${code}`);
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      seedAdminSession();
      render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("job-retryable-1")).toBeInTheDocument();
      });

      // Only retryable=true renders Retry Job button; others render "Not retryable"
      const retryButtons = screen.getAllByRole("button", { name: "Retry Job" });
      expect(retryButtons).toHaveLength(1);
      expect(screen.getAllByText("Not retryable")).toHaveLength(2);

      // Opening dialog focuses #dlq-retry-reason & triggers 0 POST requests
      const triggerBtn = retryButtons[0]!;
      fireEvent.click(triggerBtn);
      const dialog = screen.getByRole("dialog");
      expect(dialog).toHaveAttribute("aria-modal", "true");
      expect(within(dialog).getByText(/does not guarantee job completion/i)).toBeInTheDocument();
      expect(document.activeElement).toBe(screen.getByLabelText("Mandatory PII-Free Retry Reason"));
      expect(retryRequests).toBe(0);

      // Tab / Shift+Tab focus trap inside confirmation dialog
      const reasonInput = screen.getByLabelText("Mandatory PII-Free Retry Reason");
      const cancelBtn = within(dialog).getByRole("button", { name: "Cancel" });
      const confirmBtn = within(dialog).getByRole("button", { name: "Confirm Audited Retry" });

      reasonInput.focus();
      fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
      expect(document.activeElement).toBe(confirmBtn);

      fireEvent.keyDown(window, { key: "Tab" });
      expect(document.activeElement).toBe(reasonInput);

      // Escape cancels and restores focus to triggering Retry Job button
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(document.activeElement).toBe(triggerBtn);

      // Re-open, test Cancel button focus restoration
      fireEvent.click(triggerBtn);
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(document.activeElement).toBe(triggerBtn);

      // Re-open & validate reason / PII guard
      fireEvent.click(triggerBtn);
      const activeReason = screen.getByLabelText("Mandatory PII-Free Retry Reason");
      fireEvent.change(activeReason, { target: { value: "abc" } });
      fireEvent.click(screen.getByRole("button", { name: "Confirm Audited Retry" }));
      expect(
        screen.getByText(/Administrative reason must be at least 5 non-whitespace characters/i),
      ).toBeInTheDocument();
      expect(retryRequests).toBe(0);

      fireEvent.change(activeReason, { target: { value: "Contact farmer@kishaan.in" } });
      fireEvent.click(screen.getByRole("button", { name: "Confirm Audited Retry" }));
      expect(screen.getByText(/Direct PII/i)).toBeInTheDocument();
      expect(retryRequests).toBe(0);

      // Valid reason -> test 401, 403, 404, 409, 422, 503 safe error mapping
      fireEvent.change(activeReason, {
        target: { value: "Transient AV socket failure resolved; requeue asset scan" },
      });

      const expectedErrorChecks: Array<[RetryMode, RegExp, string]> = [
        ["err_401", /Authentication required or session expired/i, "INTERNAL_RAW_LEAK_401"],
        ["err_403", /Insufficient authorization: administrator role is required/i, "INTERNAL_RAW_LEAK_403"],
        ["err_404", /Target worker job was not found/i, "INTERNAL_RAW_LEAK_404"],
        ["err_409", /Retry conflict: this job is no longer eligible/i, "INTERNAL_RAW_LEAK_409"],
        ["err_422", /Request validation failed/i, "INTERNAL_RAW_LEAK_422"],
        ["err_503", /Service temporarily unavailable/i, "INTERNAL_RAW_LEAK_503"],
      ];

      for (const [mode, regex, forbiddenLeak] of expectedErrorChecks) {
        retryBehavior = mode;
        fireEvent.click(screen.getByRole("button", { name: "Confirm Audited Retry" }));
        await waitFor(() => {
          expect(within(screen.getByRole("dialog")).getByRole("alert")).toHaveTextContent(regex);
        });
        expect(screen.queryByText(new RegExp(forbiddenLeak))).not.toBeInTheDocument();
      }

      // Pending retry blocks duplicate submits; 200 OK refreshes lists & focuses Refresh Worker Jobs
      const callsBefore = { retryRequests, healthCalls, jobsCalls, auditCalls };
      retryBehavior = "pending_success";
      const formEl = screen.getByRole("dialog").querySelector("form")!;
      fireEvent.submit(formEl);
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Submitting Retry..." })).toBeDisabled();
        expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" })).toBeDisabled();
      });
      // Attempt duplicate submit & Escape while pending
      fireEvent.submit(formEl);
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      expect(retryRequests).toBe(callsBefore.retryRequests + 1);

      jobRetried = true;
      resolveRetry(
        makeJsonResponse({
          job: makeWorkerJob({ id: "job-retryable-1", status: "queued", attempts: 0, retryable: false }),
          audit_record_id: "audit-retry-999",
        }),
      );

      await waitFor(() => {
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        expect(
          screen.getByText(/Retry requested for job job-retryable-1.*audit audit-retry-999.*not completed yet/i),
        ).toBeInTheDocument();
      });
      await waitFor(() => {
        expect(jobsCalls).toBe(callsBefore.jobsCalls + 1);
        expect(healthCalls).toBe(callsBefore.healthCalls + 1);
        expect(auditCalls).toBe(callsBefore.auditCalls + 1);
      });

      // Trigger button unmounted because job is now queued/not retryable -> persistent focus fallback
      await waitFor(() => {
        expect(document.activeElement).toBe(
          screen.getByRole("button", { name: "Refresh Worker Jobs" }),
        );
      });
      expect(cancelBtn).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("isolates parallel channel AbortControllers and wipes worker/DLQ DOM on filter race, logout, role loss, and session swap", async () => {
    const originalFetch = globalThis.fetch;
    const signals: {
      audit: AbortSignal[];
      health: AbortSignal[];
      jobs: AbortSignal[];
    } = {
      audit: [],
      health: [],
      jobs: [],
    };
    let resolveAudit1!: (res: Response) => void;
    let resolveHealth1!: (res: Response) => void;
    let resolveJobs1!: (res: Response) => void;
    let resolveJobsFiltered!: (res: Response) => void;
    let jobsPhase: "initial" | "slow_filter" | "immediate_admin2" = "initial";

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/audit-logs")) {
        if (init?.signal) signals.audit.push(init.signal);
        if (jobsPhase === "immediate_admin2") {
          return makeJsonResponse({ items: [], limit: 25, offset: 0 });
        }
        return new Promise<Response>((resolve) => {
          resolveAudit1 = resolve;
        });
      }
      if (url === "/api/v1/admin/worker-health") {
        if (init?.signal) signals.health.push(init.signal);
        if (jobsPhase === "immediate_admin2") {
          return makeJsonResponse(
            makeWorkerHealth({
              workers: [
                {
                  worker_id: "ADMIN2-ACTIVE-WORKER",
                  status: "healthy",
                  effective_status: "healthy",
                  is_stale: false,
                  started_at: "2026-12-23T05:00:00Z",
                  last_heartbeat_at: "2026-12-23T06:00:00Z",
                  last_reconcile_at: null,
                  av_engine_version: null,
                  av_signature_date: null,
                  av_freshness_ok: true,
                  inflight_jobs: 0,
                  version: "0.4.0",
                },
              ],
            }),
          );
        }
        return new Promise<Response>((resolve) => {
          resolveHealth1 = resolve;
        });
      }
      if (url.startsWith("/api/v1/admin/worker-jobs")) {
        if (init?.signal) signals.jobs.push(init.signal);
        if (jobsPhase === "slow_filter") {
          return new Promise<Response>((resolve) => {
            resolveJobsFiltered = resolve;
          });
        }
        if (jobsPhase === "immediate_admin2") {
          return makeJsonResponse({
            items: [makeWorkerJob({ id: "ADMIN2-JOB-VISIBLE" })],
            limit: 25,
            offset: 0,
            total: 1,
          });
        }
        return new Promise<Response>((resolve) => {
          resolveJobs1 = resolve;
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      // 1. Parallel initial mount isolation (channels must NOT abort one another)
      seedAdminSession("usr-admin-1");
      const view = render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(typeof resolveAudit1).toBe("function");
        expect(typeof resolveHealth1).toBe("function");
        expect(typeof resolveJobs1).toBe("function");
      });
      expect(signals.audit[0]?.aborted).toBe(false);
      expect(signals.health[0]?.aborted).toBe(false);
      expect(signals.jobs[0]?.aborted).toBe(false);

      // Resolve out of order -> all three render
      resolveJobs1(
        makeJsonResponse({
          items: [makeWorkerJob({ id: "INITIAL-JOB-1" })],
          limit: 25,
          offset: 0,
          total: 1,
        }),
      );
      resolveHealth1(makeJsonResponse(makeWorkerHealth()));
      resolveAudit1(makeJsonResponse({ items: [], limit: 25, offset: 0 }));

      await waitFor(() => {
        expect(screen.getByText("INITIAL-JOB-1")).toBeInTheDocument();
        expect(screen.getByText("worker-primary-1")).toBeInTheDocument();
      });

      // 2. Filter race + Admin 1 -> Admin 2 session swap aborts pending request & drops stale response
      jobsPhase = "slow_filter";
      fireEvent.change(screen.getByLabelText("Filter by Job Status"), {
        target: { value: "failed" },
      });
      await waitFor(() => {
        expect(typeof resolveJobsFiltered).toBe("function");
      });

      jobsPhase = "immediate_admin2";
      seedAdminSession("usr-admin-2");
      await waitFor(() => {
        expect(screen.getByText("ADMIN2-JOB-VISIBLE")).toBeInTheDocument();
        expect(screen.getByText("ADMIN2-ACTIVE-WORKER")).toBeInTheDocument();
      });
      expect(signals.jobs[1]?.aborted).toBe(true);

      // Resolve stale Admin 1 filter response -> dropped
      resolveJobsFiltered(
        makeJsonResponse({
          items: [makeWorkerJob({ id: "STALE-ADMIN1-FILTER-LEAK" })],
          limit: 25,
          offset: 0,
          total: 1,
        }),
      );
      await Promise.resolve();
      expect(screen.queryByText("STALE-ADMIN1-FILTER-LEAK")).not.toBeInTheDocument();
      expect(screen.getByText("ADMIN2-JOB-VISIBLE")).toBeInTheDocument();

      // 3. Role loss wipes worker health & jobs immediately
      authSession.setSession({
        access_token: "downgraded-jwt",
        token_type: "bearer",
        expires_in_seconds: 900,
        user_id: "usr-admin-2",
        roles: ["farmer"],
      });
      await waitFor(() => {
        expect(screen.getByText(/403 Forbidden — Administrator Role Required/i)).toBeInTheDocument();
      });
      expect(screen.queryByText("ADMIN2-JOB-VISIBLE")).not.toBeInTheDocument();
      expect(screen.queryByText("ADMIN2-ACTIVE-WORKER")).not.toBeInTheDocument();
      view.unmount();

      // 4. Logout mid-flight with open retry dialog clears all telemetry, dialog, and drops late responses
      jobsPhase = "immediate_admin2";
      seedAdminSession("usr-admin-3");
      render(
        <AuthProvider>
          <AdminConsole />
        </AuthProvider>,
      );
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Retry Job" })).toBeInTheDocument();
      });
      fireEvent.click(screen.getByRole("button", { name: "Retry Job" }));
      expect(screen.getByRole("dialog")).toBeInTheDocument();

      jobsPhase = "slow_filter";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Worker Jobs" }));
      await waitFor(() => {
        expect(typeof resolveJobsFiltered).toBe("function");
      });

      authSession.clearSession("LOGOUT", { broadcast: false });
      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(screen.queryByText("ADMIN2-JOB-VISIBLE")).not.toBeInTheDocument();

      resolveJobsFiltered(
        makeJsonResponse({
          items: [makeWorkerJob({ id: "STALE-AFTER-LOGOUT-LEAK" })],
          limit: 25,
          offset: 0,
          total: 1,
        }),
      );
      await Promise.resolve();
      expect(screen.queryByText("STALE-AFTER-LOGOUT-LEAK")).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("M004-3-3B DocumentsVault Scan UX, Fail-Closed Eligibility & Manual Refresh Tests", () => {
  beforeEach(() => {
    mockPush.mockReset();
    authSession.clearSession("LOGOUT", { broadcast: false });
    window.localStorage.clear();
  });

  it("renders accurate badges and enforces fail-closed download eligibility across all scan and image states", async () => {
    const originalFetch = globalThis.fetch;
    const vaultAssets = [
      {
        asset_id: "a-pending",
        category: "land_ownership_document",
        original_filename: "pending_doc.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "pending",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-not-scanned",
        category: "agricultural_document",
        original_filename: "not_scanned_doc.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "not_scanned",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-clean-pdf",
        category: "land_ownership_document",
        original_filename: "clean_doc.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "clean",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-clean-img-unstripped",
        category: "farmer_profile_image",
        original_filename: "unstripped_avatar.jpg",
        declared_content_type: "image/jpeg",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "clean",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-clean-img-stripped",
        category: "crop_farm_photo",
        original_filename: "stripped_farm.webp",
        declared_content_type: "image/webp",
        upload_status: "verified",
        verification_status: "admin_verified",
        scan_status: "clean",
        metadata_stripped: true,
        legal_hold: true,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-infected",
        category: "general_attachment",
        original_filename: "infected_payload.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "quarantined",
        scan_status: "infected",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-failed",
        category: "general_attachment",
        original_filename: "failed_scan.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "failed",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-incomplete",
        category: "general_attachment",
        original_filename: "initiated_upload.pdf",
        declared_content_type: "application/pdf",
        upload_status: "initiated",
        verification_status: "pending",
        scan_status: "clean",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
      {
        asset_id: "a-unknown",
        category: "general_attachment",
        original_filename: "mystery_state.pdf",
        declared_content_type: "application/pdf",
        upload_status: "verified",
        verification_status: "signature_verified",
        scan_status: "mystery_backend_value",
        metadata_stripped: false,
        legal_hold: false,
        declared_size_bytes: 100,
      },
    ];

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url === "/api/v1/storage/assets") {
        return makeJsonResponse({ items: vaultAssets, limit: 20, offset: 0, total: 9 });
      }
      if (url === "/api/v1/storage/assets/a-clean-pdf/download-url") {
        return makeJsonResponse({
          asset_id: "a-clean-pdf",
          download_url: "https://r2-secret.example/private/secret?X-Amz-Signature=topsecret123",
          expires_in_seconds: 90,
          expires_at: "2026-12-23T06:05:00Z",
          content_disposition: "attachment",
        });
      }
      return new Response("Not Found", { status: 404 });
    };

    try {
      seedOwnerSession();
      const { container } = render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("pending_doc.pdf")).toBeInTheDocument();
      });

      const downloadBtns = screen.getAllByRole("button", { name: "Download URL" });
      expect(downloadBtns).toHaveLength(9);
      // Only a-clean-pdf (index 2) and a-clean-img-stripped (index 4) are downloadable
      expect(downloadBtns[0]).toBeDisabled();
      expect(downloadBtns[1]).toBeDisabled();
      expect(downloadBtns[2]).toBeEnabled();
      expect(downloadBtns[3]).toBeDisabled();
      expect(downloadBtns[4]).toBeEnabled();
      expect(downloadBtns[5]).toBeDisabled();
      expect(downloadBtns[6]).toBeDisabled();
      expect(downloadBtns[7]).toBeDisabled();
      expect(downloadBtns[8]).toBeDisabled();

      expect(screen.getAllByText("Scan Pending (Locked)")).toHaveLength(2);
      expect(screen.getByText("Clean & Verified")).toBeInTheDocument();
      expect(screen.getByText("Sanitizing Image Metadata (Locked)")).toBeInTheDocument();
      expect(screen.getByText("Clean & Metadata Stripped")).toBeInTheDocument();
      expect(screen.getByText("Quarantined (Threat Blocked)")).toBeInTheDocument();
      expect(screen.getByText("Scan Failed (Locked)")).toBeInTheDocument();
      expect(screen.getByText("Verification Incomplete (Locked)")).toBeInTheDocument();
      expect(screen.getByText("Unverified Status (Locked)")).toBeInTheDocument();
      expect(screen.getByText("LEGAL HOLD")).toBeInTheDocument();

      // Presigned download_url must never render in DOM text
      fireEvent.click(downloadBtns[2]!);
      await waitFor(() => {
        expect(screen.getByText("Signed attachment URL ready (expires in 90s).")).toBeInTheDocument();
      });
      expect(container.innerHTML).not.toContain("topsecret123");
      expect(container.innerHTML).not.toContain("https://r2-secret.example");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("handles manual Refresh Status transitions, duplicate clicks, error recovery, and abort/logout cancellation", async () => {
    const originalFetch = globalThis.fetch;
    let mode: "initial_pending" | "err_503" | "pending_refresh" | "clean_ready" = "initial_pending";
    let assetRequests = 0;
    const seenSignals: AbortSignal[] = [];
    let resolveSlowRefresh!: (res: Response) => void;

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url === "/api/v1/storage/assets") {
        assetRequests += 1;
        if (init?.signal) seenSignals.push(init.signal);
        if (mode === "err_503") {
          return makeProblemResponse(503, "internal redis traceback", url);
        }
        if (mode === "pending_refresh") {
          return new Promise<Response>((resolve) => {
            resolveSlowRefresh = resolve;
          });
        }
        return makeJsonResponse({
          items: [
            {
              asset_id: "img-refresh-1",
              category: "farmer_profile_image",
              original_filename: "avatar.png",
              declared_content_type: "image/png",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: mode === "clean_ready" ? "clean" : "pending",
              metadata_stripped: mode === "clean_ready",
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
      seedOwnerSession();
      render(
        <AuthProvider>
          <DocumentsVault />
        </AuthProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText("Scan Pending (Locked)")).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: "Download URL" })).toBeDisabled();

      // 503 failure surfaces safe error cleanly
      mode = "err_503";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Status" }));
      await waitFor(() => {
        expect(
          screen.getByText(/Document storage telemetry is temporarily unavailable/i),
        ).toBeInTheDocument();
      });
      expect(screen.queryByText(/internal redis traceback/i)).not.toBeInTheDocument();

      // Slow refresh blocks duplicate clicks; clean resolution transitions pending -> clean & clears error
      mode = "pending_refresh";
      const callsBeforePending = assetRequests;
      fireEvent.click(screen.getByRole("button", { name: "Refresh Status" }));
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Refreshing Status..." })).toBeDisabled();
      });
      fireEvent.click(screen.getByRole("button", { name: "Refreshing Status..." }));
      expect(assetRequests).toBe(callsBeforePending + 1);

      resolveSlowRefresh(
        makeJsonResponse({
          items: [
            {
              asset_id: "img-refresh-1",
              category: "farmer_profile_image",
              original_filename: "avatar.png",
              declared_content_type: "image/png",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: "clean",
              metadata_stripped: true,
              legal_hold: false,
              declared_size_bytes: 512,
            },
          ],
          limit: 20,
          offset: 0,
          total: 1,
        }),
      );

      await waitFor(() => {
        expect(screen.getByText("Asset statuses refreshed cleanly.")).toBeInTheDocument();
        expect(screen.getByText("Clean & Metadata Stripped")).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: "Download URL" })).toBeEnabled();
      expect(
        screen.queryByText(/Document storage telemetry is temporarily unavailable/i),
      ).not.toBeInTheDocument();

      // Logout mid-refresh aborts in-flight request, clears assets, and drops stale response
      mode = "pending_refresh";
      fireEvent.click(screen.getByRole("button", { name: "Refresh Status" }));
      await waitFor(() => {
        expect(typeof resolveSlowRefresh).toBe("function");
      });
      const latestSignal = seenSignals[seenSignals.length - 1];
      authSession.clearSession("LOGOUT", { broadcast: false });

      await waitFor(() => {
        expect(screen.getByText("Authentication Required")).toBeInTheDocument();
      });
      expect(latestSignal?.aborted).toBe(true);
      expect(screen.queryByText("avatar.png")).not.toBeInTheDocument();

      resolveSlowRefresh(
        makeJsonResponse({
          items: [
            {
              asset_id: "img-stale-leak",
              category: "farmer_profile_image",
              original_filename: "STALE_LOGOUT_AVATAR.png",
              declared_content_type: "image/png",
              upload_status: "verified",
              verification_status: "signature_verified",
              scan_status: "clean",
              metadata_stripped: true,
              legal_hold: false,
              declared_size_bytes: 512,
            },
          ],
          limit: 20,
          offset: 0,
          total: 1,
        }),
      );
      await Promise.resolve();
      expect(screen.queryByText("STALE_LOGOUT_AVATAR.png")).not.toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
