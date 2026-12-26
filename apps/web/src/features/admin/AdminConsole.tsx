"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { AdminMarketplaceGovernance } from "@/features/admin/AdminMarketplaceGovernance";
import { validateAdminReasonClient } from "@/features/admin/pii-guard";
import { ApiProblemError, apiFetch, authSession } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

interface AuditRecord {
  id: string;
  actor_user_id: string;
  action: string;
  target_entity: string;
  target_id: string;
  reason: string;
  created_at: string;
}

type WorkerOverallStatus = "healthy" | "degraded" | "unavailable";
type WorkerJobStatusFilter =
  | "all"
  | "dead_letter"
  | "failed"
  | "queued"
  | "leased"
  | "succeeded"
  | "cancelled";
type WorkerJobTypeFilter =
  | "all"
  | "scan_and_sanitize_asset"
  | "purge_r2_object"
  | "reconcile_storage"
  | "relay_outbox";

interface WorkerQueueCounts {
  queued: number;
  leased: number;
  succeeded: number;
  failed: number;
  dead_letter: number;
  cancelled: number;
  total: number;
}

interface WorkerHeartbeatSummary {
  worker_id: string;
  status: string;
  effective_status: string;
  is_stale: boolean;
  started_at: string;
  last_heartbeat_at: string;
  last_reconcile_at: string | null;
  av_engine_version: string | null;
  av_signature_date: string | null;
  av_freshness_ok: boolean;
  inflight_jobs: number;
  version: string;
}

interface WorkerHealthData {
  overall_status: WorkerOverallStatus;
  observed_at: string;
  stale_after_seconds: number;
  av_max_signature_age_hours: number;
  queue_counts: WorkerQueueCounts;
  workers: WorkerHeartbeatSummary[];
}

