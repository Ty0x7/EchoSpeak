import React, { useEffect, useId, useRef, useState } from "react";
import { ArtifactPanel, type OpenArtifact } from "./ArtifactPanel";
import { ResearchPanel } from "./ResearchPanel";
import { ActivityView, type ActivityContext, type ActivityItem } from "./Activity";
import { BoardView, type BoardControl } from "./Board";
import { ResultsPanel } from "../workbench/Results";
import { ObservationView } from "./ObservationCard";
import type { ObservationRef } from "./types";

export const RIGHT_PANEL_DEFAULT = 440;
export const RIGHT_PANEL_MIN = 320;
/** The chat keeps at least this much room next to the panel. */
export const CHAT_MIN = 460;
const WIDTH_KEY = "echospeak.rightpanel.width.v1";

export function loadPanelWidth(): number {
  try {
    const value = Number(window.localStorage.getItem(WIDTH_KEY));
    return Number.isFinite(value) && value >= RIGHT_PANEL_MIN ? value : RIGHT_PANEL_DEFAULT;
  } catch {
    return RIGHT_PANEL_DEFAULT;
  }
}

export function savePanelWidth(width: number): void {
  try {
    window.localStorage.setItem(WIDTH_KEY, String(Math.round(width)));
  } catch {
    // Storage blocked: the width just won't be remembered.
  }
}

/** Panel width kept between its minimum and what leaves the chat CHAT_MIN wide. */
export function clampPanelWidth(width: number, room: number): number {
  const max = Math.max(RIGHT_PANEL_MIN, room - CHAT_MIN);
  return Math.round(Math.min(max, Math.max(RIGHT_PANEL_MIN, width)));
}

export type RightTab = "artifact" | "activity" | "research" | "results" | "screen" | "board";

/**
 * One right sidebar for artifacts, research and activity. Its views share
 * tabs, expansion, close controls and remembered width.
 */
