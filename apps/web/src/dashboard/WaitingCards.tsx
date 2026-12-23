import React, { useCallback, useEffect, useRef, useState } from "react";
import { creationRequest } from "../creations/api";
import { InteractionCard } from "../lean/LeanMessage";
import type { LeanSegment } from "../lean/types";

/** What the backend keeps for an approval or question that no running turn is waiting on (approvals.waiting_cards). */
export type SavedCard = {
  id: string; work_id: string; agent_id: string; kind: string; tool: string; summary: string; reason: string;
  args?: Record<string, unknown>; question?: string; options?: string[]; allow_other?: boolean;
  recovered?: boolean; open?: boolean; expired?: boolean;
};
type Agent = { id: string; name: string };

/** The ones an answer still helps: the rest is history. */
export const openCards = (items: SavedCard[]) => items.filter(card => card.recovered && card.open);

export const cardSegment = (card: SavedCard): Extract<LeanSegment, { kind: "approval" }> => ({
  kind: "approval", step: 0, id: card.id, tool: card.tool, summary: card.summary, reason: card.reason, args: card.args,
  decision: "", grantable: false, persistable: false,
  ...(card.kind === "question" ? { question: card.question || card.summary, options: card.options || [], allowOther: Boolean(card.allow_other) } : {}),
});

export function WaitingCard({ card, agent, onDecide, onDismiss }: {
  card: SavedCard; agent: Agent; onDecide(id: string, decision: string): Promise<void>; onDismiss(card: SavedCard): Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const question = card.kind === "question";
  const dismiss = () => { setBusy(true); void onDismiss(card).finally(() => setBusy(false)); };
  if (card.expired) return (
    <div className="lm-approval" role="group" aria-label={`Too late to answer: ${card.summary}`}>
      <div className="lm-approval-text">
        <span className="lm-approval-kicker">Waited for more than a day</span>
        <strong>{card.question || card.summary}</strong>
        <span className="lm-approval-reason">It can't go on any more. Ask {agent.name} again if you still want it.</span>
      </div>
      <div className="lm-approval-actions"><button type="button" className="es-btn" disabled={busy} onClick={dismiss}>Dismiss</button></div>
    </div>
  );
  return (
    <div className="wc-card">
      <p className="wc-note">{agent.name} stopped here and still waits for you.
        {question ? <button type="button" className="es-btn es-btn-quiet" disabled={busy} onClick={dismiss}>Leave it</button> : null}</p>
      <InteractionCard seg={cardSegment(card)} agent={agent} onDecide={onDecide} />
    </div>
  );
}

/** Approvals and questions in this chat that outlived their turn, for example because EchoSpeak restarted.
 *  They used to show only inside Activity. An answer also lets the work go on. */
export function WaitingCards({ apiBase, sessionId, streaming, status, agents, onChanged }: {
  apiBase: string; sessionId: string; streaming: boolean;
  /** The chat's state in the left bar: a change means there may be something new to show. */
  status?: string;
  agents: Agent[];
  /** Something was answered, or the work ended: read the chat and the left bar again. */
  onChanged(sessionId: string): void;
}) {
  const [cards, setCards] = useState<SavedCard[]>([]);
  const [going, setGoing] = useState("");
  const [stuck, setStuck] = useState<{ workId: string; error: string } | null>(null);
  const here = useRef(sessionId);
  here.current = sessionId;
  const nameOf = (id: string) => agents.find(agent => agent.id === id)?.name || "Echo";

  const load = useCallback(async () => {
    if (!sessionId) return;
    const found = await creationRequest(apiBase, `/lean/approvals?session_id=${encodeURIComponent(sessionId)}`);
    if (here.current === sessionId) setCards(openCards(found.items || []));
  }, [apiBase, sessionId]);
  useEffect(() => { setCards([]); setGoing(""); setStuck(null); }, [sessionId]);
  useEffect(() => {
    if (streaming) { setCards([]); return; }
    void load().catch(() => { /* the left bar asks again soon, and that brings us back here */ });
  }, [load, streaming, status]);

  const work = async (workId: string, action: string) => {
    const saved = await creationRequest(apiBase, `/lean/work?session_id=${encodeURIComponent(sessionId)}`);
    const row = (saved.works || []).find((item: { id: string }) => item.id === workId);
    if (!row) throw new Error("This work is no longer waiting.");
    return creationRequest(apiBase, `/lean/work/${encodeURIComponent(workId)}`, "POST", { action, revision: row.revision, session_id: sessionId });
  };
  const goOn = async (workId: string, agent: string) => {
    const chat = sessionId;
    setStuck(null); setGoing(agent);
    try { await work(workId, "resume"); }
    catch (error) { if (here.current === chat) setStuck({ workId, error: error instanceof Error ? error.message : String(error) }); }
    finally { if (here.current === chat) setGoing(""); onChanged(chat); void load().catch(() => {}); }
  };
  const decide = async (id: string, decision: string) => {
    const card = cards.find(item => item.id === id);
    const answer = await creationRequest(apiBase, `/lean/approvals/${encodeURIComponent(id)}`, "POST", { decision });
    setCards(current => current.filter(item => item.id !== id));
    onChanged(sessionId);
    if (answer.resume_work_id && decision !== "deny") void goOn(answer.resume_work_id, nameOf(card?.agent_id || ""));
  };
  const dismiss = async (card: SavedCard) => {
    try {
      await work(card.work_id, "cancelled");
      setCards(current => current.filter(item => item.id !== card.id));
    } catch { await load().catch(() => {}); }
    onChanged(sessionId);
  };

  if (streaming || (!cards.length && !going && !stuck)) return null;
  return (
    <aside className="lm-pending-interactions" aria-label="Waiting for you">
      {cards.map(card => <WaitingCard key={card.id} card={card} agent={{ id: card.agent_id, name: nameOf(card.agent_id) }} onDecide={decide} onDismiss={dismiss} />)}
      {going ? <p className="wc-note" role="status">{going} is going on with the work. The answer appears here when it is done.</p> : null}
      {stuck ? <p className="wc-note" role="alert">Your answer is saved, but the work didn't go on: {stuck.error}
        <button type="button" className="es-btn" onClick={() => void goOn(stuck.workId, "Echo")}>Try again</button></p> : null}
    </aside>
  );
}
