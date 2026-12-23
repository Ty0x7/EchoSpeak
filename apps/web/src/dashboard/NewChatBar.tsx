import React, { useCallback, useRef, useState } from "react";
import { WorkspacePopover } from "../components/WorkspacePopover";
import { AgentAvatar } from "../lean/LeanMessage";
import { AvatarStack } from "../lean/Roster";
import { agentJob } from "../app/chatList";
import type { LeanPersona, LeanRoom } from "../lean/types";
import "./newChat.css";

const Chevron = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="m7 10 5 5 5-5" /></svg>;

/**
 * The first line of a new chat's message box: who answers. Echo is chosen until you pick someone.
 * It is gone once the chat has started, because who answers then stays the same (PUT /lean/threads/{id}/agent).
 */
export function NewChatBar({ agents, room, onAgent, onSeveral }: {
  agents: LeanPersona[]; room: LeanRoom | null;
  onAgent(id: string): Promise<void>; onSeveral(): void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const whoRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(false), []);
  const run = async (work: () => Promise<void>) => {
    setOpen(false); setError(""); setBusy(true);
    try { await work(); } catch (problem) { setError(problem instanceof Error ? problem.message : "That didn't work. Try again."); }
    finally { setBusy(false); }
  };
  const chosenId = room?.kind === "direct" ? room.agent_ids[0] : "echo";
  const chosen = agents.find(agent => agent.id === chosenId);
  const name = chosen?.name || (chosenId === "echo" ? "Echo" : room?.name || "Echo");
  const team = room?.kind === "group" ? room.agent_ids.map(id => agents.find(agent => agent.id === id)).filter(Boolean) as LeanPersona[] : [];
  return (
    <div className="nc-bar">
      <span className="nc-word">To</span>
      {room?.kind === "group" ? <span className="nc-pick is-fixed"><AvatarStack agents={team} size={18} max={3} /><b>{room.name}</b></span> : (
        <button type="button" ref={whoRef} className="nc-pick" disabled={busy} aria-haspopup="dialog" aria-expanded={open}
          aria-label={`Who answers: ${name}`} onClick={() => setOpen(!open)}>
          <AgentAvatar id={chosenId} name={name} size={19} /><b>{name}</b><Chevron />
        </button>
      )}
      {error ? <span className="nc-error" role="alert">{error}</span> : null}
      {open ? <WorkspacePopover anchor={whoRef} label="Who should answer?" width={330} onClose={close} className="nc-menu">
        <p>Who should answer?</p>
        {agents.map(agent => (
          <button key={agent.id} type="button" aria-pressed={agent.id === chosenId} onClick={() => void run(() => onAgent(agent.id))}>
            <AgentAvatar id={agent.id} name={agent.name} size={30} />
            <span><strong>{agent.name}</strong><small>{agentJob(agent)}</small></span>
          </button>
        ))}
        <button type="button" className="nc-last" onClick={() => { setOpen(false); onSeveral(); }}>
          <span className="nc-tile" aria-hidden><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M4 5h11v8H8l-4 3zM18 9h2v10l-3-2.500h-7V16" /></svg></span>
          <span><strong>Several agents…</strong><small>Start a group chat</small></span>
        </button>
      </WorkspacePopover> : null}
    </div>
  );
}
