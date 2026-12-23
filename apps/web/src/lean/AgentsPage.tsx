import React from "react";
import { AgentAvatar } from "./LeanMessage";
import { AvatarStack } from "./Roster";
import { PageShell, ago } from "./Pages";
import { describeSchedule } from "../settings/SettingsPanel";
import { agentAbilities, agentJob, agentNow, chatTitle, chatsWith, groupsWith, plainSchedule, type RoutineRow } from "../app/chatList";
import type { OverviewRow } from "../app/sessionOverview";
import type { LeanPersona, LeanRoom } from "./types";
import { AllTasks } from "../widgets/work";
import "./agentsPage.css";

type Props = {
  agents: LeanPersona[]; rooms: LeanRoom[]; chats: OverviewRow[]; routines: RoutineRow[];
  /** The agent whose own page is open; empty shows the team. */
  agentId: string;
  onAgent(id: string): void;
  onNewChat(agent: LeanPersona): void;
  onOpenChat(id: string): void;
  onOpenGroup(room: LeanRoom): void;
  onEdit(agent: LeanPersona): void;
  onNewAgent(): void;
  onRoutines(): void;
  apiBase: string;
};

/** Seconds from the backend, milliseconds for the screen. */
const since = (seconds: number) => ago(Number(seconds || 0) * 1000);
const chatCount = (count: number) => (count === 1 ? "1 chat" : `${count} chats`);
const TAG = { needs: "Needs you", working: "Working", failed: "Last run failed" } as const;

function Tag({ state }: { state: string }) {
  const label = TAG[state as keyof typeof TAG];
  return label ? <span className={`ap-tag is-${state}`}>{label}</span> : null;
}

function Groups({ rooms, agents, onOpen }: { rooms: LeanRoom[]; agents: LeanPersona[]; onOpen(room: LeanRoom): void }) {
  return <>{rooms.map(room => {
    const members = room.agent_ids.map(id => agents.find(agent => agent.id === id)).filter(Boolean) as LeanPersona[];
    return <button type="button" className="ap-line" key={room.id} onClick={() => onOpen(room)}>
      <AvatarStack agents={members} size={26} max={4} />
      <span><strong>{room.name}</strong><small>{room.last_preview || members.map(member => member.name).join(", ")}</small></span>
      <time>{since(room.last_message_at)}</time>
    </button>;
  })}</>;
}

/** The team: one card per agent, with its job, what it is doing now and its chats. */
function Team({ agents, rooms, chats, onAgent, onNewChat, onOpenChat, onOpenGroup, onNewAgent, apiBase }: Props) {
  const team = agents.slice().sort((a, b) => Number(b.id === "echo") - Number(a.id === "echo"));
  const groups = groupsWith(rooms);
  return (
    <PageShell title="Agents" lead="Your team. Each agent has its own job, instructions and chats."
      action={<button type="button" className="es-btn es-btn-primary" onClick={onNewAgent}>New agent</button>}>
      <div className="ap-grid">
        {team.map(agent => {
          const own = chatsWith(chats, agent.id);
          const now = agentNow(own);
          return <article className="ap-card" key={agent.id} aria-label={agent.name}>
            <header>
              <AgentAvatar id={agent.id} name={agent.name} size={46} />
              <div><h2>{agent.name}</h2><p>{agentJob(agent)}</p></div>
              <Tag state={now.state} />
            </header>
            <p className="ap-now">{now.lead}{now.chat ? <> <b>{chatTitle(now.chat)}</b>{now.state === "idle" ? `, ${since(now.chat.last_active_at)}` : ""}</> : null}</p>
            <footer>
              <span>{chatCount(own.length)}</span>
              <button type="button" className="es-btn es-btn-sm" onClick={() => onAgent(agent.id)} aria-label={`Open ${agent.name}`}>Open</button>
              <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={() => onNewChat(agent)} aria-label={`New chat with ${agent.name}`}>New chat</button>
            </footer>
          </article>;
        })}
        <button type="button" className="ap-card ap-add" onClick={onNewAgent}>
          <strong>Add someone new</strong><span>Give them a name, a job and what they may use.</span>
        </button>
      </div>
      {groups.length ? <section className="ap-section" aria-label="Working together"><h2>Working together</h2>
        <div className="ap-list"><Groups rooms={groups} agents={agents} onOpen={onOpenGroup} /></div></section> : null}
      <AllTasks apiBase={apiBase} people={agents} onOpenChat={onOpenChat} chatName={id => { const chat = chats.find(row => row.thread_id === id); return chat ? chatTitle(chat) : ""; }} />
    </PageShell>
  );
}

