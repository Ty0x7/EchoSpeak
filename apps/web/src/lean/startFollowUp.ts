/**
 * Start a chat's next queued follow-up, or leave it queued.
 *
 * Claiming takes the message off the backend's queue, so from then on this must either send it or put it back in
 * its place: the owner may open another chat, or send something else, while the claim is on its way.
 */
export type ClaimedFollowUp = { message: string; client_request_id: string; claim_id?: string };

/** Chats with a claim on its way (true: from Run next). Two at once could run queued messages out of order. */
const claiming = new Map<string, boolean>();

export async function startFollowUp({ apiBase, session, canStart, send, keep, force = false }: {
  apiBase: string;
  session: string;
  /** This chat is open and nothing is running in it. */
  canStart(): boolean;
  send(message: string): void;
  /** The backend won't take the message back: the owner must still see it. */
  keep(item: ClaimedFollowUp): void;
  /** Run next: the owner's explicit go-ahead after Stop. */
  force?: boolean;
}): Promise<void> {
  // Run next may pass an automatic claim: after Stop that one gets nothing.
  while (canStart() && !(force ? claiming.get(session) : claiming.has(session))) {
    claiming.set(session, force);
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
      if (!(await putBack(apiBase, session, payload.item))) { keep(payload.item); return; }
    } finally {
      claiming.delete(session);
    }
    force = false;
  }
}

/** True once the backend has it (or the chat is gone). The claim's id makes a repeat harmless. */
export async function putBack(apiBase: string, session: string, item: ClaimedFollowUp, tries = 6): Promise<boolean> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      const response = await fetch(`${apiBase}/query/queue`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thread_id: session, message: item.message, client_request_id: item.client_request_id, claim_id: item.claim_id }),
      });
      if (response.ok || response.status === 404 || response.status === 409) return true;
    } catch {
      // Offline for a moment.
    }
    if (attempt >= tries) return false;
    await new Promise((resolve) => setTimeout(resolve, 250 * 2 ** attempt));
  }
}
