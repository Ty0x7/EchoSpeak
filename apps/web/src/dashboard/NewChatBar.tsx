import React, { useCallback, useRef, useState } from "react";
import { WorkspacePopover } from "../components/WorkspacePopover";
import { AgentAvatar } from "../lean/LeanMessage";
import { AvatarStack } from "../lean/Roster";
import { agentJob } from "../app/chatList";
import type { LeanPersona, LeanRoom } from "../lean/types";
import "./newChat.css";

type Project = { id: string; name: string; workspace_root?: string; archived?: boolean };

const Chevron = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="m7 10 5 5 5-5" /></svg>;
const Folder = () => <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M3.5 8V6.500A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.500v9A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.500z" /></svg>;

/**
 * The first line of a new chat's message box: who answers, and in which project. Echo is chosen until you pick someone.
 * It is gone once the chat has started, because who answers then stays the same (PUT /lean/threads/{id}/agent).
 */
export function NewChatBar({ agents, room, projects, projectId, onAgent, onSeveral, onProject, onFolder }: {
  agents: LeanPersona[]; room: LeanRoom | null; projects: Project[]; projectId: string;
  onAgent(id: string): Promise<void>; onSeveral(): void;
  /** An empty id means no project. */
  onProject(id: string): Promise<void>; onFolder(): Promise<void>;
}) {
  const [open, setOpen] = useState<"" | "who" | "project">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const whoRef = useRef<HTMLButtonElement>(null);
  const projectRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(""), []);
  const run = async (work: () => Promise<void>) => {
    setOpen(""); setError(""); setBusy(true);
    try { await work(); } catch (problem) { setError(problem instanceof Error ? problem.message : "That didn't work. Try again."); }
    finally { setBusy(false); }
  };
  const chosenId = room?.kind === "direct" ? room.agent_ids[0] : "echo";
  const chosen = agents.find(agent => agent.id === chosenId);
  const name = chosen?.name || (chosenId === "echo" ? "Echo" : room?.name || "Echo");
  const project = projects.find(item => item.id === projectId);
  const team = room?.kind === "group" ? room.agent_ids.map(id => agents.find(agent => agent.id === id)).filter(Boolean) as LeanPersona[] : [];
  return (
    <div className="nc-bar">
      <span className="nc-word">To</span>
      {room?.kind === "group" ? <span className="nc-pick is-fixed"><AvatarStack agents={team} size={18} max={3} /><b>{room.name}</b></span> : (
        <button type="button" ref={whoRef} className="nc-pick" disabled={busy} aria-haspopup="dialog" aria-expanded={open === "who"}
          aria-label={`Who answers: ${name}`} onClick={() => setOpen(open === "who" ? "" : "who")}>
          <AgentAvatar id={chosenId} name={name} size={19} /><b>{name}</b><Chevron />
        </button>
      )}
      <span className="nc-word">in</span>
      <button type="button" ref={projectRef} className="nc-pick" disabled={busy} aria-haspopup="dialog" aria-expanded={open === "project"}
        aria-label={`Project: ${project?.name || "none"}`} title={project?.workspace_root || undefined} onClick={() => setOpen(open === "project" ? "" : "project")}>
        <Folder /><b>{project?.name || "No project"}</b><Chevron />
      </button>
      {error ? <span className="nc-error" role="alert">{error}</span> : null}
      {open === "who" ? <WorkspacePopover anchor={whoRef} label="Who should answer?" width={330} onClose={close} className="nc-menu">
        <p>Who should answer?</p>
        {agents.map(agent => (
          <button key={agent.id} type="button" aria-pressed={agent.id === chosenId} onClick={() => void run(() => onAgent(agent.id))}>
            <AgentAvatar id={agent.id} name={agent.name} size={30} />
            <span><strong>{agent.name}</strong><small>{agentJob(agent)}</small></span>
          </button>
        ))}
        <button type="button" className="nc-last" onClick={() => { setOpen(""); onSeveral(); }}>
          <span className="nc-tile" aria-hidden><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M4 5h11v8H8l-4 3zM18 9h2v10l-3-2.500h-7V16" /></svg></span>
          <span><strong>Several agents…</strong><small>Start a group chat</small></span>
        </button>
      </WorkspacePopover> : null}
      {open === "project" ? <WorkspacePopover anchor={projectRef} label="Which project?" width={330} onClose={close} className="nc-menu">
        <p>Which project?</p>
        <button type="button" aria-pressed={!project} onClick={() => void run(() => onProject(""))}><span><strong>No project</strong><small>Just a chat</small></span></button>
        {projects.filter(item => !item.archived).map(item => (
          <button key={item.id} type="button" aria-pressed={item.id === projectId} onClick={() => void run(() => onProject(item.id))}>
            <span className="nc-tile" aria-hidden><Folder /></span>
            <span><strong>{item.name}</strong><small>{item.workspace_root || ""}</small></span>
          </button>
        ))}
        <button type="button" className="nc-last" onClick={() => void run(onFolder)}><span className="nc-tile" aria-hidden>+</span><span><strong>Choose a folder…</strong><small>It becomes a project</small></span></button>
      </WorkspacePopover> : null}
    </div>
  );
}
