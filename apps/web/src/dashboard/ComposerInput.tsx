import React, { useState } from "react";
import { modelDisplayName } from "../app/environments";
import { ContextMeter } from "../app/chatComponents";
import type { Message, ProviderInfo, ThreadSessionState } from "../app/types";
import { MentionMenu, activeMention, mentionMatches } from "../lean/Dialogs";
import type { LeanPersona, LeanRoom } from "../lean/types";

type Mention = { start: number; query: string; index: number } | null;

type ComposerInputProps = {
  threads: { id: string; name: string }[];
  projects: { id: string; workspace_root?: string; git_metadata?: Record<string, any> }[];
  coding?: boolean;
  activeThreadId: string;
  activeProjectId: string;
  threadState: ThreadSessionState | null;
  providerError: string | null;
  folderPathFromDrop(event: React.DragEvent): string;
  attachFolder(path?: string): void;
  onRemoveFolder(): void;
  textareaRef: React.RefObject<HTMLTextAreaElement>;
  input: string;
  onInput(value: string): void;
  onSend(): void;
  activeRoom: LeanRoom | null;
  roomMembers: LeanPersona[];
  mention: Mention;
  setMention(value: Mention): void;
  messages: Message[];
  providerInfo: ProviderInfo | null;
  /** Thinking, dictation, voice and options: the row under the text box, inside the card. */
  toolbar?: React.ReactNode;
  /** An agent is working in this chat: Enter queues a follow-up, Steer (Ctrl+Enter) joins the running turn. */
  busy?: boolean;
  onSteer?(): void;
  /** Shown above the text box: queued follow-ups. */
  queue?: React.ReactNode;
  /** A new chat: who answers and the project (NewChatBar), above the text. It replaces the folder line below. */
  start?: React.ReactNode;
  /** Stands on the top edge of the box (ComposerEcho). */
  mascot?: React.ReactNode;
};

