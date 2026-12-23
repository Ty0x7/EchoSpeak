import React from "react";
import { AgentAvatar } from "../lean/LeanMessage";
import { groupChats, needsYou } from "../app/chatList";
import { SCOPE_LABEL, STATUS_LABEL, scopes as scopeList, type Scope } from "../app/sessionOverview";
import "./chatList.css";

export type ChatRow = {
  id: string; name: string; at: number; status?: string;
  /** Second line: who answers and the project. */
  detail?: string;
  /** Whose faces the row shows. */
  agents?: { id: string; name: string }[];
};

/** One face, or the first and the last of a group, one in front of the other. */
export function ChatFaces({ agents, size = 28 }: { agents: { id: string; name: string }[]; size?: number }) {
  const people = agents.length ? agents : [{ id: "echo", name: "Echo" }];
  if (people.length === 1) return <span className="cl-faces" style={{ width: size, height: size }}><AgentAvatar id={people[0].id} name={people[0].name} size={size} /></span>;
  const small = Math.round(size * 0.7);
  return <span className="cl-faces is-pair" style={{ width: size, height: size }}>
    <AgentAvatar id={people[0].id} name={people[0].name} size={small} />
    <AgentAvatar id={people[people.length - 1].id} name={people[people.length - 1].name} size={small} />
  </span>;
}

/**
 * The left bar's one list: every chat once, whoever answers in it. What waits for you is first, then the rest by day.
 */
export function ChatList({ rows, activeId, workingIds, hydrating, hidden, scope, projectId, onScope, onSelect, onRename, onDelete, now }: {
  rows: ChatRow[]; activeId: string; workingIds?: Set<string>; hydrating?: boolean; hidden?: boolean;
  scope: Scope; projectId: string; onScope(scope: Scope): void;
  onSelect(id: string): void; onRename(id: string, title: string): void; onDelete(id: string): void;
  /** The time the days are counted from; tests set it. */
  now?: number;
}) {
  const groups = groupChats(rows, now);
  return (
    <section className="cl" id="es-sec-chats" aria-label="Chats" hidden={hidden}>
      <div className="cl-head">
        <span>Chats</span>
        <select aria-label="Show chats with" value={scope} onChange={event => onScope(event.target.value as Scope)}>
          {scopeList(projectId).map(id => <option key={id} value={id}>{SCOPE_LABEL[id]}</option>)}
        </select>
      </div>
      <div className="cl-scroll">
        {hydrating ? <div role="status" className="es-sec-empty">Restoring chats…</div> : groups.length ? groups.map(group => (
          <div className="cl-group" role="group" aria-label={group.label} key={group.key} data-group={group.key}>
            <h2>{group.label}</h2>
            {group.rows.map(row => {
              const working = Boolean(workingIds?.has(row.id)) || row.status === "running";
              const waiting = needsYou(row.status);
              const state = waiting ? STATUS_LABEL[row.status || ""] : working ? "Working" : row.status === "failed" ? STATUS_LABEL.failed : "";
              const mark = waiting ? "needs" : working ? "working" : row.status === "failed" ? "failed" : "";
              return (
                <div className={`cl-row${row.id === activeId ? " is-active" : ""}`} key={row.id}>
                  <button type="button" className="cl-open" onClick={() => onSelect(row.id)} title={row.name}
                    aria-current={row.id === activeId ? "true" : undefined}
                    aria-label={[row.name, row.detail, state].filter(Boolean).join(", ")}>
                    <ChatFaces agents={row.agents || []} />
                    <span className="cl-text">
                      <strong>{row.name}</strong>
                      <small>{waiting ? <b>{state}</b> : row.status === "failed" && !working ? <><b className="is-failed">{state}</b>{row.detail ? ` · ${row.detail}` : ""}</> : row.detail}</small>
                    </span>
                    {mark ? <i className={`cl-dot is-${mark}`} title={state} aria-hidden /> : null}
                  </button>
                  <span className="cl-actions">
                    <button type="button" title="Rename" aria-label={`Rename ${row.name}`} onClick={() => {
                      const title = window.prompt("Rename chat", row.name)?.trim();
                      if (title && title !== row.name) onRename(row.id, title);
                    }}>
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M4 20h4L19 9l-4-4L4 16v4zM14 6l4 4" /></svg>
                    </button>
                    <button type="button" title="Delete" aria-label={`Delete ${row.name}`} onClick={() => {
                      if (window.confirm(`Delete “${row.name}”?`)) onDelete(row.id);
                    }}>
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M5.5 7.5h13M9 7.5V5.7h6v1.8M7.5 7.5l.7 11h7.6l.7-11M10 10.5v5M14 10.5v5" /></svg>
                    </button>
                  </span>
                </div>
              );
            })}
          </div>
        )) : <div className="es-sec-empty">{scope === "all" ? "No chats yet. Start one with New chat." : "No chats here. Choose Everyone to see them all."}</div>}
      </div>
    </section>
  );
}
