// Reminders that fire (apps/backend/agent/reminders.py) post into a chat and queue a notification
// (agent/notifications.py). The desktop shell shows those as Windows notifications itself, even
// from the tray; this feed lets the open window refresh the chat it landed in, and in a plain
// browser shows a browser notification instead.

export type FeedItem = { seq: number; title: string; body: string; session_id: string; kind: string; shown_by?: string };

/** What to do with one poll: the newest sequence seen, chats to refresh, and items to notify about. */
export function applyFeed(
  latestSeen: number,
  data: { items?: FeedItem[]; latest?: number },
  activeSessionId: string,
  desktop: boolean,
): { latest: number; refresh: string[]; notify: FeedItem[] } {
  const latest = Number(data?.latest ?? latestSeen);
  // The first poll only learns where the feed is, so old items don't pop up when the window opens.
  if (latestSeen < 0) return { latest, refresh: [], notify: [] };
  const items = (Array.isArray(data?.items) ? data.items : []).filter((item) => item.seq > latestSeen);
  const refresh = [...new Set(items.filter((i) => i.session_id && i.session_id === activeSessionId).map((i) => i.session_id))];
  return { latest: Math.max(latest, latestSeen), refresh, notify: desktop ? [] : items.filter((i) => !i.shown_by) };
}

/**
 * Browser notifications for reminder items, only when the browser allows them (asks once). The page first takes
 * ownership at the backend (POST /lean/notifications/web-claim) and shows just the items it won, so a reminder the
 * OS or the desktop app already showed is never shown twice. Without permission it claims nothing, and the
 * backend shows the reminder through the desktop's notifications instead.
 */
export async function browserNotify(apiBase: string, items: FeedItem[]): Promise<void> {
  if (typeof Notification === "undefined" || !items.length) return;
  try {
    if (Notification.permission === "default") await Notification.requestPermission();
    if (Notification.permission !== "granted") return;
    const resp = await fetch(`${apiBase}/lean/notifications/web-claim`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seqs: items.map((i) => i.seq) }),
    });
    if (!resp.ok) return;
    const won = new Set<number>(((await resp.json()) as { seqs?: number[] }).seqs ?? []);
    for (const item of items) if (won.has(item.seq)) new Notification(item.title, { body: item.body });
  } catch {
    // Notifications are a convenience; the reminder is already in its chat.
  }
}
