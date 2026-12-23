/**
 * Start a chat's next queued follow-up, or leave it queued.
 *
 * Claiming takes the message off the backend's queue, so from then on this must either send it or put it back in
 * its place: the owner may open another chat, or send something else, while the claim is on its way.
 */
type FollowUp = { message: string; client_request_id: string };

/** Chats with a claim on its way: two at once could run queued messages out of order. */
const claiming = new Set<string>();

export async function startFollowUp({ apiBase, session, canStart, send, force = false }: {
  apiBase: string;
  session: string;
  /** This chat is open and nothing is running in it. */
  canStart(): boolean;
  send(message: string): void;
  /** Run next: the owner's explicit go-ahead after Stop. */
  force?: boolean;
}): Promise<void> {
  while (canStart() && (force || !claiming.has(session))) {
    claiming.add(session);
    try {
      const response = await fetch(
        `${apiBase}/query/queue/claim?thread_id=${encodeURIComponent(session)}${force ? "&force=true" : ""}`,
        { method: "POST" },
      );
      if (!response.ok) return;
      const payload = await response.json();
      const message = String(payload?.item?.message || "").trim();
      if (!payload?.claimed || !message) return;
      if (canStart()) { send(message); return; }
      await putBack(apiBase, session, payload.item);
    } finally {
      claiming.delete(session);
    }
    force = false;
  }
}

/** Nothing else holds the message now, so keep trying until the backend has it (or the chat is gone). */
async function putBack(apiBase: string, session: string, item: FollowUp): Promise<void> {
  for (let wait = 500; ; wait = Math.min(wait * 2, 30000)) {
    try {
      const response = await fetch(`${apiBase}/query/queue`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thread_id: session, message: item.message, client_request_id: item.client_request_id, first: true }),
      });
      if (response.ok || response.status === 404 || response.status === 409) return;
    } catch {
      // Offline for a moment.
    }
    await new Promise((resolve) => setTimeout(resolve, wait));
  }
}
