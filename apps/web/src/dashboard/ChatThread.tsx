import React from "react";
import { AnimatePresence } from "framer-motion";
import { InteractionCard, LeanMessage } from "../lean/LeanMessage";
import { pendingInteractions } from "../lean/steps";
import { RoomHeader } from "../lean/Dialogs";
import type { LeanLiveState, LeanPersona, LeanRoom } from "../lean/types";
import { ActivityCard, ChatBubble } from "../app/chatComponents";
import type { ProviderInfo, TimelineItem } from "../app/types";
import { stopTts } from "../app/runtime";
import type { MessageActionProps } from "./MessageActions";

type ChatThreadProps = {
  activeThreadId: string;
  streaming: boolean;
  scrollRef: React.Ref<HTMLDivElement>;
  onScroll: React.UIEventHandler<HTMLDivElement>;
  onWheel: React.WheelEventHandler<HTMLDivElement>;
  onKeyDown: React.KeyboardEventHandler<HTMLDivElement>;
  onTouchStart: React.TouchEventHandler<HTMLDivElement>;
  onTouchEnd: React.TouchEventHandler<HTMLDivElement>;
  activeRoom: LeanRoom | null;
  agents: LeanPersona[];
  onEditRoom(room: LeanRoom): void;
  timeline: TimelineItem[];
  live: LeanLiveState | null;
  providerInfo: ProviderInfo | null;
  onQuickReply(text: string): void;
  onLeanApproval(id: string, decision: string): Promise<void> | void;
  actions?: MessageActionProps;
  /** Approvals and questions that outlived their turn. */
  waiting?: React.ReactNode;
  voiceStage?: React.ReactNode;
  contextBar?: React.ReactNode;
  /** Shown while new content arrives below and the user has scrolled up to read. */
  showJumpToLatest?: boolean;
  onJumpToLatest?(): void;
};

/** The message timeline owns only presentation; Dashboard owns session changes. */
export function ChatThread({
  activeThreadId, streaming, scrollRef, onScroll, onWheel, onKeyDown, onTouchStart, onTouchEnd,
  activeRoom, agents, onEditRoom, timeline, live, providerInfo, onQuickReply,
  onLeanApproval,
  actions, waiting, voiceStage, contextBar, showJumpToLatest, onJumpToLatest,
}: ChatThreadProps) {
  const pending = pendingInteractions(live);
  return (
    <div className={`conversation-view${voiceStage ? " is-voice" : ""}`}>
    {!voiceStage ? contextBar : null}
    {voiceStage}
    <div key={activeThreadId || "quick-chat"} className="chat-scroll" hidden={Boolean(voiceStage)} data-live={streaming ? "true" : undefined}
      role={voiceStage ? "log" : undefined} aria-label={voiceStage ? "Voice transcript and tool activity" : undefined} style={{ flex: 1 }} ref={scrollRef} onScroll={onScroll} onWheel={onWheel} onKeyDown={onKeyDown}
      onTouchStart={onTouchStart} onTouchEnd={onTouchEnd} onTouchCancel={onTouchEnd}>
      <div className="chat-transcript">
      {activeRoom ? <RoomHeader room={activeRoom} agents={agents} defaultProvider={providerInfo?.provider} onEdit={() => onEditRoom(activeRoom)} /> : null}
      {!voiceStage && !timeline.length && !streaming && !live ? (
        <div className="es-chat-empty">
          <strong>{voiceStage ? "Say something to Echo" : activeRoom ? activeRoom.name : "What can I help with?"}</strong>
          <span>{voiceStage ? "Your conversation will appear here." : activeRoom?.kind === "group"
            ? "Write to the whole group, or @mention an agent to pick who answers."
            : "Ask anything, or drop a folder on the composer to work inside a project."}</span>
        </div>
      ) : null}
      <AnimatePresence initial={false}>
        {timeline.map((item) => item.kind === "message" ? (
          <ChatBubble key={`msg-${item.id}`} msg={item.msg} streaming={streaming} actions={actions}
            typewriter={item.msg.role === "assistant" && !item.msg.skipTypewriter}
            contextWindow={Number(providerInfo?.context_window || 0) || 32768}
            providerLabel={providerInfo?.provider} modelLabel={providerInfo?.model}
            onQuickReply={(text) => { stopTts(); onQuickReply(text); }} />
        ) : (
          <ActivityCard key={`act-${item.id}`} item={item.item} primarySpinner={!streaming} />
        ))}
      </AnimatePresence>
      {!voiceStage && live ? (
        <div data-testid="lean-live-turn">
          {live.routing && !live.order.length ? <div className="lm-routing" aria-hidden><span className="lm-dots"><i /><i /><i /></span></div> : null}
          {live.order.map((id) => {
            const item = live.messages[id];
            return item ? <LeanMessage key={id} data={item} live showPendingInteractions={false} at={item.startedAt} /> : null;
          })}
          {!live.order.length && !live.routing ? <div className="lm-routing" aria-hidden><span className="lm-dots"><i /><i /><i /></span></div> : null}
        </div>
      ) : null}
      </div>
    </div>
    {pending.length ? (
      <aside className="lm-pending-interactions" aria-label="Pending interactions">
        {pending.map(({ message, segment }) => (
          <InteractionCard key={segment.id} seg={segment} agent={message.agent} onDecide={onLeanApproval} />
        ))}
      </aside>
    ) : waiting}
    {showJumpToLatest && onJumpToLatest ? (
      <button type="button" className="chat-jump-latest" onClick={onJumpToLatest} aria-label="Jump to the latest message">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M12 5v14M6 13l6 6 6-6" /></svg>
      </button>
    ) : null}
    </div>
  );
}