export function ComposerInput({ threads, projects, activeThreadId, activeProjectId, threadState,
  providerError, folderPathFromDrop, attachFolder, onRemoveFolder, textareaRef, input, onInput, onSend,
  activeRoom, roomMembers, mention, setMention, messages, providerInfo, toolbar, busy, onSteer, queue, coding, start, mascot }: ComposerInputProps) {
  const [folderDropActive, setFolderDropActive] = useState(false);
  // Chat is model-first: outside a room (and outside Code, where Echo works) the model is who's working.
  const agentName = activeRoom?.kind === "group" ? "The team" : roomMembers[0]?.name || (coding ? "Echo" : modelDisplayName(providerInfo?.model || ""));
  // A folder can be dropped on the line that shows the project, wherever that line is.
  const dropTarget = {
    onDragEnter: (event: React.DragEvent) => { event.preventDefault(); setFolderDropActive(true); },
    onDragOver: (event: React.DragEvent) => { event.preventDefault(); event.dataTransfer.dropEffect = "link"; setFolderDropActive(true); },
    onDragLeave: (event: React.DragEvent) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setFolderDropActive(false); },
    onDrop: (event: React.DragEvent) => { event.preventDefault(); setFolderDropActive(false); void attachFolder(folderPathFromDrop(event) || undefined); },
  };
  return (
                    <>
                    {/* Above the row, never inside it: .input-row is a no-wrap flex row and would squeeze the card. */}
                    {queue}
                    <div className="input-row">
                      <div className={`composer-input-stack composer-card${start ? " is-new" : ""}`}>
                        {mascot}
                        {start ? <div className={folderDropActive ? "nc-drop is-drop-active" : "nc-drop"} {...dropTarget}>{start}
                          {providerError ? <span role="status" className="nc-error nc-provider">{providerError}</span> : null}</div> : <div
                          className={"session-folder-strip" + (folderDropActive ? " is-drop-active" : "")}
                          aria-label="Session and Project folder attachment. Drop a local folder here to create or select its Project."
                          {...dropTarget}
                        >
                          <span className="composer-session-name" style={{ whiteSpace: "nowrap" }}>
                            Session: <b style={{ color: "rgba(var(--es-ink-rgb), 0.8)" }}>{threads.find(t => t.id === activeThreadId)?.name || activeThreadId}</b>
                          </span>
                          {(() => {
                            const folderFull =
                              String(threadState?.workspace_root || threadState?.project_path || projects.find(project => project.id === activeProjectId)?.workspace_root || "").trim();
                            const folderName = folderFull
                              ? folderFull.replace(/[\\/]+$/, "").split(/[/\\]/).filter(Boolean).pop() || folderFull
                              : "";
                            const gitBranch = projects.find(project => project.id === activeProjectId)?.git_metadata?.is_repository
                              ? String(projects.find(project => project.id === activeProjectId)?.git_metadata?.branch || "repository")
                              : "";
                            return (
                              <button
                                type="button"
                                onClick={() => void attachFolder()}
                                title={
                                  folderFull
                                    ? folderFull
                                    : "Choose or drop a local folder; folders become Projects automatically"
                                }
                                style={{
                                  border: 0,
                                  background: "transparent",
                                  color: "inherit",
                                  padding: 0,
                                  font: "inherit",
                                  cursor: "pointer",
                                  textAlign: "left",
                                  whiteSpace: "nowrap",
                                }}
                              >
                                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden><path d="M3 7h6l2 2h10v11H3z" /></svg>{" "}
                                <b style={{ color: "rgba(var(--es-ink-rgb), 0.8)" }}>
                                  {folderName || "Choose project folder"}
                                </b>
                                {gitBranch ? <span className="composer-branch">{gitBranch}</span> : null}
                              </button>
                            );
                          })()}
                          {(threadState?.workspace_root || threadState?.project_path) && (
                            <button
                              type="button"
                              aria-label="Remove folder from this Session"
                              title="Remove folder from this Session"
                              onClick={() => void onRemoveFolder()}
                              style={{ width: 18, height: 18, border: 0, background: "transparent", color: "rgba(var(--es-ink-rgb), 0.65)", borderRadius: 2, cursor: "pointer", lineHeight: 1, flexShrink: 0 }}
                            >
                              ×
                            </button>
                          )}
                          {providerError ? (
                            <span role="status" title={providerError} style={{ marginLeft: 8, color: "var(--es-warn)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }}>
                              {providerError}
                            </span>
                          ) : null}
                        </div>}
                        <textarea
                          ref={textareaRef}
                          className="input-field"
                          value={input}
                          rows={1}
                          disabled={!activeThreadId}
                          onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) => {
                            onInput(e.target.value);
                            if (activeRoom?.kind === "group") {
                              const found = activeMention(e.target.value, e.target.selectionStart ?? e.target.value.length);
                              setMention(found && mentionMatches(found.query, roomMembers).length ? { ...found, index: 0 } : null);
                            }
                          }}
                          onKeyDown={(e: React.KeyboardEvent<HTMLTextAreaElement>) => {
                            if (mention) {
                              const matches = mentionMatches(mention.query, roomMembers);
                              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                                e.preventDefault();
                                const step = e.key === "ArrowDown" ? 1 : -1;
                                setMention({ ...mention, index: (mention.index + step + matches.length) % Math.max(1, matches.length) });
                                return;
                              }
                              if ((e.key === "Enter" || e.key === "Tab") && matches[mention.index]) {
                                e.preventDefault();
                                const pick = matches[mention.index];
                                const caret = e.currentTarget.selectionStart ?? input.length;
                                const next = `${input.slice(0, mention.start)}@${pick.name} ${input.slice(caret)}`;
                                onInput(next);
                                setMention(null);
                                return;
                              }
                              if (e.key === "Escape") {
                                setMention(null);
                                return;
                              }
                            }
                            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                              e.preventDefault();
                              if (busy && onSteer && (e.ctrlKey || e.metaKey)) void onSteer();
                              else void onSend();
                            }
                          }}
                          onBlur={() => window.setTimeout(() => setMention(null), 120)}
                          placeholder={
                            !activeThreadId
                              ? "Create a Session with + to chat"
                              : busy
                              ? `${agentName} is working · Enter queues a follow-up · Ctrl+Enter steers it now`
                              : activeRoom?.kind === "group"
                              ? `Message ${activeRoom.name}  ·  @ to pick who answers`
                              : activeRoom
                              ? `Message ${roomMembers[0]?.name || activeRoom.name}`
                              : coding ? "Ask for changes, explore this project, or plan your next step" : "Ask anything, or describe what you'd like to do"
                          }
                          aria-label="Message"
                        />
                        {mention && activeRoom?.kind === "group" ? (
                          <MentionMenu
                            anchor={textareaRef.current}
                            query={mention.query}
                            agents={roomMembers}
                            activeIndex={mention.index}
                            onPick={(pick) => {
                              const caret = textareaRef.current?.selectionStart ?? input.length;
                              onInput(`${input.slice(0, mention.start)}@${pick.name} ${input.slice(caret)}`);
                              setMention(null);
                              textareaRef.current?.focus();
                            }}
                          />
                        ) : null}
                      <div className="composer-bottom">
                        {toolbar}
                        <span className="composer-spacer" />
                      <div className="composer-trailing">
                        <ContextMeter messages={messages} contextWindow={providerInfo?.context_window || 0} model={providerInfo?.model} />
                        {busy && onSteer ? (
                          <button
                            type="button"
                            className="composer-steer"
                            onClick={() => void onSteer()}
                            disabled={!input.trim()}
                            title={`Steer (Ctrl+Enter): ${agentName} reads this at its next step and keeps the work done so far`}
                          >
                            Steer
                          </button>
                        ) : null}
                        <button
                          className="send-button"
                          onClick={() => void onSend()}
                          type="button"
                          disabled={!activeThreadId || !input.trim()}
                          title={busy ? "Queue: runs after this reply (Enter)" : "Send"}
                          aria-label={busy ? "Queue follow-up" : "Send message"}
                          data-mode={busy ? "queue" : "send"}
                        >
                          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden>
                            <path d="M12 19V5m-6 6 6-6 6 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                          </svg>
                        </button>
                      </div>
                      </div>
                      </div>
                    </div>
                    </>
  );
}