export function RightPanel({
  apiBase,
  sessionId,
  tab,
  onTab,
  artifact,
  observation,
  activity,
  activityContext,
  replyId = "",
  board,
  boardPeople = [],
  onEditArtifact,
  onOpenArtifact = () => {},
  width,
  onWidth,
  measureRoom,
  overlay,
  onClose,
  resourceOnly = false,
  workbench,
}: {
  apiBase: string;
  sessionId: string;
  tab: RightTab;
  onTab(tab: RightTab): void;
  artifact: OpenArtifact | null;
  observation?: ObservationRef | null;
  activity: ActivityItem[];
  /** What Activity says about now: the live run, the chat and the people in it. */
  activityContext: ActivityContext;
  /** Newest finished reply, for "Where the time went". */
  replyId?: string;
  /** The board of this chat's project or group; absent where the Board tab isn't shown. */
  board?: BoardControl;
  /** Who a post can be for. */
  boardPeople?: { id: string; name: string }[];
  onEditArtifact?(id: string, version: number, passage?: string): void;
  /** Open a result from the Results list. */
  onOpenArtifact?(id: string): void;
  width: number;
  onWidth(width: number): void;
  /** Layout px available to chat + panel together, and screen px per layout px (the desktop shell can be zoomed). */
  measureRoom(): { room: number; scale: number };
  overlay: boolean;
  onClose(): void;
  /** Project browsing must not show an unrelated active chat's private context. */
  resourceOnly?: boolean;
  workbench?: { tabs: React.ReactNode; content: React.ReactNode; native: boolean };
}) {
  const [dragging, setDragging] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [visitedArtifactId, setVisitedArtifactId] = useState("");
  const panelId = useId();
  const startRef = useRef({ x: 0, width });
  const active: RightTab = resourceOnly && artifact ? "artifact" : (tab === "artifact" && !artifact) || (tab === "screen" && !observation) || (tab === "board" && !board) ? (workbench && tab !== "board" ? "results" : "activity") : tab;
  const running = activity.filter((a) => a.status === "running").length;
  useEffect(() => {
    if (active === "artifact" && artifact) setVisitedArtifactId(artifact.id);
  }, [active, artifact?.id]);
  useEffect(() => {
    if (!dragging) return;
    document.body.classList.add("rp-resizing");
    return () => document.body.classList.remove("rp-resizing");
  }, [dragging]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (expanded) { event.preventDefault(); setExpanded(false); }
      else if (overlay) { event.preventDefault(); onClose(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded, overlay, onClose]);
  const tabs: RightTab[] = [...(artifact ? ["artifact" as const] : []), ...(!resourceOnly ? ["activity" as const, "research" as const] : []), ...(observation && !resourceOnly ? ["screen" as const] : [])];
  return (
    <aside className={`rp${overlay ? " is-overlay" : ""}${expanded ? " is-expanded" : ""}`} aria-label="Side panel" data-dragging={dragging ? "true" : undefined}>
      {!overlay && !expanded ? (
        <div
          className="rp-resize"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize side panel"
          aria-valuenow={Math.round(width)}
          aria-valuemin={RIGHT_PANEL_MIN}
          tabIndex={0}
          title="Drag to resize · double-click to reset"
          onPointerDown={(event) => {
            event.preventDefault();
            event.currentTarget.setPointerCapture(event.pointerId);
            startRef.current = { x: event.clientX, width };
            setDragging(true);
          }}
          onPointerMove={(event) => {
            if (!dragging) return;
            const { room, scale } = measureRoom();
            onWidth(clampPanelWidth(startRef.current.width + (startRef.current.x - event.clientX) / (scale || 1), room));
          }}
          onPointerUp={(event) => {
            event.currentTarget.releasePointerCapture(event.pointerId);
            setDragging(false);
          }}
          onPointerCancel={() => setDragging(false)}
          onDoubleClick={() => onWidth(clampPanelWidth(RIGHT_PANEL_DEFAULT, measureRoom().room))}
          onKeyDown={(event) => {
            const step = event.shiftKey ? 80 : 24;
            if (event.key === "ArrowLeft") onWidth(clampPanelWidth(width + step, measureRoom().room));
            else if (event.key === "ArrowRight") onWidth(clampPanelWidth(width - step, measureRoom().room));
            else return;
            event.preventDefault();
          }}
        >
          <span aria-hidden />
        </div>
      ) : null}
      <div className="rp-tabs" data-has-observation={Boolean(observation)} role={workbench ? "group" : "tablist"} aria-label="Side panel" onKeyDown={event => {
        if (workbench) return;
        const current = (event.target as HTMLElement).closest<HTMLButtonElement>("[role=tab]");
        if (!current) return;
        const index = tabs.indexOf(current.dataset.tab as RightTab);
        const next = event.key === "ArrowRight" ? (index + 1) % tabs.length
          : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length
          : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : -1;
        if (next < 0) return;
        event.preventDefault();
        onTab(tabs[next]);
        event.currentTarget.querySelector<HTMLButtonElement>(`[data-tab="${tabs[next]}"]`)?.focus();
      }}>
        {workbench?.tabs}
        {!workbench ? <>{artifact ? (
          <button type="button" role="tab" data-tab="artifact" id={`${panelId}-artifact-tab`} aria-controls={`${panelId}-artifact`} tabIndex={active === "artifact" ? 0 : -1} aria-selected={active === "artifact"} className={active === "artifact" ? "is-on" : ""} onClick={() => onTab("artifact")}>
            Artifact
          </button>
        ) : null}
        {!resourceOnly && <><button type="button" role="tab" data-tab="activity" id={`${panelId}-activity-tab`} aria-controls={`${panelId}-activity`} tabIndex={active === "activity" ? 0 : -1} aria-selected={active === "activity"} className={active === "activity" ? "is-on" : ""} onClick={() => onTab("activity")}>
          Activity
          {running ? <span className="rp-live" aria-label={`${running} running`} /> : activity.length ? <small>{activity.length}</small> : null}
        </button>
        <button type="button" role="tab" data-tab="research" id={`${panelId}-research-tab`} aria-controls={`${panelId}-research`} tabIndex={active === "research" ? 0 : -1} aria-selected={active === "research"} className={active === "research" ? "is-on" : ""} onClick={() => onTab("research")}>Research</button>
        {observation && <button type="button" role="tab" data-tab="screen" id={`${panelId}-screen-tab`} aria-controls={`${panelId}-screen`} tabIndex={active === "screen" ? 0 : -1} aria-selected={active === "screen"} className={active === "screen" ? "is-on" : ""} onClick={() => onTab("screen")}>Screenshot</button>}</>}
        </> : null}<span className="rp-spacer" />
        {!overlay && <button type="button" className="rp-close" onClick={() => setExpanded(value => !value)} aria-label={expanded ? "Restore side panel" : "Expand side panel"} aria-pressed={expanded} title={expanded ? "Restore panel width" : "Expand panel"}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>{expanded ? <path d="M8 3v5H3M16 3v5h5M8 21v-5H3M16 21v-5h5" /> : <path d="M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5" />}</svg>
        </button>}
        <button type="button" className="rp-close" onClick={onClose} aria-label="Close side panel" title="Close">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" aria-hidden><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>
      <div className="rp-body">
        {workbench && !workbench.native ? workbench.content : <>
        {workbench && !resourceOnly && (active === "artifact" || active === "screen") ? <button type="button" className="rs-back" onClick={() => onTab("results")}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="m15 5-7 7 7 7" /></svg>All results</button> : null}
        {workbench && !resourceOnly ? <div className="rp-tab-panel" role="tabpanel" aria-label="Results" hidden={active !== "results"}>
          <ResultsPanel apiBase={apiBase} sessionId={sessionId} active={active === "results"} saved={artifact} observation={observation} onArtifact={onOpenArtifact} />
        </div> : null}
        {observation && !resourceOnly && <div className="rp-tab-panel rp-observation" role="tabpanel" id={`${panelId}-screen`} {...(workbench ? { "aria-label": "Picture of your screen" } : { "aria-labelledby": `${panelId}-screen-tab` })} hidden={active !== "screen"}>
          {active === "screen" && <ObservationView key={observation.id} data={observation} apiBase={apiBase} expanded />}
        </div>}
        {artifact && <div className="rp-tab-panel" role="tabpanel" id={`${panelId}-artifact`} {...(workbench ? { "aria-label": "Result" } : { "aria-labelledby": `${panelId}-artifact-tab` })} hidden={active !== "artifact"}>
          {(active === "artifact" || visitedArtifactId === artifact.id) && <ArtifactPanel key={artifact.id} embedded apiBase={apiBase} artifactId={artifact.id} version={artifact.version} latest={artifact.latest} onClose={onClose} onEdit={onEditArtifact} />}
        </div>}
        {!resourceOnly && <><div className="rp-tab-panel" role="tabpanel" id={`${panelId}-research`} {...(workbench ? { "aria-label": "Sources" } : { "aria-labelledby": `${panelId}-research-tab` })} hidden={active !== "research"}>
          <ResearchPanel key={sessionId} apiBase={apiBase} sessionId={sessionId} active={active === "research"} />
        </div>
        <div className="rp-tab-panel" role="tabpanel" id={`${panelId}-activity`} {...(workbench ? { "aria-label": "Activity" } : { "aria-labelledby": `${panelId}-activity-tab` })} hidden={active !== "activity"}>
          <ActivityView key={sessionId} items={activity} active={active === "activity"} apiBase={apiBase} sessionId={sessionId} replyId={replyId} context={activityContext} />
        </div>
        {board ? <div className="rp-tab-panel" role="tabpanel" aria-label="Board" hidden={active !== "board"}>
          <BoardView key={sessionId} control={board} people={boardPeople} />
        </div> : null}</>}
        </>}
      </div>
    </aside>
  );
}
