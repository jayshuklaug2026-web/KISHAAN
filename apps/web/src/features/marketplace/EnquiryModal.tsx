"use client";

import Link from "next/link";
import { useState } from "react";

import { ApiProblemError, apiFetch } from "@/lib/api-client";
import { useOptionalAuth } from "@/lib/auth-context";

export function EnquiryForm({
  propertyId,
  propertyTitle,
  returnToPath,
  onSubmitted,
}: {
  propertyId: string;
  propertyTitle: string;
  returnToPath: string;
  onSubmitted?: () => void;
}) {
  const auth = useOptionalAuth();
  const [message, setMessage] = useState("");
  const [proposedRent, setProposedRent] = useState("");
  const [proposedMonths, setProposedMonths] = useState("12");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!auth?.authenticated) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
        <p className="font-semibold">Sign in to send an enquiry for {propertyTitle}</p>
        <p className="mt-1">
          An enquiry initiates communication only and does not constitute a legally executed lease
          agreement.
        </p>
        <Link
          href={`/auth?returnTo=${encodeURIComponent(returnToPath)}`}
          className="mt-3 inline-block rounded-md bg-kishaan-green px-3 py-1.5 font-semibold text-white"
        >
          Sign In / Register to Enquire
        </Link>
      </div>
    );
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setStatus(null);
    if (message.trim().length < 10) {
      setError("Please enter at least 10 characters explaining your crop/business requirement.");
      return;
    }

    setBusy(true);
    try {
      const payload: Record<string, string | number> = {
        property_id: propertyId,
        message: message.trim(),
      };
      if (proposedRent.trim()) payload.proposed_rent_inr = proposedRent.trim();
      if (proposedMonths.trim()) payload.proposed_duration_months = Number(proposedMonths);

      await apiFetch("/api/v1/enquiries", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setMessage("");
      setProposedRent("");
      setStatus("Initial leasing enquiry sent cleanly. Track status inside Dashboard.");
      onSubmitted?.();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to submit enquiry.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
      <h4 className="text-sm font-semibold text-slate-900">Send Initial Leasing Enquiry</h4>
      <p className="text-[11px] text-slate-600">
        Disclaimer: An enquiry initiates communication only and does not constitute a legally
        executed lease agreement.
      </p>
      <div aria-live="polite">
        {error && (
          <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {error}
          </p>
        )}
        {status && (
          <p className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
            {status}
          </p>
        )}
      </div>
      <div>
        <label htmlFor={`enq-msg-${propertyId}`} className="block text-xs font-medium text-slate-700">
          Your Message &amp; Intended Use
        </label>
        <textarea
          id={`enq-msg-${propertyId}`}
          rows={3}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="Describe your cultivation or facility requirement and preferred visit timing..."
          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs"
        />
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor={`enq-rent-${propertyId}`} className="block text-xs font-medium text-slate-700">
            Proposed Rent (INR, optional)
          </label>
          <input
            id={`enq-rent-${propertyId}`}
            type="number"
            min="0"
            value={proposedRent}
            onChange={(e) => setProposedRent(e.target.value)}
            placeholder="e.g. 75000"
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label htmlFor={`enq-months-${propertyId}`} className="block text-xs font-medium text-slate-700">
            Proposed Duration (months)
          </label>
          <input
            id={`enq-months-${propertyId}`}
            type="number"
            min="1"
            max="360"
            value={proposedMonths}
            onChange={(e) => setProposedMonths(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
          />
        </div>
      </div>
      <button
        type="submit"
        disabled={busy}
        className="rounded-lg bg-kishaan-green px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
      >
        {busy ? "Sending..." : "Submit Enquiry"}
      </button>
    </form>
  );
}
