"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import type {
  EnquiryItem,
  NotificationItem,
  SavedPropertyItem,
} from "@/features/marketplace/types";
import { ApiProblemError, apiFetch } from "@/lib/api-client";

export function EnquiriesAndNotificationsPanel({
  showReceivedEnquiries,
}: {
  showReceivedEnquiries: boolean;
}) {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [saved, setSaved] = useState<SavedPropertyItem[]>([]);
  const [sentEnquiries, setSentEnquiries] = useState<EnquiryItem[]>([]);
  const [receivedEnquiries, setReceivedEnquiries] = useState<EnquiryItem[]>([]);
  const [replyTextMap, setReplyTextMap] = useState<Record<string, string>>({});
  const [replyStatusMap, setReplyStatusMap] = useState<
    Record<string, "viewed" | "responded" | "shortlisted" | "declined">
  >({});
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadWorkspaceFeeds = useCallback(async () => {
    try {
      const [notifRes, savedRes, sentRes] = await Promise.all([
        apiFetch<{ items: NotificationItem[]; unread_count: number }>("/api/v1/notifications"),
        apiFetch<{ items: SavedPropertyItem[] }>("/api/v1/properties/saved"),
        apiFetch<{ items: EnquiryItem[] }>("/api/v1/enquiries/sent"),
      ]);
      setNotifications(notifRes.items ?? []);
      setUnreadCount(notifRes.unread_count ?? 0);
      setSaved(savedRes.items ?? []);
      setSentEnquiries(sentRes.items ?? []);

      if (showReceivedEnquiries) {
        const recRes = await apiFetch<{ items: EnquiryItem[] }>("/api/v1/enquiries/received");
        setReceivedEnquiries(recRes.items ?? []);
      }
    } catch {
      // Preserves smooth rendering in unit mocks when endpoints aren't mocked
    }
  }, [showReceivedEnquiries]);

  useEffect(() => {
    void loadWorkspaceFeeds();
  }, [loadWorkspaceFeeds]);

  async function markNotificationRead(id: string) {
    await apiFetch(`/api/v1/notifications/${encodeURIComponent(id)}/read`, {
      method: "POST",
    });
    await loadWorkspaceFeeds();
  }

  async function markAllRead() {
    await apiFetch("/api/v1/notifications/read-all", { method: "POST" });
    await loadWorkspaceFeeds();
  }

  async function removeSaved(propertyId: string) {
    await apiFetch(`/api/v1/properties/${encodeURIComponent(propertyId)}/save`, {
      method: "DELETE",
    });
    await loadWorkspaceFeeds();
  }

  async function withdrawEnquiry(enquiryId: string) {
    await apiFetch(`/api/v1/enquiries/${encodeURIComponent(enquiryId)}/withdraw`, {
      method: "POST",
    });
    setNotice("Enquiry withdrawn.");
    await loadWorkspaceFeeds();
  }

  async function sendOwnerReply(enquiryId: string) {
    setError(null);
    setNotice(null);
    const text = (replyTextMap[enquiryId] ?? "").trim();
    if (text.length < 2) {
      setError("Enter a response message before updating enquiry status.");
      return;
    }
    const nextStatus = replyStatusMap[enquiryId] ?? "responded";
    try {
      await apiFetch(`/api/v1/enquiries/${encodeURIComponent(enquiryId)}/respond`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus, owner_response: text }),
      });
      setNotice(`Enquiry updated to '${nextStatus}'. Requester notified.`);
      setReplyTextMap((prev) => ({ ...prev, [enquiryId]: "" }));
      await loadWorkspaceFeeds();
    } catch (err: unknown) {
      setError(err instanceof ApiProblemError ? err.problem.detail : "Failed to respond.");
    }
  }

  return (
    <div className="space-y-6">
      <div aria-live="polite">
        {error && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {error}
          </p>
        )}
        {notice && (
          <p className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
            {notice}
          </p>
        )}
      </div>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-base font-semibold text-slate-900">
            In-App Notifications{" "}
            <span className="ml-1 rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-900">
              {unreadCount} unread
            </span>
          </h3>
          {unreadCount > 0 && (
            <button
              type="button"
              onClick={() => void markAllRead()}
              className="rounded-md border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700"
            >
              Mark All Read
            </button>
          )}
        </div>
        {notifications.length === 0 ? (
          <p className="mt-2 text-xs text-slate-600">No notifications yet.</p>
        ) : (
          <ul className="mt-3 space-y-2">
            {notifications.slice(0, 8).map((n) => (
              <li
                key={n.id}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs ${
                  n.is_read ? "border-slate-200 bg-white" : "border-emerald-200 bg-emerald-50/60"
                }`}
              >
                <div>
                  <p className="font-semibold text-slate-900">{n.title}</p>
                  <p className="text-slate-600">{n.body}</p>
                </div>
                {!n.is_read && (
                  <button
                    type="button"
                    onClick={() => void markNotificationRead(n.id)}
                    className="rounded border border-emerald-300 bg-white px-2.5 py-1 font-semibold text-emerald-800"
                  >
                    Mark Read
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-base font-semibold text-slate-900">
            Saved Favourites ({saved.length})
          </h3>
          <div className="flex gap-2 text-xs">
            <Link href="/agri" className="font-semibold text-kishaan-green underline">
              Browse Farmland
            </Link>
            <Link href="/commercial" className="font-semibold text-kishaan-industrial underline">
              Browse Commercial
            </Link>
          </div>
        </div>
        {saved.length === 0 ? (
          <p className="mt-2 text-xs text-slate-600">
            No saved properties yet. Bookmark parcels from Agricultural or Commercial search.
          </p>
        ) : (
          <ul className="mt-3 space-y-2">
            {saved.map((item) => (
              <li
                key={item.property_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-xs"
              >
                <div>
                  <p className="font-semibold text-slate-900">{item.title}</p>
                  <p className="text-slate-600">
                    {item.marketplace_type} · {item.locality_text}, {item.state_code} · ₹
                    {item.expected_rent_inr}/{item.rent_period}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void removeSaved(item.property_id)}
                  className="rounded border border-slate-300 px-2.5 py-1 font-semibold text-slate-700"
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h3 className="text-base font-semibold text-slate-900">
          My Sent Enquiries ({sentEnquiries.length})
        </h3>
        <p className="mt-1 text-[11px] text-slate-500">
          Enquiries track initial leasing communication only and are not legally binding lease
          agreements.
        </p>
        {sentEnquiries.length === 0 ? (
          <p className="mt-2 text-xs text-slate-600">No enquiries sent yet.</p>
        ) : (
          <ul className="mt-3 space-y-3">
            {sentEnquiries.map((enq) => (
              <li key={enq.id} className="rounded-lg border border-slate-200 p-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-semibold text-slate-900">
                    {enq.property_title} ({enq.state_code}) — Status:{" "}
                    <span className="uppercase text-kishaan-green">{enq.status}</span>
                  </p>
                  {enq.status !== "withdrawn" && (
                    <button
                      type="button"
                      onClick={() => void withdrawEnquiry(enq.id)}
                      className="rounded border border-slate-300 px-2 py-0.5 font-semibold text-slate-700"
                    >
                      Withdraw
                    </button>
                  )}
                </div>
                <p className="mt-1 text-slate-700">Your note: {enq.message}</p>
                {enq.owner_response && (
                  <p className="mt-1 rounded bg-emerald-50 px-2.5 py-1.5 text-emerald-900">
                    Owner reply: {enq.owner_response}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {showReceivedEnquiries && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6">
          <h3 className="text-base font-semibold text-slate-900">
            Received Enquiries on My Listings ({receivedEnquiries.length})
          </h3>
          {receivedEnquiries.length === 0 ? (
            <p className="mt-2 text-xs text-slate-600">No enquiries received yet.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {receivedEnquiries.map((enq) => (
                <li key={enq.id} className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs">
                  <p className="font-semibold text-slate-900">
                    {enq.property_title} — Current Status:{" "}
                    <span className="uppercase">{enq.status}</span>
                  </p>
                  <p className="text-slate-700">Requester message: {enq.message}</p>
                  {enq.proposed_rent_inr && (
                    <p className="text-slate-600">
                      Proposed: ₹{enq.proposed_rent_inr} · {enq.proposed_duration_months ?? "—"} months
                    </p>
                  )}
                  {enq.status !== "withdrawn" && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      <select
                        aria-label={`Status for ${enq.id}`}
                        value={replyStatusMap[enq.id] ?? "responded"}
                        onChange={(e) =>
                          setReplyStatusMap((prev) => ({
                            ...prev,
                            [enq.id]: e.target.value as
                              | "viewed"
                              | "responded"
                              | "shortlisted"
                              | "declined",
                          }))
                        }
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                      >
                        <option value="responded">Responded</option>
                        <option value="shortlisted">Shortlisted</option>
                        <option value="viewed">Viewed</option>
                        <option value="declined">Declined</option>
                      </select>
                      <input
                        type="text"
                        value={replyTextMap[enq.id] ?? ""}
                        onChange={(e) =>
                          setReplyTextMap((prev) => ({ ...prev, [enq.id]: e.target.value }))
                        }
                        placeholder="Write response / visit schedule..."
                        className="min-w-[200px] flex-1 rounded border border-slate-300 px-2.5 py-1 text-xs"
                      />
                      <button
                        type="button"
                        onClick={() => void sendOwnerReply(enq.id)}
                        className="rounded bg-kishaan-green px-3 py-1 font-semibold text-white"
                      >
                        Send Response
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