interface WorkerJobSummary {
  id: string;
  job_type: string;
  status: string;
  priority: number;
  attempts: number;
  max_attempts: number;
  available_at: string;
  locked_until: string | null;
  worker_id: string | null;
  last_error_code: string | null;
  last_error_detail: string | null;
  request_id: string | null;
  target_asset_id: string | null;
  purge_reason: string | null;
  retryable: boolean;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

interface WorkerJobListResponse {
  items: WorkerJobSummary[];
  limit: number;
  offset: number;
  total: number;
}

interface WorkerJobRetryResponse {
  job: WorkerJobSummary;
  audit_record_id: string;
}

const WORKER_JOBS_PAGE_LIMIT = 25;

function projectSafeWorkerHealth(raw: WorkerHealthData): WorkerHealthData {
  return {
    overall_status: raw.overall_status,
    observed_at: raw.observed_at,
    stale_after_seconds: raw.stale_after_seconds,
    av_max_signature_age_hours: raw.av_max_signature_age_hours,
    queue_counts: {
      queued: raw.queue_counts.queued,
      leased: raw.queue_counts.leased,
      succeeded: raw.queue_counts.succeeded,
      failed: raw.queue_counts.failed,
      dead_letter: raw.queue_counts.dead_letter,
      cancelled: raw.queue_counts.cancelled,
      total: raw.queue_counts.total,
    },
    workers: Array.isArray(raw.workers)
      ? raw.workers.map((w) => ({
          worker_id: w.worker_id,
          status: w.status,
          effective_status: w.effective_status,
          is_stale: Boolean(w.is_stale),
          started_at: w.started_at,
          last_heartbeat_at: w.last_heartbeat_at,
          last_reconcile_at: w.last_reconcile_at ?? null,
          av_engine_version: w.av_engine_version ?? null,
          av_signature_date: w.av_signature_date ?? null,
          av_freshness_ok: Boolean(w.av_freshness_ok),
          inflight_jobs: w.inflight_jobs,
          version: w.version,
        }))
      : [],
  };
}

function projectSafeWorkerJob(raw: WorkerJobSummary): WorkerJobSummary {
  return {
    id: raw.id,
    job_type: raw.job_type,
    status: raw.status,
    priority: raw.priority,
    attempts: raw.attempts,
    max_attempts: raw.max_attempts,
    available_at: raw.available_at,
    locked_until: raw.locked_until ?? null,
    worker_id: raw.worker_id ?? null,
    last_error_code: raw.last_error_code ?? null,
    last_error_detail: raw.last_error_detail ?? null,
    request_id: raw.request_id ?? null,
    target_asset_id: raw.target_asset_id ?? null,
    purge_reason: raw.purge_reason ?? null,
    retryable: raw.retryable === true,
    created_at: raw.created_at,
    updated_at: raw.updated_at,
    completed_at: raw.completed_at ?? null,
  };
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatSafeWorkerError(err: unknown, fallback: string): string {
  if (err instanceof ApiProblemError) {
    switch (err.problem.status) {
      case 401:
        return "Authentication required or session expired. Sign in again to continue.";
      case 403:
        return "Insufficient authorization: administrator role is required.";
      case 404:
        return "Target worker job was not found.";
      case 409:
        return "Retry conflict: this job is no longer eligible or is protected by retention, legal-hold, quarantine, consent, or duplicate-job constraints.";
      case 422:
        return "Request validation failed: check filter values and ensure the reason is at least 5 characters without PII.";
      case 503:
        return "Service temporarily unavailable while reading or auditing worker records.";
      default:
        return fallback;
    }
  }
  return fallback;
}

function getHealthBadgePresentation(status: WorkerOverallStatus): {
  label: string;
  classes: string;
} {
  switch (status) {
    case "healthy":
      return {
        label: "Healthy",
        classes: "border-emerald-200 bg-emerald-50 text-emerald-900",
      };
    case "degraded":
      return {
        label: "Degraded",
        classes: "border-amber-200 bg-amber-50 text-amber-900",
      };
    case "unavailable":
      return {
        label: "Unavailable",
        classes: "border-red-200 bg-red-50 text-red-900",
      };
  }
}

function getJobStatusBadgeClasses(status: string): string {
  switch (status) {
    case "succeeded":
      return "border-emerald-200 bg-emerald-50 text-emerald-900";
    case "queued":
    case "leased":
      return "border-amber-200 bg-amber-50 text-amber-900";
    case "dead_letter":
    case "failed":
      return "border-red-200 bg-red-50 text-red-900";
    default:
      return "border-slate-300 bg-slate-100 text-slate-800";
  }
}

export function AdminConsole() {
  const auth = useAuth();
  const [checkedRestore, setCheckedRestore] = useState(false);

  const [targetUserId, setTargetUserId] = useState("");
  const [roleAction, setRoleAction] = useState<"grant" | "revoke">("grant");
  const [roleCode, setRoleCode] = useState("landowner");
  const [roleReason, setRoleReason] = useState("");

  const [assetId, setAssetId] = useState("");
  const [assetReason, setAssetReason] = useState("");
  const [assetSummary, setAssetSummary] = useState<string | null>(null);

  const [auditLogs, setAuditLogs] = useState<AuditRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [workerHealth, setWorkerHealth] = useState<WorkerHealthData | null>(null);
  const [workerHealthLoading, setWorkerHealthLoading] = useState(false);
  const [workerHealthError, setWorkerHealthError] = useState<string | null>(null);

  const [workerJobs, setWorkerJobs] = useState<WorkerJobSummary[]>([]);
  const [workerJobsTotal, setWorkerJobsTotal] = useState(0);
  const [workerJobsOffset, setWorkerJobsOffset] = useState(0);
  const [jobStatusFilter, setJobStatusFilter] = useState<WorkerJobStatusFilter>("all");
  const [jobTypeFilter, setJobTypeFilter] = useState<WorkerJobTypeFilter>("all");
  const [workerJobsLoading, setWorkerJobsLoading] = useState(false);
  const [workerJobsError, setWorkerJobsError] = useState<string | null>(null);

  const [confirmRetryJob, setConfirmRetryJob] = useState<WorkerJobSummary | null>(null);
  const [retryReason, setRetryReason] = useState("");
  const [retryError, setRetryError] = useState<string | null>(null);
  const [retryingJobId, setRetryingJobId] = useState<string | null>(null);

  const isAdmin = auth.authenticated && auth.roles.includes("admin");
  const loadedGenerationRef = useRef<number | null>(null);

  // Isolated cancellation controllers and sequence counters per async request channel
  const auditSeqRef = useRef(0);
  const auditAbortRef = useRef<AbortController | null>(null);
  const healthSeqRef = useRef(0);
  const healthAbortRef = useRef<AbortController | null>(null);
  const jobsSeqRef = useRef(0);
  const jobsAbortRef = useRef<AbortController | null>(null);
  const retrySeqRef = useRef(0);
  const retryAbortRef = useRef<AbortController | null>(null);
  const mutationSeqRef = useRef(0);

  const retryDialogRef = useRef<HTMLDivElement | null>(null);
  const retryReasonInputRef = useRef<HTMLInputElement | null>(null);
  const lastRetryTriggerRef = useRef<HTMLButtonElement | null>(null);
  const refreshJobsBtnRef = useRef<HTMLButtonElement | null>(null);
  const pendingPostRetryFocusRef = useRef(false);

  const lastContextKeyRef = useRef<string | null>(null);
  const latestAuthRef = useRef({
    authenticated: auth.authenticated,
    isAdmin,
    userId: auth.userId,
    generation: auth.generation,
  });
  latestAuthRef.current = {
    authenticated: auth.authenticated,
    isAdmin,
    userId: auth.userId,
    generation: auth.generation,
  };

  const clearSensitiveAdminState = useCallback(() => {
    auditAbortRef.current?.abort();
    auditAbortRef.current = null;
    healthAbortRef.current?.abort();
    healthAbortRef.current = null;
    jobsAbortRef.current?.abort();
    jobsAbortRef.current = null;
    retryAbortRef.current?.abort();
    retryAbortRef.current = null;

    auditSeqRef.current += 1;
    healthSeqRef.current += 1;
    jobsSeqRef.current += 1;
    retrySeqRef.current += 1;
    mutationSeqRef.current += 1;
    loadedGenerationRef.current = null;
    pendingPostRetryFocusRef.current = false;
    lastRetryTriggerRef.current = null;

    setAuditLogs([]);
    setAssetSummary(null);
    setStatus(null);
    setError(null);
    setTargetUserId("");
    setRoleReason("");
    setAssetId("");
    setAssetReason("");
    setBusy(false);

    setWorkerHealth(null);
    setWorkerHealthLoading(false);
    setWorkerHealthError(null);

    setWorkerJobs([]);
    setWorkerJobsTotal(0);
    setWorkerJobsOffset(0);
    setWorkerJobsLoading(false);
    setWorkerJobsError(null);

    setConfirmRetryJob(null);
    setRetryReason("");
    setRetryError(null);
    setRetryingJobId(null);
  }, []);

  const isValidResponseContext = useCallback(
    (
      channelSeqRef: { readonly current: number },
      capturedSeq: number,
      capturedGeneration: number,
      capturedUserId: string | null,
    ): boolean => {
      if (channelSeqRef.current !== capturedSeq) {
        return false;
      }
      const live = latestAuthRef.current;
      if (
        !live.authenticated ||
        !live.isAdmin ||
        live.generation !== capturedGeneration ||
        live.userId !== capturedUserId
      ) {
        return false;
      }
      const snap = authSession.getSessionSnapshot();
      return (
        snap.authenticated &&
        snap.roles.includes("admin") &&
        snap.generation === capturedGeneration &&
        snap.userId === capturedUserId
      );
    },
    [],
  );

  const loadAuditLogs = useCallback(async () => {
    const snap = authSession.getSessionSnapshot();
    const live = latestAuthRef.current;
    if (
      !live.authenticated ||
      !live.isAdmin ||
      !snap.authenticated ||
      !snap.roles.includes("admin")
    ) {
      clearSensitiveAdminState();
      return;
    }

    auditAbortRef.current?.abort();
    const controller = new AbortController();
    auditAbortRef.current = controller;
    const reqSeq = ++auditSeqRef.current;
    const capturedGeneration = snap.generation;
    const capturedUserId = snap.userId;

    try {
      const res = await apiFetch<{ items: AuditRecord[] }>("/api/v1/admin/audit-logs?limit=25", {
        signal: controller.signal,
      });
      if (!isValidResponseContext(auditSeqRef, reqSeq, capturedGeneration, capturedUserId)) {
        return;
      }
      setError(null);
      setAuditLogs(res.items);
    } catch (err: unknown) {
      if (
        controller.signal.aborted ||
        isAbortError(err) ||
        !isValidResponseContext(auditSeqRef, reqSeq, capturedGeneration, capturedUserId)
      ) {
        return;
      }
      setAuditLogs([]);
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to load audit logs.");
    }
  }, [clearSensitiveAdminState, isValidResponseContext]);

  const loadWorkerHealth = useCallback(async () => {
    const snap = authSession.getSessionSnapshot();
    const live = latestAuthRef.current;
    if (
      !live.authenticated ||
      !live.isAdmin ||
      !snap.authenticated ||
      !snap.roles.includes("admin")
    ) {
      clearSensitiveAdminState();
      return;
    }

    healthAbortRef.current?.abort();
    const controller = new AbortController();
    healthAbortRef.current = controller;
    const reqSeq = ++healthSeqRef.current;
    const capturedGeneration = snap.generation;
    const capturedUserId = snap.userId;

    setWorkerHealthLoading(true);
    setWorkerHealthError(null);
    try {
      const res = await apiFetch<WorkerHealthData>("/api/v1/admin/worker-health", {
        signal: controller.signal,
      });
      if (!isValidResponseContext(healthSeqRef, reqSeq, capturedGeneration, capturedUserId)) {
        return;
      }
      setWorkerHealth(projectSafeWorkerHealth(res));
    } catch (err: unknown) {
      if (
        controller.signal.aborted ||
        isAbortError(err) ||
        !isValidResponseContext(healthSeqRef, reqSeq, capturedGeneration, capturedUserId)
      ) {
        return;
      }
      setWorkerHealth(null);
      setWorkerHealthError(
        formatSafeWorkerError(err, "Unable to load worker health telemetry."),
      );
    } finally {
      if (healthSeqRef.current === reqSeq && authSession.getSessionSnapshot().generation === capturedGeneration) {
        setWorkerHealthLoading(false);
      }
    }
  }, [clearSensitiveAdminState, isValidResponseContext]);

  const loadWorkerJobs = useCallback(
    async (options?: {
      status?: WorkerJobStatusFilter;
      jobType?: WorkerJobTypeFilter;
      offset?: number;
    }) => {
      const snap = authSession.getSessionSnapshot();
      const live = latestAuthRef.current;
      if (
        !live.authenticated ||
        !live.isAdmin ||
        !snap.authenticated ||
        !snap.roles.includes("admin")
      ) {
        clearSensitiveAdminState();
        return;
      }

      const activeStatus = options?.status ?? jobStatusFilter;
      const activeType = options?.jobType ?? jobTypeFilter;
      const activeOffset = Math.max(0, options?.offset ?? workerJobsOffset);

      jobsAbortRef.current?.abort();
      const controller = new AbortController();
      jobsAbortRef.current = controller;
      const reqSeq = ++jobsSeqRef.current;
      const capturedGeneration = snap.generation;
      const capturedUserId = snap.userId;

      const params = new URLSearchParams({
        limit: String(WORKER_JOBS_PAGE_LIMIT),
        offset: String(activeOffset),
      });
      if (activeStatus !== "all") {
        params.set("status", activeStatus);
      }
      if (activeType !== "all") {
        params.set("job_type", activeType);
      }

      setWorkerJobsLoading(true);
      setWorkerJobsError(null);
      try {
        const res = await apiFetch<WorkerJobListResponse>(
          `/api/v1/admin/worker-jobs?${params.toString()}`,
          { signal: controller.signal },
        );
        if (!isValidResponseContext(jobsSeqRef, reqSeq, capturedGeneration, capturedUserId)) {
          return;
        }
        setWorkerJobs(Array.isArray(res.items) ? res.items.map(projectSafeWorkerJob) : []);
        setWorkerJobsTotal(typeof res.total === "number" ? res.total : 0);
        setWorkerJobsOffset(typeof res.offset === "number" ? res.offset : activeOffset);
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          isAbortError(err) ||
          !isValidResponseContext(jobsSeqRef, reqSeq, capturedGeneration, capturedUserId)
        ) {
          return;
        }
        setWorkerJobs([]);
        setWorkerJobsTotal(0);
        setWorkerJobsError(formatSafeWorkerError(err, "Unable to load worker jobs."));
      } finally {
        if (jobsSeqRef.current === reqSeq && authSession.getSessionSnapshot().generation === capturedGeneration) {
          setWorkerJobsLoading(false);
        }
      }
    },
    [
      clearSensitiveAdminState,
      isValidResponseContext,
      jobStatusFilter,
      jobTypeFilter,
      workerJobsOffset,
    ],
  );

  useEffect(() => {
    let active = true;
    auth.tryRestore({ protectedRoute: true }).finally(() => {
      if (active) setCheckedRestore(true);
    });
    return () => {
      active = false;
      auditAbortRef.current?.abort();
      healthAbortRef.current?.abort();
      jobsAbortRef.current?.abort();
      retryAbortRef.current?.abort();
      auditSeqRef.current += 1;
      healthSeqRef.current += 1;
      jobsSeqRef.current += 1;
      retrySeqRef.current += 1;
      mutationSeqRef.current += 1;
    };
    // Run protected session restoration once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const currentContextKey = isAdmin ? `admin:${auth.generation}:${auth.userId ?? ""}` : "non-admin";

  useEffect(() => {
    const prevKey = lastContextKeyRef.current;
    if ((prevKey !== null && prevKey !== currentContextKey) || !isAdmin) {
      clearSensitiveAdminState();
    }
    lastContextKeyRef.current = currentContextKey;
  }, [currentContextKey, isAdmin, clearSensitiveAdminState]);

  useEffect(() => {
    if (!checkedRestore || !isAdmin) {
      loadedGenerationRef.current = null;
      return;
    }
    if (loadedGenerationRef.current === auth.generation) {
      return;
    }
    loadedGenerationRef.current = auth.generation;
    void loadAuditLogs();
    void loadWorkerHealth();
    void loadWorkerJobs({ status: jobStatusFilter, jobType: jobTypeFilter, offset: 0 });
  }, [
    checkedRestore,
    isAdmin,
    auth.generation,
    auth.userId,
    loadAuditLogs,
    loadWorkerHealth,
    loadWorkerJobs,
    jobStatusFilter,
    jobTypeFilter,
  ]);

  const confirmRetryJobId = confirmRetryJob?.id ?? null;

  // Move initial focus into retry dialog reason input strictly when dialog opens
  useEffect(() => {
    if (confirmRetryJobId === null) {
      return;
    }
    retryReasonInputRef.current?.focus();
  }, [confirmRetryJobId]);

  // Trap keyboard Tab / Shift+Tab navigation inside dialog and handle Escape safely
  useEffect(() => {
    if (!confirmRetryJob) {
      return;
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && retryingJobId === null) {
        event.preventDefault();
        setConfirmRetryJob(null);
        setRetryReason("");
        setRetryError(null);
        if (lastRetryTriggerRef.current?.isConnected) {
          lastRetryTriggerRef.current.focus();
        } else {
          refreshJobsBtnRef.current?.focus();
        }
        return;
      }

      if (event.key === "Tab" && retryDialogRef.current) {
        const focusables = Array.from(
          retryDialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        );
        const first = focusables.at(0);
        const last = focusables.at(-1);
        if (!first || !last) {
          event.preventDefault();
          retryDialogRef.current.focus();
          return;
        }

        const active = document.activeElement;
        if (event.shiftKey) {
          if (active === first || !retryDialogRef.current.contains(active)) {
            event.preventDefault();
            last.focus();
          }
        } else if (active === last || !retryDialogRef.current.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [confirmRetryJob, retryingJobId]);

  // Deterministic post-retry focus restoration once refreshed job list commits
  useEffect(() => {
    if (
      !pendingPostRetryFocusRef.current ||
      confirmRetryJob !== null ||
      workerJobsLoading ||
      !isAdmin
    ) {
      return;
    }
    pendingPostRetryFocusRef.current = false;
    if (lastRetryTriggerRef.current?.isConnected) {
      lastRetryTriggerRef.current.focus();
    } else {
      refreshJobsBtnRef.current?.focus();
    }
  }, [confirmRetryJob, workerJobsLoading, isAdmin, workerJobs]);

  function openRetryConfirmation(
    job: WorkerJobSummary,
    triggerEl: HTMLButtonElement | null,
  ) {
    if (job.retryable !== true || retryingJobId !== null) {
      return;
    }
    lastRetryTriggerRef.current = triggerEl;
    setRetryError(null);
    setRetryReason("");
    setConfirmRetryJob(projectSafeWorkerJob(job));
  }

  function closeRetryConfirmation() {
    if (retryingJobId !== null) {
      return;
    }
    setConfirmRetryJob(null);
    setRetryReason("");
    setRetryError(null);
    if (lastRetryTriggerRef.current?.isConnected) {
      lastRetryTriggerRef.current.focus();
    } else {
      refreshJobsBtnRef.current?.focus();
    }
  }

  async function handleConfirmRetry(event: React.FormEvent) {
    event.preventDefault();
    if (!confirmRetryJob || confirmRetryJob.retryable !== true || retryingJobId !== null) {
      return;
    }
    setRetryError(null);
    const piiErr = validateAdminReasonClient(retryReason);
    if (piiErr) {
      setRetryError(piiErr);
      return;
    }

    const snap = authSession.getSessionSnapshot();
    const live = latestAuthRef.current;
    if (
      !live.authenticated ||
      !live.isAdmin ||
      !snap.authenticated ||
      !snap.roles.includes("admin")
    ) {
      clearSensitiveAdminState();
      return;
    }

    retryAbortRef.current?.abort();
    const controller = new AbortController();
    retryAbortRef.current = controller;
    const reqSeq = ++retrySeqRef.current;
    const capturedGeneration = snap.generation;
    const capturedUserId = snap.userId;
    const targetJobId = confirmRetryJob.id;

    setRetryingJobId(targetJobId);
    try {
      const res = await apiFetch<WorkerJobRetryResponse>(
        `/api/v1/admin/worker-jobs/${encodeURIComponent(targetJobId)}/retry`,
        {
          method: "POST",
          signal: controller.signal,
          body: JSON.stringify({ reason: retryReason.trim() }),
        },
      );
      if (!isValidResponseContext(retrySeqRef, reqSeq, capturedGeneration, capturedUserId)) {
        return;
      }

      const safeJob = projectSafeWorkerJob(res.job);
      pendingPostRetryFocusRef.current = true;
      setConfirmRetryJob(null);
      setRetryReason("");
      setRetryError(null);
      setError(null);
      setStatus(
        `Retry requested for job ${safeJob.id} (status: ${safeJob.status}; audit ${res.audit_record_id}). Background worker processing has not completed yet.`,
      );

      await Promise.all([
        loadWorkerJobs(),
        loadWorkerHealth(),
        loadAuditLogs(),
      ]);
    } catch (err: unknown) {
      if (
        controller.signal.aborted ||
        isAbortError(err) ||
        !isValidResponseContext(retrySeqRef, reqSeq, capturedGeneration, capturedUserId)
      ) {
        return;
      }
      setRetryError(formatSafeWorkerError(err, "Unable to submit worker job retry request."));
    } finally {
      if (retrySeqRef.current === reqSeq && authSession.getSessionSnapshot().generation === capturedGeneration) {
        setRetryingJobId(null);
      }
    }
  }

  async function handleRoleMutation(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);
    if (!targetUserId.trim()) {
      setError("Enter or select a target user UUID from the audit ledger.");
      return;
    }
    const piiErr = validateAdminReasonClient(roleReason);
    if (piiErr) {
      setError(piiErr);
      return;
    }

    const snap = authSession.getSessionSnapshot();
    const reqSeq = ++mutationSeqRef.current;
    setBusy(true);
    try {
      const res = await apiFetch<{ roles: string[]; audit_record_id: string }>(
        `/api/v1/admin/users/${encodeURIComponent(targetUserId.trim())}/roles`,
        {
          method: "POST",
          body: JSON.stringify({
            action: roleAction,
            role_code: roleCode,
            reason: roleReason.trim(),
          }),
        },
      );
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setStatus(
        `Role updated cleanly (audit ${res.audit_record_id}); current roles: ${res.roles.join(", ")}`,
      );
      setRoleReason("");
      await loadAuditLogs();
    } catch (err: unknown) {
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setError(err instanceof ApiProblemError ? err.problem.detail : "Role mutation failed.");
    } finally {
      if (authSession.getSessionSnapshot().generation === snap.generation) {
        setBusy(false);
      }
    }
  }

  async function handleInspectAsset() {
    setError(null);
    setStatus(null);
    const piiErr = validateAdminReasonClient(assetReason);
    if (piiErr || !assetId.trim()) {
      setError(piiErr ?? "Enter a target storage asset UUID.");
      return;
    }
    const snap = authSession.getSessionSnapshot();
    const reqSeq = ++mutationSeqRef.current;
    setBusy(true);
    try {
      const meta = await apiFetch<{
        asset_id: string;
        verification_status: string;
        scan_status: string;
        legal_hold: boolean;
      }>(`/api/v1/storage/assets/${encodeURIComponent(assetId.trim())}`, {
        headers: { "X-Admin-Reason": assetReason.trim() },
      });
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setAssetSummary(
        `Asset ${meta.asset_id}: verification=${meta.verification_status}, scan=${meta.scan_status}, legal_hold=${String(meta.legal_hold)}`,
      );
    } catch (err: unknown) {
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setError(err instanceof ApiProblemError ? err.problem.detail : "Asset lookup failed.");
    } finally {
      if (authSession.getSessionSnapshot().generation === snap.generation) {
        setBusy(false);
      }
    }
  }

  async function handleQuarantine(action: "quarantine" | "release") {
    setError(null);
    setStatus(null);
    const piiErr = validateAdminReasonClient(assetReason);
    if (piiErr || !assetId.trim()) {
      setError(piiErr ?? "Enter a target storage asset UUID.");
      return;
    }
    const snap = authSession.getSessionSnapshot();
    const reqSeq = ++mutationSeqRef.current;
    setBusy(true);
    try {
      const res = await apiFetch<{ verification_status: string; residual_url_note: string }>(
        `/api/v1/admin/storage/assets/${encodeURIComponent(assetId.trim())}/quarantine`,
        {
          method: "POST",
          body: JSON.stringify({ action, reason: assetReason.trim() }),
        },
      );
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setStatus(`${res.verification_status} — ${res.residual_url_note}`);
      await loadAuditLogs();
    } catch (err: unknown) {
      if (!isValidResponseContext(mutationSeqRef, reqSeq, snap.generation, snap.userId)) {
        return;
      }
      setError(err instanceof ApiProblemError ? err.problem.detail : "Quarantine update failed.");
    } finally {
      if (authSession.getSessionSnapshot().generation === snap.generation) {
        setBusy(false);
      }
    }
  }

  if (!checkedRestore || auth.restoring) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
        Verifying administrative privileges...
      </div>
    );
  }

  if (!auth.authenticated) {
    return (
      <div className="rounded-xl border border-amber-200 bg-white p-6">
        <h2 className="text-lg font-bold text-slate-900">Authentication Required</h2>
        <Link
          href="/auth?returnTo=/admin"
          className="mt-4 inline-block rounded-lg bg-kishaan-green px-4 py-2 text-sm font-semibold text-white"
        >
          Sign In
        </Link>
      </div>
    );
  }

  if (!isAdmin) {
    return (
      <div
        role="alert"
        className="rounded-2xl border border-red-200 bg-red-50 p-6 text-red-900"
      >
        <h2 className="text-lg font-bold">403 Forbidden — Administrator Role Required</h2>
        <p className="mt-2 text-sm">
          Your current roles ({auth.roles.join(", ") || "farmer"}) do not grant access to
          administrative role mutations or compliance logs. Server RBAC enforces the same
          restriction.
        </p>
      </div>
    );
  }

  const healthPresentation = workerHealth
    ? getHealthBadgePresentation(workerHealth.overall_status)
    : null;
  const canGoPrevPage = workerJobsOffset > 0;
  const canGoNextPage = workerJobsOffset + workerJobs.length < workerJobsTotal;

  return (
    <div className="space-y-6">
      <div aria-live="polite">
        {error && (
          <div
            role="alert"
            className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          >
            {error}
          </div>
        )}
        {status && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
            {status}
          </div>
        )}
      </div>

      <section
        aria-labelledby="worker-health-heading"
        className="rounded-2xl border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="worker-health-heading" className="text-base font-semibold text-slate-900">
              Background Worker Health &amp; Queue Telemetry
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Live heartbeat liveness, antivirus signature freshness, and queue backlog counters.
            </p>
          </div>
          <button
            type="button"
            disabled={workerHealthLoading}
            onClick={() => void loadWorkerHealth()}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:opacity-50"
          >
            {workerHealthLoading ? "Refreshing Health..." : "Refresh Worker Health"}
          </button>
        </div>

        {workerHealthError && (
          <div
            role="alert"
            className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
          >
            {workerHealthError}
          </div>
        )}

        {workerHealthLoading && !workerHealth && !workerHealthError && (
          <p className="mt-4 text-sm text-slate-600">Loading worker health telemetry...</p>
        )}

        {workerHealth && healthPresentation && (
          <div className="mt-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex flex-wrap items-center gap-3">
                <span
                  className={`inline-flex items-center rounded-full border px-3 py-1 text-xs font-semibold ${healthPresentation.classes}`}
                >
                  Overall Worker Status: {healthPresentation.label}
                </span>
                <span className="text-xs text-slate-600">
                  Stale threshold: {workerHealth.stale_after_seconds}s
                </span>
                <span className="text-xs text-slate-600">
                  AV signature max age: {workerHealth.av_max_signature_age_hours}h
                </span>
              </div>
              <span className="text-xs text-slate-600">
                Observed: {workerHealth.observed_at}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Queued</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {workerHealth.queue_counts.queued}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Leased</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {workerHealth.queue_counts.leased}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Failed</p>
                <p className="mt-1 text-lg font-bold text-red-900">
                  {workerHealth.queue_counts.failed}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Dead Letter</p>
                <p className="mt-1 text-lg font-bold text-red-900">
                  {workerHealth.queue_counts.dead_letter}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Succeeded</p>
                <p className="mt-1 text-lg font-bold text-emerald-900">
                  {workerHealth.queue_counts.succeeded}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Cancelled</p>
                <p className="mt-1 text-lg font-bold text-slate-800">
                  {workerHealth.queue_counts.cancelled}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <p className="text-xs font-medium text-slate-600">Total Jobs</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {workerHealth.queue_counts.total}
                </p>
              </div>
            </div>

            {workerHealth.workers.length === 0 ? (
              <p className="text-sm text-slate-600">
                No worker heartbeats recorded yet. Background processing may be offline.
              </p>
            ) : (
              <ul className="space-y-2">
                {workerHealth.workers.map((worker) => {
                  const isHealthyWorker =
                    !worker.is_stale &&
                    worker.effective_status === "healthy" &&
                    worker.av_freshness_ok;
                  return (
                    <li
                      key={worker.worker_id}
                      className="rounded-lg border border-slate-200 p-3 text-xs text-slate-700"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-900">
                            {worker.worker_id}
                          </span>
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 font-semibold ${
                              isHealthyWorker
                                ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                                : worker.is_stale || worker.effective_status === "stopped"
                                  ? "border-red-200 bg-red-50 text-red-900"
                                  : "border-amber-200 bg-amber-50 text-amber-900"
                            }`}
                          >
                            State: {worker.effective_status}
                            {worker.is_stale ? " (Stale)" : ""}
                          </span>
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 font-semibold ${
                              worker.av_freshness_ok
                                ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                                : "border-amber-200 bg-amber-50 text-amber-900"
                            }`}
                          >
                            AV Signatures: {worker.av_freshness_ok ? "Fresh" : "Stale or Disabled"}
                          </span>
                        </div>
                        <span>
                          In-flight: {worker.inflight_jobs} · Version: {worker.version}
                        </span>
                      </div>
                      <p className="mt-1 text-slate-600">
                        Last heartbeat: {worker.last_heartbeat_at}
                        {worker.last_reconcile_at
                          ? ` · Last reconcile: ${worker.last_reconcile_at}`
                          : ""}
                        {worker.av_engine_version
                          ? ` · AV engine: ${worker.av_engine_version}`
                          : ""}
                        {worker.av_signature_date
                          ? ` · AV signature date: ${worker.av_signature_date}`
                          : ""}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}
      </section>

      <section
        aria-labelledby="worker-jobs-heading"
        className="rounded-2xl border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="worker-jobs-heading" className="text-base font-semibold text-slate-900">
              Worker Jobs &amp; DLQ Retry Workbench
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Sanitized job telemetry. Raw payloads, bucket names, object keys, lease tokens, and
              filenames are never exposed.
            </p>
          </div>
          <button
            ref={refreshJobsBtnRef}
            type="button"
            disabled={workerJobsLoading}
            onClick={() => void loadWorkerJobs()}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:opacity-50"
          >
            {workerJobsLoading ? "Refreshing Jobs..." : "Refresh Worker Jobs"}
          </button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="worker-job-status-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Filter by Job Status
            </label>
            <select
              id="worker-job-status-filter"
              value={jobStatusFilter}
              onChange={(e) => {
                const nextStatus = e.target.value as WorkerJobStatusFilter;
                setJobStatusFilter(nextStatus);
                setWorkerJobsOffset(0);
                void loadWorkerJobs({ status: nextStatus, jobType: jobTypeFilter, offset: 0 });
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              <option value="all">All Statuses</option>
              <option value="dead_letter">dead_letter (DLQ)</option>
              <option value="failed">failed</option>
              <option value="queued">queued</option>
              <option value="leased">leased</option>
              <option value="succeeded">succeeded</option>
              <option value="cancelled">cancelled</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="worker-job-type-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Filter by Job Type
            </label>
            <select
              id="worker-job-type-filter"
              value={jobTypeFilter}
              onChange={(e) => {
                const nextType = e.target.value as WorkerJobTypeFilter;
                setJobTypeFilter(nextType);
                setWorkerJobsOffset(0);
                void loadWorkerJobs({ status: jobStatusFilter, jobType: nextType, offset: 0 });
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              <option value="all">All Job Types</option>
              <option value="scan_and_sanitize_asset">scan_and_sanitize_asset</option>
              <option value="purge_r2_object">purge_r2_object</option>
              <option value="reconcile_storage">reconcile_storage</option>
              <option value="relay_outbox">relay_outbox</option>
            </select>
          </div>
        </div>

        {workerJobsError && (
          <div
            role="alert"
            className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
          >
            {workerJobsError}
          </div>
        )}

        {workerJobsLoading && workerJobs.length === 0 && !workerJobsError ? (
          <p className="mt-4 text-sm text-slate-600">Loading worker jobs...</p>
        ) : workerJobs.length === 0 && !workerJobsError ? (
          <p className="mt-4 text-sm text-slate-600">
            No worker jobs matched the selected filters.
          </p>
        ) : (
          <div className="mt-4 space-y-3">
            <ul className="space-y-3">
              {workerJobs.map((job) => {
                const isRetryingThis = retryingJobId === job.id;
                const retryDisabled = retryingJobId !== null || job.retryable !== true;
                return (
                  <li
                    key={job.id}
                    className="rounded-lg border border-slate-200 p-4 text-xs text-slate-700"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-slate-900">
                            {job.job_type}
                          </span>
                          <span
                            className={`inline-flex rounded-full border px-2 py-0.5 font-semibold ${getJobStatusBadgeClasses(job.status)}`}
                          >
                            Status: {job.status}
                          </span>
                          <span className="rounded bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                            Attempts: {job.attempts}/{job.max_attempts}
                          </span>
                          <span className="text-slate-600">
                            Retryable: {job.retryable ? "Yes" : "No"}
                          </span>
                        </div>
                        <p className="text-slate-600">
                          Job ID: <code>{job.id}</code>
                          {job.target_asset_id ? (
                            <>
                              {" "}
                              · Asset UUID: <code>{job.target_asset_id}</code>
                            </>
                          ) : null}
                          {job.purge_reason ? ` · Purge Reason: ${job.purge_reason}` : ""}
                        </p>
                        <p className="text-slate-600">
                          Updated: {job.updated_at} · Created: {job.created_at}
                          {job.completed_at ? ` · Completed: ${job.completed_at}` : ""}
                          {job.worker_id ? ` · Worker: ${job.worker_id}` : ""}
                          {job.request_id ? ` · Request: ${job.request_id}` : ""}
                        </p>
                        {(job.last_error_code || job.last_error_detail) && (
                          <p className="rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-red-900">
                            Last Error:{" "}
                            {job.last_error_code ? `[${job.last_error_code}] ` : ""}
                            {job.last_error_detail ?? "Sanitized error summary recorded."}
                          </p>
                        )}
                      </div>

                      <div className="flex flex-col items-end gap-2">
                        {job.retryable === true ? (
                          <button
                            type="button"
                            disabled={retryDisabled}
                            onClick={(e) => openRetryConfirmation(job, e.currentTarget)}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {isRetryingThis ? "Retrying Job..." : "Retry Job"}
                          </button>
                        ) : (
                          <span className="text-xs font-medium text-slate-500">
                            Not retryable
                          </span>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-slate-600">
              <span>
                Showing {workerJobs.length} of {workerJobsTotal} matching jobs (offset{" "}
                {workerJobsOffset})
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={!canGoPrevPage || workerJobsLoading}
                  onClick={() => {
                    const nextOffset = Math.max(0, workerJobsOffset - WORKER_JOBS_PAGE_LIMIT);
                    setWorkerJobsOffset(nextOffset);
                    void loadWorkerJobs({ offset: nextOffset });
                  }}
                  className="rounded border border-slate-300 px-3 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Previous Page
                </button>
                <button
                  type="button"
                  disabled={!canGoNextPage || workerJobsLoading}
                  onClick={() => {
                    const nextOffset = workerJobsOffset + WORKER_JOBS_PAGE_LIMIT;
                    setWorkerJobsOffset(nextOffset);
                    void loadWorkerJobs({ offset: nextOffset });
                  }}
                  className="rounded border border-slate-300 px-3 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next Page
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {confirmRetryJob && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div
            ref={retryDialogRef}
            tabIndex={-1}
            role="dialog"
            aria-modal="true"
            aria-labelledby="dlq-retry-dialog-title"
            aria-describedby="dlq-retry-dialog-desc"
            className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-xl focus:outline-none"
          >
            <h3 id="dlq-retry-dialog-title" className="text-base font-bold text-slate-900">
              Confirm Audited Worker Job Retry
            </h3>
            <p id="dlq-retry-dialog-desc" className="mt-2 text-xs text-slate-600">
              This action requests a requeue of the selected worker job (resetting attempts to 0)
              and records an immutable audit trail. Request acceptance does not guarantee job
              completion, and backend retention, legal-hold, quarantine, and DPDP consent
              protections remain strictly enforced.
            </p>

            <dl className="mt-4 space-y-1 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
              <div>
                <dt className="inline font-semibold">Job ID: </dt>
                <dd className="inline">
                  <code>{confirmRetryJob.id}</code>
                </dd>
              </div>
              <div>
                <dt className="inline font-semibold">Job Type: </dt>
                <dd className="inline">{confirmRetryJob.job_type}</dd>
              </div>
              <div>
                <dt className="inline font-semibold">Current Status: </dt>
                <dd className="inline">{confirmRetryJob.status}</dd>
              </div>
              <div>
                <dt className="inline font-semibold">Attempts: </dt>
                <dd className="inline">
                  {confirmRetryJob.attempts}/{confirmRetryJob.max_attempts}
                </dd>
              </div>
              {confirmRetryJob.target_asset_id && (
                <div>
                  <dt className="inline font-semibold">Target Asset UUID: </dt>
                  <dd className="inline">
                    <code>{confirmRetryJob.target_asset_id}</code>
                  </dd>
                </div>
              )}
              {confirmRetryJob.last_error_code && (
                <div>
                  <dt className="inline font-semibold">Last Error Code: </dt>
                  <dd className="inline">{confirmRetryJob.last_error_code}</dd>
                </div>
              )}
            </dl>

            <form onSubmit={(e) => void handleConfirmRetry(e)} className="mt-4 space-y-4">
              <div>
                <label
                  htmlFor="dlq-retry-reason"
                  className="block text-xs font-medium text-slate-700"
                >
                  Mandatory PII-Free Retry Reason
                </label>
                <input
                  ref={retryReasonInputRef}
                  id="dlq-retry-reason"
                  type="text"
                  value={retryReason}
                  onChange={(e) => setRetryReason(e.target.value)}
                  disabled={retryingJobId !== null}
                  placeholder="e.g. Transient R2 timeout resolved; requeue asset scan"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:opacity-50"
                />
              </div>

              {retryError && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
                >
                  {retryError}
                </div>
              )}

              <div className="flex flex-wrap justify-end gap-2">
                <button
                  type="button"
                  disabled={retryingJobId !== null}
                  onClick={closeRetryConfirmation}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={retryingJobId !== null}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {retryingJobId !== null ? "Submitting Retry..." : "Confirm Audited Retry"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">
          UUID-Addressed Role Management
        </h2>
        <form onSubmit={(e) => void handleRoleMutation(e)} className="mt-4 grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="admin-user-uuid" className="block text-xs font-medium text-slate-700">
              Target User UUID
            </label>
            <input
              id="admin-user-uuid"
              type="text"
              value={targetUserId}
              onChange={(e) => setTargetUserId(e.target.value)}
              placeholder="UUID or click a row from audit logs below"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor="admin-role-action" className="block text-xs font-medium text-slate-700">
                Action
              </label>
              <select
                id="admin-role-action"
                value={roleAction}
                onChange={(e) => setRoleAction(e.target.value as "grant" | "revoke")}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="grant">Grant</option>
                <option value="revoke">Revoke</option>
              </select>
            </div>
            <div>
              <label htmlFor="admin-role-code" className="block text-xs font-medium text-slate-700">
                Role
              </label>
              <select
                id="admin-role-code"
                value={roleCode}
                onChange={(e) => setRoleCode(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="farmer">farmer</option>
                <option value="landowner">landowner</option>
                <option value="business">business</option>
                <option value="verifier">verifier</option>
                <option value="admin">admin</option>
              </select>
            </div>
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="admin-role-reason" className="block text-xs font-medium text-slate-700">
              Mandatory PII-Free Reason
            </label>
            <input
              id="admin-role-reason"
              type="text"
              value={roleReason}
              onChange={(e) => setRoleReason(e.target.value)}
              placeholder="e.g. Verified FPO business account onboarding request"
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <button
              type="submit"
              disabled={busy}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
            >
              Submit Audited Role Change
            </button>
          </div>
        </form>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">
          Storage Compliance Workbench (UUID Lookup &amp; Quarantine)
        </h2>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="admin-asset-uuid" className="block text-xs font-medium text-slate-700">
              Storage Asset UUID
            </label>
            <input
              id="admin-asset-uuid"
              type="text"
              value={assetId}
              onChange={(e) => setAssetId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label htmlFor="admin-asset-reason" className="block text-xs font-medium text-slate-700">
              Mandatory PII-Free Compliance Reason
            </label>
            <input
              id="admin-asset-reason"
              type="text"
              value={assetReason}
              onChange={(e) => setAssetReason(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleInspectAsset()}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700"
          >
            Inspect Metadata
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleQuarantine("quarantine")}
            className="rounded-lg bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white"
          >
            Quarantine Asset
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleQuarantine("release")}
            className="rounded-lg bg-kishaan-green px-3 py-1.5 text-xs font-semibold text-white"
          >
            Release Quarantine
          </button>
        </div>
        {assetSummary && (
          <p className="mt-3 text-xs font-medium text-slate-700">{assetSummary}</p>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-900">
            Immutable Administrative Audit Ledger
          </h2>
          <button
            type="button"
            onClick={() => void loadAuditLogs()}
            className="rounded-md border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700"
          >
            Refresh Logs
          </button>
        </div>
        {auditLogs.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">No audit records returned.</p>
        ) : (
          <ul className="mt-4 space-y-2">
            {auditLogs.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-xs"
              >
                <div>
                  <span className="font-semibold text-slate-900">{row.action}</span> ·{" "}
                  <span>{row.target_entity}</span> (<code>{row.target_id}</code>) — {row.reason}
                </div>
                <button
                  type="button"
                  onClick={() => {
                    if (row.target_entity === "user" || row.target_entity === "users") {
                      setTargetUserId(row.target_id);
                    } else if (
                      row.target_entity === "storage_object" ||
                      row.target_entity === "storage_assets"
                    ) {
                      setAssetId(row.target_id);
                    }
                  }}
                  className="rounded border border-slate-300 px-2 py-1 font-medium text-slate-700"
                >
                  Use Target UUID
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <AdminMarketplaceGovernance
        isAdmin={isAdmin}
        onSelectUserId={(uid) => setTargetUserId(uid)}
        onSelectAssetId={(aid) => setAssetId(aid)}
      />
    </div>
  );
}