/** One agent: all its chats, what it runs by itself and the groups it is in. */
function OneAgent({ agent, ...props }: Props & { agent: LeanPersona }) {
  const own = chatsWith(props.chats, agent.id);
  const groups = groupsWith(props.rooms, agent.id);
  const routines = props.routines.filter(routine => routine.agent_id === agent.id && !(routine.trigger_type === "once" && !routine.enabled));
  const model = agent.model?.model_id ? `Uses ${agent.model.model_id.split("/").pop()}` : "Uses the app's model";
  return (
    <PageShell title={agent.name} lead={agentJob(agent)}
      back={<button type="button" className="ap-back" onClick={() => props.onAgent("")}><span aria-hidden>‹</span> Agents</button>}
      face={<AgentAvatar id={agent.id} name={agent.name} size={64} />}
      note={[model, agentAbilities(agent)].filter(Boolean).join(" · ")}
      action={<>
        <button type="button" className="es-btn" onClick={() => props.onEdit(agent)}>Edit</button>
        <button type="button" className="es-btn es-btn-primary" onClick={() => props.onNewChat(agent)}>New chat with {agent.name}</button>
      </>}>
      <div className="ap-two">
        <section className="ap-panel" aria-label={`Chats with ${agent.name}`}>
          <h2>Chats with {agent.name}</h2>
          {own.length ? own.map(chat => (
            <button type="button" className="ap-line" key={chat.thread_id} onClick={() => props.onOpenChat(chat.thread_id)}>
              <span><strong>{chatTitle(chat)}</strong><small>{chat.preview || chat.last_request || ""}</small></span>
              <Tag state={agentNow([chat]).state} />
              {chat.project?.name ? <span className="ap-tag">{chat.project.name}</span> : null}
              <time>{since(chat.last_active_at)}</time>
            </button>
          )) : <p className="ap-none">No chats yet. Start one with the button above.</p>}
        </section>
        <div className="ap-side">
          <section className="ap-panel" aria-label="Runs by itself">
            <h2>Runs by itself</h2>
            {routines.length ? routines.map(routine => (
              <button type="button" className="ap-line" key={routine.id} onClick={props.onRoutines}>
                <span><strong>{routine.name}</strong><small>{(routine.trigger_type === "schedule" && routine.kind !== "reminder" && plainSchedule(routine.schedule)) || describeSchedule(routine as Parameters<typeof describeSchedule>[0])}</small></span>
                {!routine.enabled ? <span className="ap-tag">Off</span> : routine.last_result_status === "failed" ? <Tag state="failed" /> : null}
              </button>
            )) : <p className="ap-none">Nothing yet. Routines are set up on the Routines page.</p>}
          </section>
          <section className="ap-panel" aria-label="Works with others">
            <h2>Works with others</h2>
            {groups.length ? <Groups rooms={groups} agents={props.agents} onOpen={props.onOpenGroup} /> : <p className="ap-none">In no group chat yet.</p>}
          </section>
        </div>
      </div>
    </PageShell>
  );
}

export function AgentsPage(props: Props) {
  const agent = props.agents.find(item => item.id === props.agentId);
  return agent ? <OneAgent key={agent.id} {...props} agent={agent} /> : <Team {...props} />;
}
