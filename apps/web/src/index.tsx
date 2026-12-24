import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation, useNavigate } from "react-router-dom";
import { ProjectSidebar, type SidebarPage } from "./components/ProjectSidebar";
import { MediaLibraryView } from "./features/media/MediaLibraryView.tsx";
import { loadRuntimeLayout, runtimeGridColumns, saveRuntimeLayout, SIDEBAR_WIDTH } from "./runtimeLayout";
import {
  shouldIncludeChatActivity,
} from "./chatPresentation";
import { useResearchStore } from "./features/research/store";
import { OperationalStateCard } from "./features/operations/OperationalStateCard";
import { controlDesktopWindow, getEchoSpeakApiBase, isDesktopRuntime, openDesktopSettingsWindow, pickDesktopProjectFolder } from "./desktop/bridge";
import type {
  VoiceTranscript,
} from "./voiceTransport";
import { canApplySessionHistory, ownsStreamCleanup } from "./desktop/sessionProjection";
import leanCss from "./lean/lean.css?inline";
import learningCss from "./lean/learning.css?inline";
import settingsCss from "./settings/settings.css?inline";
import chatPolishCss from "./dashboard/chatPolish.css?inline";
import workspaceCss from "./theme/workspace.css?inline";
import workbenchCss from "./workbench/workbench.css?inline";
import { CreationsPage } from "./creations/CreationsPage";
import { FirstRunSetup } from "./setup/FirstRunSetup";
import { StarterJobs } from "./setup/StarterJobs";
import { SettingsPanel } from "./settings/SettingsPanel";
import { parseBool, parseEffort, useSavedSetting } from "./settings/useSavedSetting";
import { watchSettings } from "./settings/settingsLive";
import { SystemCheckNotice } from "./settings/SystemCheck";
import { PausedNotice, StopEverythingButton } from "./dashboard/StopEverything";
import { LeanMessage } from "./lean/LeanMessage";
import { ChatFollower, distanceFromBottom, innerScrollerTakes } from "./app/chatFollow";
import { isLeanEvent } from "./lean/liveReducer";
import { useLeanLive } from "./lean/useLeanLive";
import { FollowUpQueue, useFollowUps, type UnsentItem } from "./lean/FollowUps";
import { startFollowUp } from "./lean/startFollowUp";
import { LiveStatusPill } from "./lean/LiveStatus";
import { TaskStrip } from "./lean/TaskStrip";
import { leanApi } from "./lean/api";
import { AgentRows, CollapsedRoster } from "./lean/Roster";
import { WidgetEnvProvider, type WidgetEnv } from "./widgets/env";
import { AGENTS_CHANGED } from "./settings/DesktopControlOffer";
import { COMPOSE_EVENT } from "./widgets/McpAppView";
import type { ObservationRef } from "./widgets/types";
import { RightPanel, CHAT_MIN, RIGHT_PANEL_MIN, clampPanelWidth, loadPanelWidth, savePanelWidth, type RightTab } from "./widgets/RightPanel";
import { collectActivity, lastReplyId } from "./widgets/Activity";
import { artifactSaved, type OpenArtifact } from "./widgets/ArtifactPanel";
import { liveAudioPlayback, type LiveAudioPacket } from "./liveVoiceTransport";
import { ArtifactsPage, GroupChatsPage, PageCloseContext, ProjectsPage, RoutinesPage, type ArtifactSummary } from "./lean/Pages";
import { ProjectWorkspace } from "./projects/ProjectWorkspace";
import { EchoCodeWorkspace, type CodeOpenRequest } from "./code/EchoCodeWorkspace";
import { CodeTree } from "./code/CodeTree";
import { AgentsHome, directRoom } from "./lean/AgentsHome";
import { environmentOf, handoffDraft, loadEnvironment, saveEnvironment, type Environment } from "./app/environments";
import {
  identityParts, loadAssistantMode, loadOverview, trustQuestion, visibleRows, who as conversationWho,
  type AssistantMode, type OverviewRow, type Scope,
} from "./app/sessionOverview";
import { WorkbenchContent, WorkbenchTabs } from "./workbench/Workbench";
import { TerminalDock } from "./workbench/Terminal";
import { useBoard } from "./widgets/Board";
import { HOME_TABS, isNative, useWorkbench, type HomeTab } from "./workbench/store";
import { WorkbenchIcon } from "./workbench/icons";
import { AgentEditor, RoomDialog } from "./lean/Dialogs";
import type { LeanEvent, LeanPersona, LeanRoom } from "./lean/types";
import {
  desktopExecutionProfile,
  type DesktopWorkspaceSurface,
} from "./desktop/workspaceState";
import { isStreamThreadCurrent } from "./agentActivity";
import { alreadyTold, runToRecover } from "./dashboard/recoveredRun";
import { type ActivityItem, type AgentStreamEvent, type Message, type Role, type ThreadSessionState, type TimelineItem, type VisionAnalyzeResponse } from "./app/types";
import { buildMessageUsage, estimateTokens } from "./app/toolDisplay";
import { colors, fetchWithTimeout, isEmptySessionDraft, normalizeTimestampMs, stopTts, useAppStore } from "./app/runtime";
import { applyFeed, browserNotify } from "./app/reminderFeed";
import { ComposerToolbar, type ReasoningEffort } from "./dashboard/ComposerToolbar";
import { globalCss } from "./app/globalCss";
import { useProviderSettings } from "./dashboard/useProviderSettings";
import { useVoice } from "./dashboard/useVoice";
import { projectSessionHistory } from "./dashboard/historyProjection";
import { WaitingCards } from "./dashboard/WaitingCards";
import { ComposerInput } from "./dashboard/ComposerInput";
import { WelcomeTypewriter } from "./dashboard/WelcomeTypewriter";
import { WelcomeTitle } from "./dashboard/WelcomeTitle";
import { ComposerEcho } from "./dashboard/ComposerEcho";
import { WinterScene } from "./dashboard/winter/WinterScene";
import { NewChatBar } from "./dashboard/NewChatBar";
import { ProjectChip } from "./dashboard/ProjectChip";
import { AgentsPage } from "./lean/AgentsPage";
import { chatDetail, chatTitle, failedRoutines, type RoutineRow } from "./app/chatList";
import { ChatThread } from "./dashboard/ChatThread";
import { recoverableQuery } from "./dashboard/recoverableStream";
import { VoiceStage } from "./dashboard/VoiceStage";

type DashboardTab = "chat" | "research" | "overview" | "skills" | "memory" | "docs" | "settings" | "search_settings" | "mcp_settings" | "advanced_settings" | "system_services" | "capabilities" | "approvals" | "executions" | "projects" | "automations" | "connections" | "soul" | "services" | "avatar_editor";

export const Dashboard: React.FC<{
  initialView?: DashboardTab;
  desktopSettingsWindow?: boolean;
}> = ({ initialView = "chat", desktopSettingsWindow = false }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const desktopMode = useMemo(() => isDesktopRuntime(), []);
  const apiBase = useMemo(() => getEchoSpeakApiBase(), []);
  const workspaceRoute = location.pathname.replace(/\/+$/, "");
  const mediaRouteActive = workspaceRoute === "/app/media";
  const desktopSurface: DesktopWorkspaceSurface = "chat";
  const [desktopSettingsOpen, setDesktopSettingsOpen] = useState(desktopSettingsWindow);
  const [desktopStudioHost, setDesktopStudioHost] = useState<HTMLDivElement | null>(null);
  const {
    messages,
    addMessage,
    streaming,
    setStreaming,
    listening,
    setListening,
    speaking,
    speechEnabled,
    setSpeechEnabled,
  } = useAppStore();

  const [input, setInput] = useState("");
  const [messageActionBusy, setMessageActionBusy] = useState(false);
  const [readingId, setReadingId] = useState("");
  const [activities, setActivities] = useState<ActivityItem[]>([]);
  const updateComposerInput = useCallback((value: string) => {
    setInput(value);
  }, []);
  const replaceResearchRuns = useResearchStore((state) => state.replaceRuns);
  const clearResearchRuns = useResearchStore((state) => state.clearRuns);
  const [leftTab, setLeftTab] = useState<DashboardTab>(
    desktopSettingsWindow ? "settings" : initialView
  );

  const [showSidebar, setShowSidebar] = useState<boolean>(() => loadRuntimeLayout(typeof window !== "undefined" ? window.localStorage : null).sidebarVisible);
  /** Which page the main area shows: the chat, or one of the sidebar nav pages. */
  const [mainPage, setMainPage] = useState<SidebarPage>("chat");
  // Chat, Agents or Code (app/environments.ts): one app, one sidebar, three environments.
  const [environment, setEnvironment] = useState<Environment>(() => loadEnvironment(typeof window !== "undefined" ? window.localStorage : null));
  useEffect(() => saveEnvironment(typeof window !== "undefined" ? window.localStorage : null, environment), [environment]);
  const [codeOpen, setCodeOpen] = useState<CodeOpenRequest | null>(null);
  const [codeTreeRevision, setCodeTreeRevision] = useState(0);
  const [codeConversationOpen, setCodeConversationOpen] = useState(false);
  const [codeProjectId, setCodeProjectId] = useState("");
  const [codeQuery, setCodeQuery] = useState("");
  const workbench = useWorkbench();
  /** The artifact shown in the side panel. */
  const [openArtifact, setOpenArtifact] = useState<OpenArtifact | null>(null);
  const [openObservation, setOpenObservation] = useState<ObservationRef | null>(null);
  /** Shared right side panel: selected tab, open state and remembered width. */
  // The research & activity button stays out of the way until the pointer nears the chat's top-right corner.
  const [rpPeek, setRpPeek] = useState(false);
  const [panelWidth, setPanelWidth] = useState<number>(() => loadPanelWidth());
  const shellRef = useRef<HTMLDivElement | null>(null);
  const [shellWidth, setShellWidth] = useState(0);
  useLayoutEffect(() => {
    const shell = shellRef.current;
    if (!shell) return;
    const measure = () => setShellWidth(shell.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(shell);
    return () => observer.disconnect();
  }, []);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => loadRuntimeLayout(typeof window !== "undefined" ? window.localStorage : null).sidebarCollapsed);
  const [narrowLayout, setNarrowLayout] = useState<boolean>(() => typeof window !== "undefined" && window.innerWidth < 900);
  useEffect(() => {
    if (mediaRouteActive) {
      setLeftTab("chat");
      return;
    }
  }, [desktopMode, mediaRouteActive]);
  const [monitoring, setMonitoring] = useState<boolean>(false);
  const [monitorText, setMonitorText] = useState<string>("");
  const desktopBootstrap = typeof window !== "undefined" ? window.__ECHOSPEAK_DESKTOP_BOOTSTRAP__ : undefined;
  const [projects, setProjects] = useState<{
    id: string; name: string; logo_data_url?: string; description?: string; context_prompt?: string; tags?: string[];
    workspace_root?: string; archived?: boolean; git_metadata?: Record<string, any>;
  }[]>(() => (desktopBootstrap?.projects || []) as any[]);
  const [activeProjectId, setActiveProjectId] = useState<string>(() => desktopBootstrap?.active_project_id || "");
  // Browsing another project must not rebind or interrupt the active chat.
  const [workspaceProjectId, setWorkspaceProjectId] = useState("");
  const activeProjectIdRef = useRef<string>(desktopBootstrap?.active_project_id || "");
  // Bootstrap data is only a startup hint.  Do not paint it as authoritative
  // chat history: the first scoped /threads read reconciles the durable list.
  // Keeping this false until that read completes prevents transient sessions,
  // welcome messages, and activity rows from flashing and then disappearing.
  const [initialHydrationComplete, setInitialHydrationComplete] = useState(false);
  const [threadState, setThreadState] = useState<ThreadSessionState | null>(() => (desktopBootstrap?.thread_state || null) as ThreadSessionState | null);

  const [threads, setThreads] = useState<{ id: string; name: string; at: number; projectId?: string; messageCount?: number; surface?: string; agentRuntime?: string; environment?: string }[]>(() =>
    (desktopBootstrap?.threads || []).map((item: any) => ({
      id: String(item.thread_id || item.id || ""),
      name: String(item.title || item.name || "Session"),
      at: normalizeTimestampMs(item.last_active_at || item.created_at || Date.now()),
      projectId: String(item.project_id || ""),
      messageCount: Number(item.message_count || 0),
      surface: String(item.surface || "chat"),
      agentRuntime: String(item.agent_runtime || "echo"),
      environment: String(item.environment || ""),
    })),
  );
  const [activeThreadId, setActiveThreadId] = useState<string>(() => desktopBootstrap?.active_session_id || "");
  // ── Lean runtime: live turn, agent roster, rooms ──
  const lean = useLeanLive(activeThreadId);
  // Queued follow-ups and steering while an agent works (lean/FollowUps.tsx).
  const followUps = useFollowUps(apiBase, activeThreadId);
  const leanClient = useMemo(() => leanApi(apiBase), [apiBase]);
  const searchChats = useCallback((query: string) => leanClient.searchChats(query), [leanClient]);
  const [agents, setAgents] = useState<LeanPersona[]>([]);
  const [rooms, setRooms] = useState<LeanRoom[]>([]);
  const [toolsetIds, setToolsetIds] = useState<string[]>([]);
  const [agentEditor, setAgentEditor] = useState<{ open: boolean; agent: LeanPersona | null }>({ open: false, agent: null });
  const [roomDialog, setRoomDialog] = useState<{ open: boolean; room: LeanRoom | null }>({ open: false, room: null });
  /** The Agents page: whose own page is open. Empty shows the team. */
  const [agentPageId, setAgentPageId] = useState("");
  const [titleTyped, setTitleTyped] = useState(false);
  const [mention, setMention] = useState<{ start: number; query: string; index: number } | null>(null);
  const refreshRoster = useCallback(async () => {
    try {
      const [nextAgents, nextRooms] = await Promise.all([leanClient.agents(), leanClient.rooms()]);
      setAgents(nextAgents);
      setRooms(nextRooms);
    } catch {
      // Older backends without the lean runtime simply show no roster.
    }
  }, [leanClient]);
  useEffect(() => {
    // An MCP App view asked to say something (ui/message): it waits in the composer for you to send.
    const onCompose = (event: Event) => {
      const text = String((event as CustomEvent).detail || "");
      if (!text) return;
      setInput(text);
      window.setTimeout(() => textareaRef.current?.focus(), 0);
    };
    window.addEventListener(COMPOSE_EVENT, onCompose);
    return () => window.removeEventListener(COMPOSE_EVENT, onCompose);
  }, []);
  useEffect(() => {
    const onAgentsChanged = () => void refreshRoster();
    window.addEventListener(AGENTS_CHANGED, onAgentsChanged);
    return () => window.removeEventListener(AGENTS_CHANGED, onAgentsChanged);
  }, [refreshRoster]);
  useEffect(() => {
    void refreshRoster();
    leanClient.toolsets().then((sets) => setToolsetIds(sets.map((s) => s.id))).catch(() => undefined);
  }, [refreshRoster, leanClient]);
  const activeRoom = useMemo(() => rooms.find((room) => room.thread_id === activeThreadId) || null, [rooms, activeThreadId]);
  const roomThreadIds = useMemo(() => new Set(rooms.map((room) => room.thread_id)), [rooms]);
  const roomMembers = useMemo(
    () => (activeRoom ? (activeRoom.agent_ids.map((id) => agents.find((a) => a.id === id)).filter(Boolean) as LeanPersona[]) : []),
    [activeRoom, agents]
  );
  const decideLeanApproval = useCallback(
    async (approvalId: string, decision: string) => {
      await leanClient.decide(approvalId, decision);
    },
    [leanClient]
  );
  const activeThreadIdRef = useRef<string>(desktopBootstrap?.active_session_id || "");
  const threadCreationFlightRef = useRef<Promise<string> | null>(null);
  const streamControllersRef = useRef<Map<string, AbortController>>(new Map());
  const activeRequestIdsRef = useRef<Map<string, string>>(new Map());
  const activeExecutionIdsRef = useRef<Map<string, string>>(new Map());
  const historyRequestSeqRef = useRef<Map<string, number>>(new Map());
  const projectionRevisionRef = useRef<Map<string, number>>(new Map());
  const sessionProjectionRef = useRef<Map<string, { messages: Message[]; activities: ActivityItem[] }>>(new Map());
  const [inFlightSessionIds, setInFlightSessionIds] = useState<Set<string>>(() => new Set());
  // One assistant (app/sessionOverview.ts): the backend's mode, its one list of conversations, the filter,
  // and the approval mode the header shows. "environments" keeps the old Chat / Agents / Code layout.
  const [assistantMode, setAssistantMode] = useState<AssistantMode>("unified");
  const [overviewRows, setOverviewRows] = useState<OverviewRow[] | null>(null);
  const [conversationScope, setConversationScope] = useState<Scope>("all");
  const [approvalMode, setApprovalMode] = useState("");

  const setSessionInFlight = useCallback((threadId: string, active: boolean) => {
    setInFlightSessionIds((current) => {
      const next = new Set(current);
      if (active) next.add(threadId);
      else next.delete(threadId);
      return next;
    });
  }, []);

  const cancelSessionTurn = useCallback((
    threadId: string,
    preserveStream = false,
    voiceTranscript?: VoiceTranscript,
  ) => {
    const sessionId = String(threadId || "").trim();
    if (!sessionId) return;
    const requestId = activeRequestIdsRef.current.get(sessionId);
    const executionId = activeExecutionIdsRef.current.get(sessionId) || "";
    // Explicit supersession/deletion detaches local ownership. The user
    // Stop control keeps the exact stream open so the durable cancellation and
    // final "Stopped" state can arrive from the backend.
    if (!preserveStream) {
      streamControllersRef.current.get(sessionId)?.abort();
      streamControllersRef.current.delete(sessionId);
      lean.finish(sessionId);
      activeRequestIdsRef.current.delete(sessionId);
      activeExecutionIdsRef.current.delete(sessionId);
      setSessionInFlight(sessionId, false);
    }
    if (requestId) {
      void fetch(`${apiBase}/query/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          request_id: requestId,
          execution_id: executionId,
          thread_id: sessionId,
          voice_turn_id: voiceTranscript?.voiceTurnId,
          voice_transcript: voiceTranscript?.text,
        }),
        keepalive: true,
      }).catch(() => undefined);
    }
  }, [apiBase, setSessionInFlight, lean.finish]);

  useEffect(() => {
    const cancelAll = () => {
      for (const sessionId of Array.from(activeRequestIdsRef.current.keys())) {
        cancelSessionTurn(sessionId);
      }
    };
    window.addEventListener("beforeunload", cancelAll);
    return () => window.removeEventListener("beforeunload", cancelAll);
  }, [cancelSessionTurn]);

  useEffect(() => {
    const applyBootstrap = (event: Event) => {
      const bootstrap = (event as CustomEvent).detail || window.__ECHOSPEAK_DESKTOP_BOOTSTRAP__;
      if (!bootstrap) return;
      const mapped = (Array.isArray(bootstrap.threads) ? bootstrap.threads : []).map((item: any) => ({
        id: String(item.thread_id || item.id || ""),
        name: String(item.title || item.name || "Session"),
        at: normalizeTimestampMs(item.last_active_at || item.created_at || Date.now()),
        projectId: String(item.project_id || ""),
        messageCount: Number(item.message_count || 0),
        surface: String(item.surface || "chat"),
        agentRuntime: String(item.agent_runtime || "echo"),
        environment: String(item.environment || ""),
      }));
      setProjects(Array.isArray(bootstrap.projects) ? bootstrap.projects : []);
      setThreads(mapped);
      setActiveProjectId(String(bootstrap.active_project_id || ""));
      setThreadState((bootstrap.thread_state || null) as ThreadSessionState | null);
      const sessionId = String(bootstrap.active_session_id || "");
      const mustRebind = Boolean(sessionId && activeThreadIdRef.current === sessionId);
      if (mustRebind) {
        activeThreadIdRef.current = "";
        setActiveThreadId("");
        window.setTimeout(() => {
          activeThreadIdRef.current = sessionId;
          setActiveThreadId(sessionId);
        }, 0);
      } else {
        activeThreadIdRef.current = sessionId;
        setActiveThreadId(sessionId);
      }
      // Keep the bootstrap projection hidden until the authoritative refresh
      // below has completed.  This avoids rendering stale/ephemeral Sessions.
      void refreshThreads().then((ok) => {
        if (ok) setInitialHydrationComplete(true);
      });
    };
    window.addEventListener("echospeak-desktop-bootstrap", applyBootstrap);
    return () => window.removeEventListener("echospeak-desktop-bootstrap", applyBootstrap);
  }, []);

  useEffect(() => {
    activeThreadIdRef.current = activeThreadId;
    setStreaming(Boolean(activeThreadId && streamControllersRef.current.has(activeThreadId)));
  }, [activeThreadId, inFlightSessionIds, setStreaming]);

  useEffect(() => {
    activeProjectIdRef.current = activeProjectId;
  }, [activeProjectId]);

  useEffect(() => {
    if (!initialHydrationComplete || !activeThreadId) return;
    if (activeThreadId) {
      localStorage.setItem("echospeak.active_thread_id", activeThreadId);
      // Keep legacy key updated for compatibility if needed
      localStorage.setItem("echospeak.thread_id", activeThreadId);
      loadHistory(activeThreadId);
      refreshThreadState(activeThreadId);
    }
  }, [activeThreadId, initialHydrationComplete]);

  // Reminders firing into a chat (app/reminderFeed.ts): refresh it if it's open.
  useEffect(() => {
    if (!initialHydrationComplete) return;
    let latest = -1;
    const tick = async () => {
      try {
        const resp = await fetchWithTimeout(`${apiBase}/lean/notifications?after=${Math.max(latest, 0)}`, undefined, 8000);
        if (!resp.ok) return;
        const step = applyFeed(latest, await resp.json(), activeThreadIdRef.current, desktopMode);
        latest = step.latest;
        for (const sid of step.refresh) {
          if (!streamControllersRef.current.has(sid)) void loadHistory(sid);
        }
        if (step.notify.length) void browserNotify(apiBase, step.notify);
      } catch {
        // offline for a moment; the next poll catches up
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 20000);
    return () => window.clearInterval(timer);
  }, [apiBase, initialHydrationComplete, desktopMode]);

  /**
   * Reconstruct the completed chat timeline from durable Session → Turn records.
   * Never parse assistant prose for tools/sources; never restart live stream chrome.
   */
  const loadHistory = async (threadId: string) => {
    const requestSeq = (historyRequestSeqRef.current.get(threadId) || 0) + 1;
    historyRequestSeqRef.current.set(threadId, requestSeq);
    const startingRevision = projectionRevisionRef.current.get(threadId) || 0;
    try {
      const rawTid = String(threadId || "").trim();
      const tid = encodeURIComponent(rawTid);
      const resp = await fetchWithTimeout(`${apiBase}/history?thread_id=${tid}`, undefined, 12000);
      // Canonical ToolRun list (Session-scoped) — merge when turns omit runs after restart.
      let sessionToolRuns: any[] = [];
      try {
        const trResp = await fetchWithTimeout(
          `${apiBase}/tool-runs?session_id=${encodeURIComponent(rawTid)}&limit=200`,
          undefined,
          8000
        );
        if (trResp.ok) {
          const trBody = await trResp.json();
          sessionToolRuns = Array.isArray(trBody?.items) ? trBody.items : [];
        }
      } catch {
        sessionToolRuns = [];
      }
      if (!resp.ok) return;
      const data = await resp.json();
      if (!canApplySessionHistory({
        activeSessionId: activeThreadIdRef.current,
        targetSessionId: threadId,
        currentRequestSeq: historyRequestSeqRef.current.get(threadId) || 0,
        requestSeq,
        currentRevision: projectionRevisionRef.current.get(threadId) || 0,
        startingRevision,
        streamInFlight: streamControllersRef.current.has(threadId),
      })) return;

      const turns: any[] = Array.isArray(data?.turns) ? data.turns : [];
      if (turns.length > 0) {
        const { messages: loadedMsgs, activities: loadedActs, research: hydratedResearch } =
          projectSessionHistory(threadId, turns, sessionToolRuns, providerInfo, agents);

        // Replace — never append (idempotent refresh / session switch)
        useAppStore.setState({ messages: loadedMsgs });
        setActivities(loadedActs);
        sessionProjectionRef.current.set(threadId, { messages: loadedMsgs, activities: loadedActs });
        // Historical research remains available to Chat embeds on assistant messages.
        if (hydratedResearch.length) {
          replaceResearchRuns(hydratedResearch);
        } else {
          clearResearchRuns();
        }
        return;
      }

      // Legacy fallback: string-only history
      if (data && data.history && Array.isArray(data.history)) {
        const loadedMsgs = data.history
          .map((h: string, i: number) => {
            const isUser = h.startsWith("Human:");
            const text = h.replace(/^(Human:|Assistant:)\s*/, "").trim();
            return {
              id: `hist-legacy-${threadId}-${i}`,
              role: (isUser ? "user" : "assistant") as Role,
              text,
              at: Date.now() - (data.history.length - i) * 1000,
              skipTypewriter: true,
            };
          })
          .filter((m: Message) => m.text);
        useAppStore.setState({ messages: loadedMsgs });
        setActivities([]);
        sessionProjectionRef.current.set(threadId, { messages: loadedMsgs, activities: [] });
        clearResearchRuns();
      }
    } catch (e) {
      console.error("Failed to load history:", e);
    }
  };

  const refreshThreads = async () => {
    const firstLoad = !threadsHydratedRef.current;
    try {
      const resp = await fetchWithTimeout(`${apiBase}/threads?limit=50`, undefined, 6000);
      if (!resp.ok) throw new Error(`Threads failed (${resp.status})`);
      const data = await resp.json();
      const items = Array.isArray(data) ? data : [];
      const selectedId = activeThreadIdRef.current || localStorage.getItem("echospeak.active_thread_id") || "";
      if (selectedId && !deletedThreadIdsRef.current.has(selectedId)
          && !items.some((row: any) => String(row.thread_id || row.id || "") === selectedId)) {
        // A pinned tab may be older than the list limit. Verify it before clearing its selection.
        const current = await fetchWithTimeout(`${apiBase}/threads/${encodeURIComponent(selectedId)}`, undefined, 5000);
        if (current.ok) items.push(await current.json());
        else if (current.status === 404) {
          sessionProjectionRef.current.delete(selectedId);
          deletedThreadIdsRef.current.add(selectedId);
        } else return false;
      }
      if (activeThreadIdRef.current && activeThreadIdRef.current !== selectedId) return false;
      const mapped = items.map((item: any) => ({
        id: String(item.thread_id || item.id || ""),
        name: String(item.title || item.name || "Session"),
        at: normalizeTimestampMs(item.last_active_at || item.created_at || Date.now()),
        projectId: String(item.project_id || ""),
        messageCount: Number(item.message_count || 0),
        surface: String(item.surface || "chat"),
        agentRuntime: String(item.agent_runtime || "echo"),
        environment: String(item.environment || ""),
      })).filter((item: any) => {
        if (!item.id || deletedThreadIdsRef.current.has(item.id)) return false;
        const placeholder = isEmptySessionDraft(item);
        if (!placeholder) return true;
        // A zero-message Session is a draft. Show it only while it is the
        // explicitly selected draft; never resurrect abandoned placeholders
        // after an AI response or Session refresh.
        if (item.id !== selectedId) return false;
        item.name = "New Session";
        return true;
      });
      threadsHydratedRef.current = true;
      if (mapped.length) {
        setThreads(mapped);
        // Only the first load opens the most recent Session. Later, a Session that's gone (deleted here or
        // elsewhere) leaves the user on the new-chat screen of the same environment, not in another one.
        const nextId = mapped.some((item: any) => item.id === selectedId) ? selectedId : firstLoad && !selectedId ? mapped[0].id : "";
        activeThreadIdRef.current = nextId;
        setActiveThreadId(nextId);
        if (!nextId) {
          useAppStore.setState({ messages: [] });
          setActivities([]);
        }
      } else {
        // Session creation belongs exclusively to explicit New Session/+ UI.
        activeThreadIdRef.current = "";
        setActiveThreadId("");
        setThreads([]);
        useAppStore.setState({ messages: [] });
        setActivities([]);
      }
      return true;
    } catch (e) {
      console.error("Failed to refresh threads:", e);
      return false;
    }
  };

  const refreshThreadState = async (threadId: string = activeThreadId) => {
    if (!threadId) return null;
    try {
      const resp = await fetchWithTimeout(`${apiBase}/threads/${encodeURIComponent(threadId)}/state`, undefined, 5000);
      if (!resp.ok) throw new Error(`Thread state failed (${resp.status})`);
      const data = (await resp.json()) as ThreadSessionState;
      if (activeThreadIdRef.current !== threadId) return data;
      setThreadState(data);
      setActiveProjectId(String(data.active_project_id || ""));
      // The scoped Thread state is the first authoritative model projection
      // available during startup.  Seed the controls from it so the picker
      // does not briefly show a global/default provider before /provider has
      // returned for this Session.
      if (data.runtime_provider || data.selected_model_id) {
        seedProviderDraft(String(data.runtime_provider || ""), String(data.selected_model_id || ""));
      }
      return data;
    } catch (e) {
      console.error("Failed to refresh thread state:", e);
      return null;
    }
  };

  const refreshProjects = async () => {
    try {
      const res = await fetch(`${apiBase}/projects`);
      if (!res.ok) throw new Error(`Projects failed (${res.status})`);
      const data = await res.json();
      setProjects(data.items || []);
      return true;
    } catch (e) {
      console.error("Failed to load projects:", e);
      return false;
    } finally {
    }
  };

  useEffect(() => {
    let cancelled = false;
    const hydrate = async () => {
      // Dashboard mounts only after the desktop host reports ready, but a
      // recovering sidecar can still race the first authenticated requests.
      // Retry safe reads; never create a Session as part of hydration.
      let hydrated = false;
      for (let attempt = 0; attempt < 4 && !cancelled; attempt += 1) {
        const [threadsReady, projectsReady] = await Promise.all([refreshThreads(), refreshProjects()]);
        if (threadsReady && projectsReady) {
          hydrated = true;
          break;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 350 * (attempt + 1)));
      }
      if (!cancelled && hydrated) setInitialHydrationComplete(true);
    };
    void hydrate();
    return () => { cancelled = true; };
  }, [apiBase]);

  const createNewThread = async (projectId: string = "", requestedTitle: string = "New Session"): Promise<string> => {
    if (threadCreationFlightRef.current) return threadCreationFlightRef.current;
    const idempotencyKey = crypto.randomUUID();
    const flight = (async (): Promise<string> => {
      try {
        const resp = await fetch(`${apiBase}/threads`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: requestedTitle, source: "web", project_id: projectId, idempotency_key: idempotencyKey }),
        });
        if (!resp.ok) throw new Error(`Create thread failed (${resp.status})`);
        const data = await resp.json();
        const nextThread = { id: String(data.thread_id), name: String(data.title || "New Session"), at: normalizeTimestampMs(data.last_active_at || data.created_at || Date.now()), projectId: String(data.project_id || projectId || "") };
        projectionRevisionRef.current.set(nextThread.id, 0);
        sessionProjectionRef.current.set(nextThread.id, { messages: [], activities: [] });
        activeThreadIdRef.current = nextThread.id;
        setThreads((prev) => [
          nextThread,
          ...prev.filter((item) => item.id !== nextThread.id && !isEmptySessionDraft(item)),
        ]);
        setActiveThreadId(nextThread.id);
        useAppStore.setState({ messages: [] });
        setActivities([]);
        clearResearchRuns();
        setStreaming(false);
        return nextThread.id;
      } catch (e) {
        console.error("Failed to create thread:", e);
        return "";
      }
    })();
    threadCreationFlightRef.current = flight;
    try {
      return await flight;
    } finally {
      if (threadCreationFlightRef.current === flight) threadCreationFlightRef.current = null;
    }
  };

  const switchThread = (id: string) => {
    if (id === activeThreadId) return;
    // A Session owns its request. Navigation changes only the projection;
    // it must not cancel another Session's durable execution.
    const previousId = String(activeThreadIdRef.current || activeThreadId || "");
    if (previousId) {
      sessionProjectionRef.current.set(previousId, {
        messages: useAppStore.getState().messages,
        activities,
      });
    }
    activeThreadIdRef.current = id;
    setThreads((prev) => prev.filter((item) => item.id === id || !isEmptySessionDraft(item)));
    setActiveThreadId(id);
    // Select this Session’s live turn without stopping or clearing other turns.
    lean.select(id);
    setMention(null);
    setStreaming(streamControllersRef.current.has(id));
    // Restore the cached projection immediately; idle Sessions also refresh history.
    const cachedProjection = sessionProjectionRef.current.get(id);
    useAppStore.setState({ messages: cachedProjection?.messages || [] });
    setActivities(cachedProjection?.activities || []);
    clearResearchRuns();
  };

  const deleteThread = async (id: string) => {
    // Decided before anything changes: which environment this Session was in, and whether it was open.
    const env = threadEnvironment(id);
    const wasOpen = id === activeThreadIdRef.current;
    const deleted = threads.find((t) => t.id === id);
    try {
      const response = await fetch(`${apiBase}/threads/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === "string" ? body.detail : `Delete Session failed (${response.status})`);
      }
    } catch (e2) {
      // Not deleted: keep it in the list instead of hiding a Session that still exists.
      window.alert(e2 instanceof Error ? e2.message : "Could not delete the conversation.");
      return;
    }
    deletedThreadIdsRef.current.add(id);
    sessionProjectionRef.current.delete(id);
    setThreads((prev) => prev.filter((t) => t.id !== id));
    setOverviewRows(prev => prev?.filter(row => row.thread_id !== id) ?? null);
    if (roomThreadIds.has(id)) void refreshRoster();
    if (!wasOpen || activeThreadIdRef.current !== id) return;
    cancelSessionTurn(id);
    // Stay in the same environment: its most recent Session (Code: in the same project), or its new-chat screen.
    const next = threads
      .filter((t) => t.id !== id && !deletedThreadIdsRef.current.has(t.id) && !isEmptySessionDraft(t)
        // One assistant has one list: the newest chat left in it, whoever answers there.
        && (assistantMode === "unified" && env !== "code" ? environmentOf(t, roomThreadIds) !== "code" : environmentOf(t, roomThreadIds) === env) && (env !== "code" || (t.projectId || "") === (deleted?.projectId || "")))
      .sort((a, b) => (b.at || 0) - (a.at || 0))[0];
    setEnvironment(next ? environmentOf(next, roomThreadIds) : env);
    if (next) {
      switchThread(next.id);
      return;
    }
    activeThreadIdRef.current = "";
    setActiveThreadId("");
    useAppStore.setState({ messages: [] });
    setActivities([]);
    setThreadState(null);
    if (env === "code") { setCodeConversationOpen(false); setMainPage("code"); }
    else if (env === "agents") setMainPage("agents");
    else { setActiveProjectId(""); setMainPage("chat"); }
  };

  const attachFolder = async (candidatePath: string = "") => {
    let path = candidatePath.trim();
    if (!path) {
      if (desktopMode) {
        try { path = String(await pickDesktopProjectFolder() || ""); } catch { /* surfaced by the desktop host */ }
      } else {
        try {
          const picker = await fetch(`${apiBase}/projects/pick-folder`, { method: "POST" });
          if (picker.ok) path = String((await picker.json()).path || "");
        } catch { /* native picker may not be available outside the desktop host */ }
      }
    }
    if (!path) return;
    // Trust gives Echo file and terminal tools in this folder, so it is asked, as the terminal asks it.
    // The legacy layout keeps its old behaviour.
    const trust = assistantMode === "unified" ? (window.confirm(trustQuestion(path)) ? "trusted" : "untrusted") : "trusted";
    const response = await fetch(`${apiBase}/projects/attach-folder`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, session_id: activeThreadId, trust_state: trust }),
    });
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Could not attach folder");
    const project = await response.json();
    await refreshProjects();
    setActiveProjectId(String(project.id || ""));
    setThreads(items => items.map(item => item.id === activeThreadId ? { ...item, projectId: String(project.id || "") } : item));
    await refreshThreadState(activeThreadId);
  };

  const folderPathFromDrop = (event: React.DragEvent): string => {
    const file = event.dataTransfer.files?.[0] as (File & { path?: string }) | undefined;
    if (file?.path) return file.path;
    const uri = event.dataTransfer.getData("text/uri-list").split(/\r?\n/).find(line => line && !line.startsWith("#")) || "";
    const plain = event.dataTransfer.getData("text/plain").trim();
    const value = uri || plain;
    if (/^file:\/\//i.test(value)) {
      try { return decodeURIComponent(new URL(value).pathname).replace(/^\/(?:([A-Za-z]:))/, "$1"); } catch { return ""; }
    }
    return /^[A-Za-z]:[\\/]/.test(value) ? value : "";
  };

  const renameThread = async (id: string, title: string) => {
    const response = await fetch(`${apiBase}/threads/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) });
    if (!response.ok) return;
    const data = await response.json();
    setThreads(items => items.map(item => item.id === id ? { ...item, name: String(data.title || title) } : item));
  };

  const {
    providerInfo, setProviderModels, providerDraft, pickModel, messageSent, seedProviderDraft, providerError, switchingProvider, backendOnline, setBackendOnline, lmStudioOnly,
    refreshProviderInfo, showModelPicker, modelPickerOptions, modelPickerValue, modelsLoading,
  } = useProviderSettings({ apiBase, activeThreadIdRef, cancelSessionTurn });
  // How hard the model thinks is a saved setting shared with the terminal (settings.json `chat_*`); localStorage
  // only mirrors it for the Companion window, which reads it from there.
  const [settingError, setSettingError] = useState("");
  const [thinkingEnabled, setThinkingEnabled] = useSavedSetting<boolean>(
    apiBase, "chat_thinking_enabled", window.localStorage.getItem("echospeak.chat.thinking_enabled") !== "false", parseBool,
    (value) => window.localStorage.setItem("echospeak.chat.thinking_enabled", String(value)),
    "echospeak.chat.thinking_enabled", setSettingError,
  );
  const [reasoningEffort, setReasoningEffort] = useSavedSetting<ReasoningEffort>(
    apiBase, "chat_reasoning_effort", parseEffort(window.localStorage.getItem("echospeak.chat.reasoning_effort")) ?? "medium", parseEffort,
    (value) => window.localStorage.setItem("echospeak.chat.reasoning_effort", value),
    "echospeak.chat.reasoning_effort", setSettingError,
  );

  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  // The scroller is keyed by conversation, so it's replaced on every switch: observers follow the element
  // itself (a callback ref), not whatever chatScrollRef held when an effect last ran.
  const [chatScrollEl, setChatScrollEl] = useState<HTMLDivElement | null>(null);
  const attachChatScroll = useCallback((el: HTMLDivElement | null) => { chatScrollRef.current = el; setChatScrollEl(el); }, []);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  const chatBottomRef = useRef<HTMLDivElement | null>(null);
  /** Follow new messages while the user is at the bottom; leave the view alone once they scroll up (app/chatFollow.ts). */
  const followerRef = useRef(new ChatFollower());
  const sessionScrollRef = useRef<Map<string, { top: number; atBottom: boolean }>>(new Map());
  /** Sessions deleted here: a list refresh racing the delete never brings one back. */
  const deletedThreadIdsRef = useRef<Set<string>>(new Set());
  /** After the first Session list load, refreshes never open a Session on their own. */
  const threadsHydratedRef = useRef(false);
  const pinBottomRafRef = useRef(0);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    const resize = () => {
      el.style.overflowY = "hidden";
      el.style.height = "0px";
      const fullHeight = el.scrollHeight;
      el.style.height = `${Math.min(fullHeight, 156)}px`;
      el.toggleAttribute("data-scrollable", fullHeight > 156);
      if (fullHeight > 156) el.style.overflowY = "auto";
    };
    resize();
    let width = el.getBoundingClientRect().width;
    const observer = new ResizeObserver(() => {
      const nextWidth = el.getBoundingClientRect().width;
      if (nextWidth === width) return;
      width = nextWidth;
      resize();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [input, activeThreadId, mainPage, codeConversationOpen]);


  const timeline = useMemo<TimelineItem[]>(() => {
    // Chat is a conversation projection. Durable operational evidence stays in
    // Studio/Viewer. While streaming, thinking steps are ephemeral live chrome.
    // After the turn, only durable actionable errors remain with message bubbles.
    const merged: TimelineItem[] = [
      ...messages.map(
        (m): TimelineItem => ({
          kind: "message",
          id: m.id,
          at: m.at,
          msg: m,
        })
      ),
      ...activities
        .filter((item) => shouldIncludeChatActivity(String(item.kind || ""), streaming))
        .map(
          (a): TimelineItem => ({
            kind: "activity",
            id: a.id,
            at: a.at,
            item: a,
          })
        ),
    ];
    // Chronological user/assistant history with live activity + persistent errors.
    const kindRank = (k: TimelineItem["kind"]) =>
      k === "message" ? 0 : k === "activity" ? 1 : 2;
    merged.sort((a, b) => {
      const dt = a.at - b.at;
      if (dt !== 0) return dt;
      return kindRank(a.kind) - kindRank(b.kind);
    });
    return merged;
  }, [messages, activities, streaming]);

  const lastMsgLen = messages.length ? (messages[messages.length - 1]?.text || "").length : 0;
  const activityLen = activities.length;

  /**
   * Pin chat fully to the latest content. Instant scroll only — smooth scrolling
   * gets interrupted mid-animation when content keeps growing and leaves the view at ~90–98%.
   */
  const scrollChatToBottom = useCallback((force: boolean = false) => {
    if (!force && !followerRef.current.shouldPin()) return;
    const el = chatScrollRef.current;
    if (!el) return;

    const pin = () => {
      // The user may have started scrolling up since this was scheduled.
      if (!force && !followerRef.current.shouldPin()) return;
      // Direct assignment is more reliable than scrollTo for max bottom.
      el.scrollTop = el.scrollHeight;
      // Bottom sentinel (if mounted) — catches residual subpixel / padding cases.
      try {
        chatBottomRef.current?.scrollIntoView({ block: "end", behavior: "auto" });
      } catch {
        // ignore
      }
      el.scrollTop = el.scrollHeight;
    };

    pin();
    if (pinBottomRafRef.current) cancelAnimationFrame(pinBottomRafRef.current);
    // Two more frames: after React paint, then after layout (markdown / framer-motion / embeds).
    pinBottomRafRef.current = requestAnimationFrame(() => {
      pin();
      pinBottomRafRef.current = requestAnimationFrame(pin);
    });
  }, []);

  const onChatScroll = () => {
    const el = chatScrollRef.current;
    if (!el) return;
    followerRef.current.onScroll(el);
    const away = !followerRef.current.following && distanceFromBottom(el) > 240;
    setShowJumpToLatest(previous => (previous === away ? previous : away));
    const sessionId = String(activeThreadIdRef.current || "");
    if (sessionId) sessionScrollRef.current.set(sessionId, { top: el.scrollTop, atBottom: followerRef.current.following });
  };
  const onChatWheel = (event: React.WheelEvent<HTMLDivElement>) => {
    const el = chatScrollRef.current;
    // A wheel an inner scroller takes (the thinking box, a long tool output) scrolls that box, not the chat:
    // reading back inside the thinking box mustn't stop the chat following what comes below it.
    if (el && !innerScrollerTakes(event.target as Element | null, el, event.deltaY)) followerRef.current.onWheel(event.deltaY, el);
  };
  const jumpToLatest = () => {
    followerRef.current.reset(true, chatScrollRef.current || undefined);
    setShowJumpToLatest(false);
    scrollChatToBottom(true);
  };
  const onChatKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (chatScrollRef.current) followerRef.current.onKey(event.key, chatScrollRef.current);
  };
  const onChatTouchStart = () => followerRef.current.onTouchStart();
  const onChatTouchEnd = () => {
    if (chatScrollRef.current) followerRef.current.onTouchEnd(chatScrollRef.current);
  };

  useLayoutEffect(() => {
    const el = chatScrollRef.current;
    if (!el || !activeThreadId) return;
    const saved = sessionScrollRef.current.get(activeThreadId);
    const restore = () => {
      if (saved?.atBottom || !saved) el.scrollTop = el.scrollHeight;
      else el.scrollTop = Math.min(saved.top, Math.max(0, el.scrollHeight - el.clientHeight));
      followerRef.current.reset(saved?.atBottom ?? true, el);
    };
    restore();
    requestAnimationFrame(restore);
  }, [activeThreadId]);

  useEffect(() => {
    // initial mount / tab switch — always jump to latest
    if (leftTab === "chat") {
      followerRef.current.reset(true);
      scrollChatToBottom(true);
    }
  }, [leftTab, scrollChatToBottom]);

  // Re-pin whenever timeline / draft / tools grow, unless user scrolled up.
  useLayoutEffect(() => {
    if (leftTab !== "chat") return;
    scrollChatToBottom(false);
  }, [
    leftTab,
    timeline.length,
    lastMsgLen,
    activityLen,
    streaming,
    speaking,
    scrollChatToBottom,
  ]);

  // While streaming/speaking, content height keeps changing after effects run — keep pinned.
  useEffect(() => {
    if (leftTab !== "chat") return;
    if (!streaming && !speaking) return;
    const id = window.setInterval(() => {
      if (followerRef.current.shouldPin()) scrollChatToBottom(false);
    }, 80);
    return () => window.clearInterval(id);
  }, [leftTab, streaming, speaking, scrollChatToBottom]);

  // When message/tool nodes resize (markdown, embeds, ops card), stay at true bottom.
  useEffect(() => {
    const el = chatScrollEl;
    if (!el || typeof ResizeObserver === "undefined") return;

    const pinIfStuck = () => {
      if (followerRef.current.shouldPin()) scrollChatToBottom(false);
    };

    const ro = new ResizeObserver(() => pinIfStuck());
    const observeChildren = () => {
      ro.disconnect();
      for (const child of Array.from(el.children)) ro.observe(child);
    };
    observeChildren();

    const mo = new MutationObserver(() => {
      observeChildren();
      pinIfStuck();
    });
    mo.observe(el, { childList: true, subtree: true, characterData: true });

    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, [scrollChatToBottom, chatScrollEl]);


  const sendText = async (overrideText?: string, voiceTranscript?: VoiceTranscript, recovery?: { id: string; session: string }) => {
    const raw = overrideText ?? input;
    if (!raw.trim() && !recovery) return;
    // Session creation has one explicit owner: the + controls in the sidebar.
    // Composer submission, navigation, hydration, and assistant replies never
    // invent a Session.
    const streamThreadId = String(recovery?.session || activeThreadIdRef.current || activeThreadId || "").trim();
    if (!streamThreadId) return;
    // A new message after Stop un-pauses that chat's queue.
    if (!recovery) followUps.resume(streamThreadId);
    const appendTurnMessage = (message: Message) => {
      const visible = activeThreadIdRef.current === streamThreadId;
      const cached = sessionProjectionRef.current.get(streamThreadId);
      const current = visible ? useAppStore.getState().messages : cached?.messages || [];
      const next = current.some(item => item.id === message.id)
        ? current.map(item => item.id === message.id ? message : item) : [...current, message];
      sessionProjectionRef.current.set(streamThreadId, { messages: next, activities: cached?.activities || [] });
      if (visible) useAppStore.setState({ messages: next });
    };
    const runRequestId = recovery?.id || crypto.randomUUID();
    const streamProjectId = String(activeProjectIdRef.current || activeProjectId || "");
    if (!recovery) { messageSent(streamThreadId); cancelSessionTurn(streamThreadId); }
    const streamController = new AbortController();
    streamControllersRef.current.set(streamThreadId, streamController);
    activeRequestIdsRef.current.set(streamThreadId, runRequestId);
    setSessionInFlight(streamThreadId, true);

    if (!recovery) {
      // Sending a message (or resending after a failure) jumps to the newest message and follows the reply.
      followerRef.current.reset(true, chatScrollRef.current || undefined);
      scrollChatToBottom(true);
    }
    // A follow-up, quick reply or retry sends its own text: what is being typed stays.
    if (!recovery && (!overrideText || voiceTranscript)) setInput("");

    const clampContext = (t: string, n: number) => {
      const s = (t || "").replace(/\s+/g, " ").trim();
      if (s.length <= n) return s;
      return s.slice(0, n).trimEnd() + "…";
    };

    const shouldAttachMonitor = (q: string) => {
      const low = (q || "").toLowerCase();
      if (!monitoring) return false;
      if (!monitorText || !monitorText.trim()) return false;
      if (low.includes("on my screen") || low.includes("on my desktop") || low.includes("what am i looking") || low.includes("what do you see")) return true;
      if (low.includes("watching") || low.includes("seeing") || low.includes("look at") || low.includes("this") || low.includes("that") || low.includes("here")) return true;
      return false;
    };

    const desktopContext = !voiceTranscript && shouldAttachMonitor(raw) ? clampContext(monitorText, 1200) : "";
    const requestText = desktopContext ? `${raw}\n\nLive desktop context:\n${desktopContext}` : raw;

    const ctxWindow = Number(providerInfo?.context_window || 0) || 32768;
    const userMsg: Message = {
      id: crypto.randomUUID(),
      clientRequestId: runRequestId,
      role: "user",
      text: raw,
      at: Date.now(),
      usage: buildMessageUsage(raw, messages, ctxWindow, {
        provider: providerInfo?.provider,
        model: providerInfo?.model,
      }),
    };
    projectionRevisionRef.current.set(
      streamThreadId,
      (projectionRevisionRef.current.get(streamThreadId) || 0) + 1,
    );
    if (!recovery) appendTurnMessage(userMsg);
    setStreaming(true);
    lean.start(runRequestId, streamThreadId);
    setMention(null);
    /** Backend Execution id once the run starts. */
    let durableTurnId = "";
    let finalHandled = false;
    // Close any prior-Turn running chrome so this turn never inherits it.
    setActivities((prev) => {
      const closed = prev.map((a) => {
        if (a.kind === "tool" && a.status === "running") {
          return {
            ...a,
            status: "error" as const,
            output: a.output || "Superseded by a new Turn",
          };
        }
        if (a.kind === "thinking" && a.steps?.some((s) => s.status === "running")) {
          return {
            ...a,
            steps: a.steps.map((s) =>
              s.status === "running" ? { ...s, status: "done" as const } : s
            ),
          };
        }
        return a;
      });
      // Drop idle "thinking…" shells from prior turns (keep completed tool rows).
      const pruned = closed.filter(
        (a) =>
          !(
            a.kind === "thinking" &&
            (!a.steps?.length || a.steps.every((s) => s.content === "thinking…" || s.status === "done"))
          )
      );
      return pruned;
    });
    try {
      const resp = await recoverableQuery(apiBase, {
          message: requestText,
          include_memory: true,
          thread_id: streamThreadId,
          workspace: threads.find(thread => thread.id === streamThreadId)?.surface === "code" ? "coding" : undefined,
          client_request_id: runRequestId,
          thinking_enabled: providerInfo?.model_profile?.thinking_controls?.supported
            ? (providerInfo.model_profile.thinking_controls.toggle ? thinkingEnabled : true) : false,
          reasoning_effort: reasoningEffort,
          transport: voiceTranscript ? "voice" : "chat",
          voice_turn_id: voiceTranscript?.voiceTurnId,
        }, streamController.signal, Boolean(recovery));
      if (!resp.ok) {
        const errText = await resp.text();
        throw new Error(errText || `HTTP ${resp.status}`);
      }

      if (!resp.body) {
        throw new Error("No response body");
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      // Monotonic stream seq (backend) — ignore reordered/stale reconnect frames.
      let maxStreamSeq = 0;
      let nativeAudioPlayed = false;

      while (true) {
        if (streamController.signal.aborted) break;
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx = buffer.indexOf("\n");
        while (idx !== -1) {
          const line = buffer.slice(0, idx).trim();
          buffer = buffer.slice(idx + 1);
          idx = buffer.indexOf("\n");
          if (!line) continue;

          let evt: AgentStreamEvent & { seq?: number };
          try {
            evt = JSON.parse(line) as AgentStreamEvent & { seq?: number };
          } catch (e) {
            continue;
          }
          if (streamController.signal.aborted) continue;
          if (!ownsStreamCleanup(streamControllersRef.current.get(streamThreadId), streamController)) continue;
          const visible = isStreamThreadCurrent(streamThreadId, activeThreadIdRef.current);
          const evtSeq = Number((evt as { seq?: number }).seq || 0);
          if (evtSeq > 0) {
            if (evtSeq <= maxStreamSeq) {
              // Stale or duplicated frame after reconnect — do not apply.
              continue;
            }
            maxStreamSeq = evtSeq;
          }
          // Lean runtime events render through the agent timeline, not the legacy cards.
          if ((evt as any).type === "voice_audio") {
            if (visible && useAppStore.getState().speechEnabled && (voiceReadAloud || voiceConversationMode || voiceTranscript?.providerId === "gemini-live")) {
              try {
                const played = await liveAudioPlayback.enqueue(evt as unknown as LiveAudioPacket, speaking => {
                  useAppStore.getState().setSpeaking(speaking);
                  setVoicePhase(speaking ? "speaking" : "idle");
                });
                nativeAudioPlayed = nativeAudioPlayed || played;
              } catch (error) { setVoiceNotice(error instanceof Error ? error.message : "Live audio playback failed."); }
            }
            continue;
          }
          if (isLeanEvent(evt as unknown as LeanEvent)) {
            const leanEvt = evt as unknown as LeanEvent;
            if (leanEvt.type === "run_start") {
              const execId = String(leanEvt.execution_id || "");
              if (execId) {
                durableTurnId = execId;
                activeExecutionIdsRef.current.set(streamThreadId, execId);
                if (!recovery) appendTurnMessage({ ...userMsg, executionId: execId });
              }
              // The legacy bootstrap "thinking…" card is not part of a lean turn.
              if (visible) setActivities((prev) => prev.filter((a) => !(a.kind === "thinking" && a.request_id === runRequestId)));
            }
            if (leanEvt.type === "memory_saved" && typeof leanEvt.memory_count === "number") {
              continue;
            }
            if (leanEvt.type !== "final") {
              lean.push(leanEvt, streamThreadId);
              continue;
            }
            // Final: commit exactly what streamed, one message per agent.
            if (finalHandled) continue;
            finalHandled = true;
            const done = lean.finish(streamThreadId);
            const finalExecId = String(leanEvt.execution_id || durableTurnId || "");
            const committed = done ? done.order.map((id) => done.messages[id]).filter(Boolean) : [];
            const ctxWindowLean = Number(providerInfo?.context_window || 0) || 32768;
            for (const item of committed) {
              const text = item.text || item.segments.filter((s) => s.kind === "text").map((s) => (s as { text: string }).text).join("\n\n").trim();
              appendTurnMessage({
                id: item.messageId,
                role: "assistant",
                text,
                at: item.startedAt,
                skipTypewriter: true,
                lean: { ...item, status: item.status === "streaming" ? "done" : item.status, text },
                executionId: finalExecId || undefined,
                clientRequestId: runRequestId,
                usage: buildMessageUsage(text, useAppStore.getState().messages, ctxWindowLean, {
                  provider: providerInfo?.provider,
                  model: providerInfo?.model,
                }),
              });
            }
            if (!committed.length && String(leanEvt.response || "").trim()) {
              appendTurnMessage({ id: crypto.randomUUID(), role: "assistant", text: String(leanEvt.response), at: Date.now(), skipTypewriter: true });
            }
            if (visible && leanEvt.thread_state && String(activeProjectIdRef.current || "") === streamProjectId) {
              setThreadState(leanEvt.thread_state);
              setActiveProjectId(String(leanEvt.thread_state.active_project_id || ""));
            }
            if (visible) setStreaming(false);
            const spokenLean = String(committed[committed.length - 1]?.text || leanEvt.response || "").trim();
            if (visible && nativeAudioPlayed) {
              if (nativeLiveVoice && voiceConversationMode && activeThreadIdRef.current === streamThreadId) {
                // Listen for the next utterance while queued speech plays; actual speech stops playback.
                void start(true);
              } else {
                void liveAudioPlayback.finished().then(played => {
                  if (played && voiceConversationMode && activeThreadIdRef.current === streamThreadId && !streamControllersRef.current.has(streamThreadId)) void start();
                });
              }
            } else if (visible && !(evt as any)._recovered && spokenLean && (voiceReadAloud || voiceConversationMode)) {
              void speakLocalText(spokenLean, {
                clientTurnId: voiceTranscript?.clientTurnId || runRequestId,
                requestId: runRequestId,
                executionId: finalExecId,
              }).then((played) => {
                if (played && voiceConversationMode && activeThreadIdRef.current === streamThreadId && !streamControllersRef.current.has(streamThreadId)) {
                  resumeAfterReply();
                }
              });
            }
            void refreshThreads();
            // A topic title is generated independently of the reply; refresh without delaying it.
            if (!messages.some(message => message.role === "user")) [2500, 7000, 15000].forEach(delay => window.setTimeout(() => void refreshThreads(), delay));
            void refreshRoster();
            continue;
          }
          if (evt.type === "error" && visible) {
            setStreaming(false);
            setActivities((prev) => recovery && alreadyTold(evt.message, prev) ? prev : [
              ...prev,
              { kind: "error", id: crypto.randomUUID(), message: evt.message, at: Date.now() },
            ]);
          }
        }
      }
    } catch (err) {
      if (streamController.signal.aborted) {
        // Explicit same-Session supersession/delete: never paint a cancellation error.
        return;
      }
      if (!ownsStreamCleanup(streamControllersRef.current.get(streamThreadId), streamController)) return;
      const msg = String(err);
      const pretty = msg.includes("Failed to fetch") ? `Backend offline (${apiBase})` : msg;
      if (activeThreadIdRef.current === streamThreadId) setBackendOnline(false);
      appendTurnMessage({ id: crypto.randomUUID(), role: "assistant", text: `Error: ${pretty}`, at: Date.now() });
      if (activeThreadIdRef.current === streamThreadId) setActivities((prev) => [
        ...prev,
        { kind: "error", id: crypto.randomUUID(), message: pretty, at: Date.now() },
      ]);
    } finally {
      const owned = ownsStreamCleanup(streamControllersRef.current.get(streamThreadId), streamController);
      const sameThread = isStreamThreadCurrent(streamThreadId, activeThreadIdRef.current);
      const aborted = streamController.signal.aborted;

      if (owned) {
        streamControllersRef.current.delete(streamThreadId);
        if (activeRequestIdsRef.current.get(streamThreadId) === runRequestId) {
          activeRequestIdsRef.current.delete(streamThreadId);
          activeExecutionIdsRef.current.delete(streamThreadId);
        }
        setSessionInFlight(streamThreadId, false);
      }

      // A superseded controller owns no visible or durable projection cleanup.
      if (!owned) return;

      if (sameThread) setStreaming(false);
      // A lean turn interrupted before its final event keeps what already streamed.
      if (lean.get(streamThreadId)?.requestId === runRequestId) {
        const leftover = lean.finish(streamThreadId);
        if (leftover && !finalHandled) {
          for (const id of leftover.order) {
            const item = leftover.messages[id];
            if (!item || !item.segments.length) continue;
            const text = item.segments.filter((s) => s.kind === "text").map((s) => (s as { text: string }).text).join("\n\n").trim();
            appendTurnMessage({
              id: item.messageId,
              role: "assistant",
              text: text || (aborted ? "Stopped." : "Interrupted."),
              at: item.startedAt,
              skipTypewriter: true,
              lean: {
                ...item,
                status: "failed",
                text,
                segments: item.segments.map((s) =>
                  s.kind === "tool" && s.status === "running"
                    ? { ...s, status: "failed" as const }
                    : s.kind === "thinking" && !s.endedAt
                    ? { ...s, endedAt: Date.now() }
                    : s
                ),
              },
            });
          }
        }
      }
      if (!finalHandled && streamThreadId && !aborted && sameThread) {
        void refreshThreadState(streamThreadId);
      }
      if (finalHandled && !aborted && sameThread) {
        window.setTimeout(async () => {
          // Steers that arrived too late were queued by the backend; show them either way.
          void followUps.refresh(streamThreadId);
          if (followUps.isPaused(streamThreadId)) return;
          try {
            await startNextFollowUp(streamThreadId);
          } catch {
            // The durable queue remains available for the next idle reconnect.
          }
        }, 200);
      }
    }
  };

  const startNextFollowUp = (session: string, force = false) => startFollowUp({
    apiBase, session, force,
    canStart: () => activeThreadIdRef.current === session && !streamControllersRef.current.has(session),
    send: (message) => void sendText(message),
    keep: (item) => followUps.keepUnsent(session, item),
  });
  const requeueUnsent = async (row: UnsentItem) => {
    if (!(await followUps.requeueUnsent(row)) || activeThreadIdRef.current !== row.session) return;
    void followUps.refresh(row.session);
    if (!followUps.isPaused(row.session)) await startNextFollowUp(row.session);
  };

  const recoveredRunsRef = useRef(new Set<string>());
  useEffect(() => {
    const session = String(activeThreadId || "");
    if (!initialHydrationComplete || !session || streamControllersRef.current.has(session)) return;
    let disposed = false;
    void fetch(`${apiBase}/query/runs?thread_id=${encodeURIComponent(session)}`).then(async response => {
      if (!response.ok) return;
      const data = await response.json();
      const run = runToRecover(data.items || []);
      if (!disposed && run && !recoveredRunsRef.current.has(run.id) && !streamControllersRef.current.has(session)) {
        await loadHistory(session);
        if (disposed || activeThreadIdRef.current !== session || streamControllersRef.current.has(session)) return;
        recoveredRunsRef.current.add(run.id);
        void sendText("", undefined, { id: run.id, session });
      }
    }).catch(() => {});
    return () => { disposed = true; };
  }, [apiBase, activeThreadId, initialHydrationComplete]);

  const toggleMonitor = () =>
    setMonitoring((v) => {
      const next = !v;
      if (next) refreshMonitor();
      return next;
    });

  const stopActiveTurn = () => {
    stopTts();
    setVoicePhase("idle");
    const session = activeThreadIdRef.current || activeThreadId;
    // Stop means stop: queued follow-ups wait until you run them, instead of starting by themselves.
    followUps.pause(session);
    cancelSessionTurn(session, true);
    window.setTimeout(() => void followUps.refresh(session), 800);
  };

  /** Enter while an agent works: the message waits for this turn to end instead of cancelling it. */
  const queueFromComposer = async () => {
    const session = activeThreadIdRef.current || activeThreadId;
    if (await followUps.queue(input, session)) setInput("");
  };
  /** Steer: the running turn reads it at its next step and keeps what it has done. */
  const steerFromComposer = async () => {
    const session = activeThreadIdRef.current || activeThreadId;
    if ((await followUps.steer(input, session, activeRequestIdsRef.current.get(session))) !== "failed") setInput("");
  };
  const runNextQueued = async () => {
    const session = activeThreadIdRef.current || activeThreadId;
    followUps.resume(session);
    try {
      await startNextFollowUp(session, true);
    } finally {
      void followUps.refresh(session);
    }
  };
  // Esc stops the running turn unless a menu or picker is using it.
  useEffect(() => {
    if (!streaming) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (mention || document.querySelector(".toolbar-menu, .es-modal-scrim, .st-root")) return;
      stopActiveTurn();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => {
    const sessionId = String(activeThreadId || "").trim();
    if (!sessionId || streaming || streamControllersRef.current.has(sessionId)) return;
    const resumeQueued = async () => {
      void followUps.refresh(sessionId);
      if (followUps.isPaused(sessionId)) return;
      try {
        await startNextFollowUp(sessionId);
      } catch {
        // Persisted input remains queued until the Session is idle again.
      }
    };
    void resumeQueued();
    // sendText intentionally follows the current render's exact Session state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeThreadId, apiBase, streaming]);

  const submitVoiceTranscript = async (transcript: VoiceTranscript) => {
    if (
      String(activeThreadIdRef.current || "") !== transcript.sessionId ||
      String(activeProjectIdRef.current || "") !== transcript.projectId
    ) {
      setVoicePhase("error");
      setVoiceNotice("Voice capture ended after the active Session changed, so it was not submitted.");
      return;
    }
    setInput(transcript.text);
    if (transcript.controlHint === "cancel_active") {
      stopTts();
      if (activeRequestIdsRef.current.get(transcript.sessionId)) {
        cancelSessionTurn(transcript.sessionId, true, transcript);
      } else {
        void fetch(
          `${apiBase}/media-runtime/voice/turns/${encodeURIComponent(transcript.voiceTurnId)}/cancel`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: transcript.sessionId }),
          },
        ).catch(() => undefined);
      }
      setVoicePhase("idle");
      setVoiceNotice("Stopped.");
      setInput("");
      return;
    }
    await sendText(transcript.text, transcript);
  };

  const {
    voicePhase, setVoicePhase, voiceNotice, setVoiceNotice, voiceInputLevel,
    voiceReadAloud, voiceConversationMode, wakeWordEnabled,
    nativeLiveVoice, pauseVoice, resumeAfterReply,
    toggleReadAloud, toggleVoiceMode, toggleWakeWord, start, stop, speakLocalText,
  } = useVoice({
    apiBase, activeThreadId, activeProjectId, activeThreadIdRef, activeProjectIdRef,
    streaming, listening, setListening, speechEnabled, onTranscript: submitVoiceTranscript,
    nativeLiveAvailable: providerInfo?.provider === "gemini" && /live|native-audio/i.test(providerInfo?.model || ""),
    onInterrupt: () => { if (streamControllersRef.current.has(activeThreadIdRef.current)) cancelSessionTurn(activeThreadIdRef.current, true); },
  });

  useLayoutEffect(() => {
    if (voiceConversationMode) scrollChatToBottom();
  }, [voiceConversationMode, scrollChatToBottom]);

  const reviseMessage = async (message: Message, text: string) => {
    const source = activeThreadIdRef.current;
    if (messageActionBusy || streamControllersRef.current.has(source)) throw new Error("Stop this chat or wait for its reply before retrying.");
    if (!message.executionId && !message.clientRequestId) throw new Error("Reload this chat to retrieve the prompt's saved identity.");
    setMessageActionBusy(true);
    let continuationId = "";
    try {
      const response = await fetch(`${apiBase}/threads/${encodeURIComponent(source)}/branch`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ execution_id: message.executionId || "", client_request_id: message.clientRequestId || "" }),
      });
      const branch = await response.json();
      if (!response.ok) throw new Error(typeof branch.detail === "string" ? branch.detail : "Couldn't continue from this prompt.");
      await refreshThreads(); await refreshRoster();
      if (activeThreadIdRef.current !== source) throw new Error("The branch is saved in your chats. Open it to continue; your current chat was left in place.");
      stopTts();
      switchThread(branch.thread_id);
      activeProjectIdRef.current = String(branch.project_id || "");
      setActiveProjectId(activeProjectIdRef.current);
      await loadHistory(branch.thread_id);
      await refreshProviderInfo({ allowRetry: true });
      continuationId = branch.thread_id;
    } finally { setMessageActionBusy(false); }
    if (activeThreadIdRef.current !== continuationId) throw new Error("Your branch is saved. Open it to send the revised prompt.");
    followerRef.current.reset(true, chatScrollRef.current || undefined);
    scrollChatToBottom(true);
    await sendText(text);
  };

  const readMessage = async (message: Message) => {
    if (readingId === message.id) { stopTts(); setReadingId(""); return; }
    if (voiceConversationMode) pauseVoice();
    stopTts(); setReadingId(message.id); setSpeechEnabled(true);
    await speakLocalText(message.text, { clientTurnId: `read-${crypto.randomUUID()}`, executionId: message.executionId, completeTurn: true, force: true });
    setReadingId(current => current === message.id ? "" : current);
  };

  const openVoiceSettings = () => {
    localStorage.setItem("echospeak.settings.section", "voice");
    window.dispatchEvent(new CustomEvent("echospeak.settings.navigate", { detail: "voice" }));
    if (desktopMode && !desktopSettingsWindow) void openDesktopSettingsWindow().catch(() => setDesktopSettingsOpen(true));
    else setDesktopSettingsOpen(true);
  };


  const refreshMonitor = async () => {
    try {
      const resp = await fetchWithTimeout(`${apiBase}/vision/analyze`, { method: "POST" }, 6000);
      if (!resp.ok) {
        const t = await resp.text();
        // The backend says why (no grim on Wayland, a black frame, ...): switch the monitor off and tell him
        // once, instead of staying "on" while reading nothing.
        let reason = t;
        try { reason = String(JSON.parse(t)?.detail || t); } catch { /* plain text */ }
        setMonitoring(false);
        setMonitorText("");
        window.alert(`Screen monitor stopped: ${reason || `${resp.status} ${resp.statusText}`}`);
        return;
      }
      const data = (await resp.json()) as VisionAnalyzeResponse;
      setMonitorText(String(data?.text || ""));
    } catch (e) {
    }
  };

  useEffect(() => {
    // Also with no chat open yet (fresh install): show the real default, not the first list entry.
    if (!initialHydrationComplete) return;
    refreshProviderInfo({ allowRetry: true });
  }, [apiBase, activeThreadId, initialHydrationComplete]);



  useEffect(() => {
    if (!monitoring) return;
    let cancelled = false;
    let inFlight = false;

    const tick = async () => {
      if (cancelled) return;
      if (inFlight) {
        window.setTimeout(tick, 1200);
        return;
      }
      inFlight = true;
      try {
        await refreshMonitor();
      } finally {
        inFlight = false;
      }
      window.setTimeout(tick, 2200);
    };

    tick();
    return () => {
      cancelled = true;
    };
  }, [monitoring, apiBase]);

  useEffect(() => {
    saveRuntimeLayout(typeof window !== "undefined" ? window.localStorage : null, {
      sidebarVisible: showSidebar,
      sidebarCollapsed,
      visualizerVisible: false,
      visualizerDensity: "normal",
    });
  }, [showSidebar, sidebarCollapsed]);

  useEffect(() => {
    const onResize = () => setNarrowLayout(window.innerWidth < 900);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const studioOpen = desktopMode
    ? desktopSettingsOpen
    : leftTab !== "chat" && leftTab !== "research";
  const mediaWorkspaceOpen = !desktopMode && mediaRouteActive;
  const desktopContextualWorkspace = false;
  const activeWorkspaceLabel = desktopMode ? "Conversation" : "EchoSpeak";
  /** Open Settings, optionally at a section (the Settings window reads the saved section on open). */
  const openSettingsAt = (section?: string) => {
    if (section) {
      try { localStorage.setItem("echospeak.settings.section", section); } catch { /* private mode */ }
    }
    setLeftTab("settings");
    if (desktopMode && !desktopSettingsWindow) {
      void openDesktopSettingsWindow().catch(() => setDesktopSettingsOpen(true));
    } else {
      setDesktopSettingsOpen(true);
    }
  };
  const closeStudio = () => {
    if (desktopSettingsWindow) {
      void controlDesktopWindow("close");
      return;
    }
    setLeftTab("chat");
    if (desktopMode) setDesktopSettingsOpen(false);
    if (mediaRouteActive) navigate("/app");
  };
  useEffect(() => {
    if (!desktopMode || !studioOpen) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeStudio();
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [desktopMode, studioOpen]);

  const currentObservation = openObservation?.session_id === activeThreadId ? openObservation : null;
  const conversationVisible = mainPage === "chat" || (mainPage === "code" && codeConversationOpen);
  const emptyConversation = !timeline.length && !streaming && !lean.live?.order.length && !voiceConversationMode;
  useEffect(() => {
    const project_id = mainPage === "code" && !codeConversationOpen ? codeProjectId : mainPage === "projects" ? workspaceProjectId : activeProjectId;
    workbench.setContext({ project_id, external_session_id: "" });
  }, [mainPage, codeConversationOpen, codeProjectId, workspaceProjectId, activeProjectId]);
  useEffect(() => {
    const folder = () => { void attachFolder(); };
    const key = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.code === "Backquote") { event.preventDefault(); workbench.toggleBottom(); }
      // A browser keeps Ctrl+N for itself; the desktop app doesn't use it for anything else.
      if (desktopMode && unifiedLayoutRef.current && event.ctrlKey && !event.shiftKey && !event.altKey && event.key.toLowerCase() === "n") {
        event.preventDefault(); void startChatRef.current();
      }
    };
    // Workspace details › Outputs opens an artifact in the side panel.
    const artifact = (event: Event) => {
      const id = String((event as CustomEvent<{ id?: string }>).detail?.id || "");
      if (id) { setOpenArtifact({ id }); }
    };
    window.addEventListener("echospeak:workbench-add-folder", folder); window.addEventListener("keydown", key);
    window.addEventListener("echospeak:open-artifact", artifact);
    return () => { window.removeEventListener("echospeak:workbench-add-folder", folder); window.removeEventListener("keydown", key); window.removeEventListener("echospeak:open-artifact", artifact); };
  }, [activeThreadId, mainPage]);
  // Workspace details › Context: how much of the model's context the open conversation uses (same count as the composer's meter).
  useEffect(() => {
    const window_ = Number(providerInfo?.context_window || 0);
    const used = messages.reduce((sum, m) => sum + (m.usage?.tokens ?? estimateTokens(m.text)), 0);
    workbench.setMeter({ session_id: activeThreadId || "", used, window: window_, model: String(providerInfo?.model || "") });
  }, [messages, providerInfo?.context_window, providerInfo?.model, activeThreadId]);
  // After the chat is known above: opening another chat's result must not be undone by that chat's own tab.
  // A click opens the panel; an artifact that just arrived is only presented (store.present respects a closed panel).
  useEffect(() => { if (openArtifact) { if (openArtifact.auto) workbench.present("artifact"); else workbench.open("artifact"); } }, [openArtifact]);
  const rightOpen = !voiceConversationMode && workbench.rightOpen;
  // The fixed tabs belong to a conversation. An outside coding agent reports its steps and its web pages, no results.
  const externalAgent = Boolean(workbench.context.external_session_id);
  const projectResult = mainPage === "projects" && Boolean(openArtifact) && workbench.active === "artifact";
  const board = useBoard(apiBase, activeThreadId, conversationVisible && rightOpen);
  // A project's or group's board. Switched off it is only offered under the +, and shows as a tab once opened there.
  const boardShown = Boolean(board.board?.place && (board.board.on || workbench.active === "board"));
  useEffect(() => { if (board.board && !board.board.place && workbench.active === "board") workbench.select("activity"); }, [board.board, workbench.active]);
  const openPosts = board.board?.posts.filter(post => post.status === "open") || [];
  const panelHomes: readonly HomeTab[] = conversationVisible ? HOME_TABS.filter(tab => tab !== "board" || boardShown) : externalAgent ? ["activity", "research"] : projectResult ? ["results"] : [];
  const panelNative = isNative(workbench.active) && (conversationVisible || projectResult);
  const sidebarWidthPx = showSidebar ? (sidebarCollapsed || narrowLayout ? 56 : SIDEBAR_WIDTH) : 0;
  const panelRoom = (shellWidth || window.innerWidth) - sidebarWidthPx;
  const rightOverlay = narrowLayout || panelRoom < CHAT_MIN + RIGHT_PANEL_MIN;
  const rightDocked = rightOpen && !rightOverlay;
  const dockedPanelWidth = clampPanelWidth(panelWidth, panelRoom);
  const shellColumns = [
    desktopMode
      ? [showSidebar ? (sidebarCollapsed || narrowLayout ? "56px" : `${SIDEBAR_WIDTH}px`) : null, "minmax(0, 1fr)"].filter(Boolean).join(" ")
      : runtimeGridColumns({
        sidebarVisible: showSidebar,
        sidebarCollapsed: sidebarCollapsed || narrowLayout,
        visualizerVisible: false,
        visualizerDensity: "normal",
      }),
    rightDocked ? `${dockedPanelWidth}px` : "",
  ].filter(Boolean).join(" ");

  const unifiedLayoutRef = useRef(false);
  const startChatRef = useRef<() => unknown>(() => undefined);
  const threadEnvironment = useCallback((id: string) => environmentOf(threads.find(thread => thread.id === id) || (roomThreadIds.has(id) ? { id } : undefined), roomThreadIds), [threads, roomThreadIds]);
  const closePage = useCallback(() => {
    const env = activeThreadId ? threadEnvironment(activeThreadId) : environment;
    setEnvironment(env);
    setCodeConversationOpen(env === "code" && Boolean(activeThreadId));
    setMainPage(env === "code" ? "code" : env === "agents" && !activeThreadId ? "agents" : "chat");
  }, [activeThreadId, threadEnvironment, environment]);

  // Recover the session's surface on selection or hydration without moving the
  // user away from another page on every background session-list refresh.
  const lastSurfaceSession = useRef("");
  useEffect(() => {
    const thread = threads.find(row => row.id === activeThreadId);
    if (!thread || lastSurfaceSession.current === activeThreadId) return;
    lastSurfaceSession.current = activeThreadId;
    const env = environmentOf(thread, roomThreadIds);
    setEnvironment(env);
    const coding = env === "code";
    setCodeConversationOpen(coding);
    setMainPage(coding ? "code" : "chat");
    if (coding) setCodeProjectId(thread.projectId || "");
  }, [activeThreadId, threads, roomThreadIds]);
  // ── One assistant: the mode, the conversation list and the approval mode ──
  useEffect(() => {
    let alive = true;
    void loadAssistantMode(apiBase, fetchWithTimeout).then(mode => { if (alive) setAssistantMode(mode); });
    const refreshApprovalMode = async () => {
      let mode = "";
      try {
        const response = await fetchWithTimeout(`${apiBase}/lean/status`, undefined, 6000);
        if (response.ok) mode = String((await response.json()).approval_mode || "");
      } catch { /* An unavailable backend cannot describe the current policy. */ }
      if (alive) setApprovalMode(mode);
    };
    void refreshApprovalMode();
    const onFocus = () => {
      void refreshApprovalMode();
      void refreshThreads();
      void refreshRoster();
    };
    window.addEventListener("focus", onFocus);
    // Another look (the terminal, the Settings window) changed a setting: follow it now, not at the next restart.
    const stopWatching = watchSettings(apiBase, (saved) => {
      if (!alive) return;
      void loadAssistantMode(apiBase, fetchWithTimeout).then(mode => { if (alive) setAssistantMode(mode); });
      void refreshApprovalMode();
      if (saved.lean_approval_mode !== undefined) setApprovalMode(String(saved.lean_approval_mode));
      void refreshProviderInfo();
    });
    return () => { alive = false; stopWatching(); window.removeEventListener("focus", onFocus); };
  }, [apiBase]);
  const unifiedLayout = assistantMode === "unified" && overviewRows !== null;
  const [overviewTick, setOverviewTick] = useState(0);
  const overviewKey = `${overviewTick}:${threads.length}:${threads.map(t => t.id + t.name + t.messageCount).join("|").length}:${rooms.length}:${[...inFlightSessionIds].join(",")}:${activeProjectId}`;
  useEffect(() => {
    if (assistantMode !== "unified") return;
    let alive = true;
    const load = () => loadOverview(apiBase, fetchWithTimeout)
      .then(rows => { if (alive) setOverviewRows(rows?.filter(row => !deletedThreadIdsRef.current.has(row.thread_id)) ?? null); })
      .catch(() => { /* keep the last list; the next refresh tries again */ });
    const soon = window.setTimeout(load, 250);
    // A terminal or a routine may have changed something. While a chat is working, a question to you shows up sooner.
    const every = window.setInterval(load, inFlightSessionIds.size ? 4000 : 15000);
    return () => { alive = false; window.clearTimeout(soon); window.clearInterval(every); };
  }, [apiBase, assistantMode, overviewKey]);
  // Routines: the left bar says when one failed, and an agent's page lists its own.
  const [routines, setRoutines] = useState<RoutineRow[]>([]);
  useEffect(() => {
    if (assistantMode !== "unified") return;
    let alive = true;
    const load = () => leanClient.routines().then(rows => { if (alive) setRoutines(rows); }).catch(() => { /* keep the last list */ });
    void load();
    const every = window.setInterval(load, 60_000);
    return () => { alive = false; window.clearInterval(every); };
  }, [leanClient, assistantMode, mainPage]);
  // Answered on the board: Needs you follows at once.
  const boardWaits = openPosts.some(post => post.waits);
  useEffect(() => { setOverviewTick(tick => tick + 1); }, [boardWaits]);
  const failedCount = failedRoutines(routines);
  const conversationRows = useMemo(() => {
    if (!overviewRows) return [];
    // An empty conversation is a draft: it stays out unless it is the one open (as with /threads).
    const rows = overviewRows.filter(row => row.message_count > 0 || row.thread_id === activeThreadId);
    return visibleRows(rows, conversationScope, activeProjectId, "").map(row => ({
      id: row.thread_id,
      name: chatTitle(row),
      at: normalizeTimestampMs(row.last_active_at || row.created_at || Date.now()),
      projectId: row.project_id,
      status: row.status,
      detail: chatDetail(row, conversationWho(row)),
      agents: row.agents || [],
    }));
  }, [overviewRows, conversationScope, activeProjectId, activeThreadId]);
  const openRow = overviewRows?.find(row => row.thread_id === activeThreadId);
  /** One assistant, nothing said yet: the box says who answers and where, and Echo stands on it. A chat whose messages
      are still loading isn't new. */
  const newChat = emptyConversation && assistantMode === "unified" && mainPage === "chat" && Boolean(activeThreadId) && agents.length > 0
    && !(openRow ? openRow.message_count : threads.find(thread => thread.id === activeThreadId)?.messageCount);
  // The header, in the terminal footer's order: who answers here, the model, the project and its trust, approvals.
  const conversationIdentity = useMemo(() => {
    const direct = activeRoom?.kind === "direct" ? roomMembers[0] : undefined;
    const agent = direct?.name || (activeRoom?.kind === "group" ? activeRoom.name : "Echo");
    const model = direct?.model?.model_id || (activeRoom?.kind === "group" ? "" : String(providerInfo?.model || ""));
    const row = overviewRows?.find(item => item.thread_id === activeThreadId);
    const project = row?.project || (() => {
      const item = projects.find(entry => entry.id === activeProjectId) as (typeof projects[number] & { trust_state?: string }) | undefined;
      return item ? { name: item.name, trusted: item.trust_state === "trusted" } : null;
    })();
    return identityParts({ agent, model, project, approvalMode });
  }, [activeRoom, roomMembers, providerInfo?.model, overviewRows, activeThreadId, projects, activeProjectId, approvalMode]);
  // Remember the agent conversation you were in, so coming back to Agents opens it again.
  useEffect(() => {
    if (!activeThreadId || environment !== "agents") return;
    try { window.localStorage.setItem("echospeak.agents.last_thread", activeThreadId); } catch { /* per-viewer convenience */ }
  }, [activeThreadId, environment]);
  /** Room chat + side panel share (the shell minus the left sidebar). */
  const measurePanelRoom = useCallback(() => {
    const el = shellRef.current;
    const layoutWidth = el?.clientWidth || window.innerWidth;
    const scale = el ? el.getBoundingClientRect().width / (layoutWidth || 1) || 1 : 1;
    return { room: layoutWidth - sidebarWidthPx, scale };
  }, [sidebarWidthPx]);
  useEffect(() => {
    savePanelWidth(panelWidth);
  }, [panelWidth]);
  const activityItems = useMemo(() => {
    const live = lean.live ? lean.live.order.map((id) => lean.live!.messages[id]) : [];
    return collectActivity([...messages.map((m) => m.lean), ...live]);
  }, [messages, lean.live]);
  const replyId = useMemo(() => lastReplyId(messages.map((m) => m.lean)), [messages]);
  const seenToolRef = useRef<Set<string>>(new Set());
  const seenArtifactsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const live = lean.live;
    if (!live) return;
    for (const id of live.order) {
      for (const seg of live.messages[id]?.segments || []) {
        if (seg.kind === "tool" && !seenToolRef.current.has(seg.id)) {
          seenToolRef.current.add(seg.id);
          workbench.notice(); // tracked in Activity, with a dot on the panel's button; it never opens the panel
        }
        if (seg.kind !== "tool" || !seg.widgets) continue;
        for (const widget of seg.widgets as { type?: string; data?: { id?: string; version?: number } }[]) {
          if (widget?.type !== "artifact" || !widget.data?.id) continue;
          const key = `${widget.data.id}@${widget.data.version}`;
          if (seenArtifactsRef.current.has(key)) continue;
          seenArtifactsRef.current.add(key);
          const { id: savedId, version: savedVersion } = widget.data;
          setOpenArtifact((open) => artifactSaved(open, savedId, savedVersion));
        }
      }
    }
  }, [lean.live]); // eslint-disable-line react-hooks/exhaustive-deps
  const widgetEnv = useMemo<WidgetEnv>(
    () => ({ apiBase, openArtifact: (id, version) => { setOpenArtifact({ id, version }); }, openObservation: data => {
      if (data.session_id !== activeThreadIdRef.current) return;
      setOpenObservation(data); useWorkbench.getState().open("screen");
    }, openResearch: async url => {
      const session = activeThreadIdRef.current;
      if (!session) return false;
      const response = await fetch(`${apiBase}/sessions/${encodeURIComponent(session)}/research`);
      if (!response.ok) return false;
      const book = await response.json();
      const normalize = (value: string) => { const u = new URL(value); u.hash = ""; return u.href.replace(/\/$/, ""); };
      const source = book.sources?.find((item: any) => normalize(item.url) === normalize(url));
      if (!source || activeThreadIdRef.current !== session) return false;
      sessionStorage.setItem(`echospeak:research-source:${session}`, source.id);
      useWorkbench.getState().open("research");
      window.dispatchEvent(new CustomEvent("echospeak:research-source", { detail: { session, sourceId: source.id } }));
      return true;
    } }),
    [apiBase],
  );
  /** Open (or create) an agent's conversation: its contact in Agents. Echo has one too. */
  const openAgentChat = async (agent: LeanPersona): Promise<string> => {
    setEnvironment("agents");
    setMainPage("chat");
    let room = directRoom(rooms, agent.id);
    if (!room) {
      try {
        room = await leanClient.createRoom({ name: agent.name, agent_ids: [agent.id], kind: "direct" });
        await refreshRoster();
        await refreshThreads();
      } catch (error) {
        console.warn("Could not open a chat with", agent.name, error);
        return "";
      }
    }
    const opened = room;
    setThreads((prev) => (prev.some((t) => t.id === opened.thread_id) ? prev : [{ id: opened.thread_id, name: opened.name, at: Date.now(), environment: "agents" }, ...prev]));
    switchThread(opened.thread_id);
    return opened.thread_id;
  };
  /**
   * One assistant: choose who answers in the open chat, before anything is said there. Echo is the start.
   * The chat keeps its project and what is typed; the backend refuses once the chat has begun.
   */
  const chooseAgent = async (threadId: string, agentId: string) => {
    await leanClient.setThreadAgent(threadId, agentId);
    const place: Environment = agentId === "echo" ? "chat" : "agents";
    setThreads(items => items.map(item => item.id === threadId ? { ...item, environment: place } : item));
    if (activeThreadIdRef.current === threadId) setEnvironment(place);
    await refreshRoster();
  };
  /** A new chat with Echo, or with someone else. An empty chat that is already open is used again. */
  const startChat = async (agentId: string = "echo", projectId: string = ""): Promise<string> => {
    setCodeConversationOpen(false);
    setMainPage("chat");
    const open = threads.find(thread => thread.id === activeThreadId);
    const reuse = Boolean(open && emptyConversation && isEmptySessionDraft(open) && activeRoom?.kind !== "group"
      && threadEnvironment(open.id) !== "code" && (open.projectId || "") === projectId);
    const id = reuse ? open!.id : await createNewThread(projectId);
    if (!id) return "";
    const answers = reuse && activeRoom ? activeRoom.agent_ids[0] : "echo";
    try {
      if (answers !== agentId) await chooseAgent(id, agentId);
      else setEnvironment(agentId === "echo" ? "chat" : "agents");
    } catch (error) {
      window.alert(error instanceof Error ? error.message : "Could not start a chat with this agent.");
      return "";
    }
    window.setTimeout(() => textareaRef.current?.focus(), 0);
    return id;
  };
  unifiedLayoutRef.current = unifiedLayout;
  startChatRef.current = () => startChat();
  /** The project of the open chat; an empty id takes it out of its project. */
  const chooseProject = async (projectId: string) => {
    const id = activeThreadId;
    const response = await fetch(`${apiBase}/projects/${projectId ? `${encodeURIComponent(projectId)}/activate` : "deactivate"}?thread_id=${encodeURIComponent(id)}`, { method: "POST" });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not change the project.");
    setThreads(items => items.map(item => item.id === id ? { ...item, projectId } : item));
    if (activeThreadIdRef.current !== id) return;
    setActiveProjectId(projectId); setThreadState(data.thread_state || null);
  };
  /** Chat → Agents: the chosen reply becomes a draft in the agent's conversation. Nothing is sent until you send it. */
  const sendToAgent = async (message: Message, agentId: string) => {
    const agent = agents.find(item => item.id === agentId);
    if (!agent) return;
    const title = threads.find(thread => thread.id === activeThreadId)?.name || "Chat";
    const draft = handoffDraft(title, message.text);
    if (!(await (unifiedLayout ? startChat(agent.id) : openAgentChat(agent)))) return;
    setInput(draft);
    window.setTimeout(() => textareaRef.current?.focus(), 0);
  };
  /** Switch environments without losing your place in the others. */
  const switchEnvironment = (next: Environment) => {
    const current = activeThreadId ? threadEnvironment(activeThreadId) : null;
    setEnvironment(next);
    if (next === "code") { setCodeConversationOpen(current === "code"); setMainPage("code"); return; }
    if (next === "agents") {
      if (current === "agents") { setMainPage("chat"); return; }
      // Back where you left off: the last agent conversation, else the most recent one, else the start screen.
      let remembered = "";
      try { remembered = window.localStorage.getItem("echospeak.agents.last_thread") || ""; } catch { /* storage may be unavailable */ }
      const isAgents = (id: string) => Boolean(id) && !deletedThreadIdsRef.current.has(id) && (roomThreadIds.has(id) || threadEnvironment(id) === "agents") && threads.some(t => t.id === id);
      const recent = isAgents(remembered) ? remembered
        : threads.filter(t => isAgents(t.id)).sort((a, b) => (b.at || 0) - (a.at || 0))[0]?.id || "";
      if (recent) { setMainPage("chat"); switchThread(recent); return; }
      setMainPage("agents");
      return;
    }
    setMainPage("chat");
    if (current !== "chat") {
      const recent = threads.find(thread => environmentOf(thread, roomThreadIds) === "chat" && !isEmptySessionDraft(thread));
      if (recent) switchThread(recent.id);
      else void createNewThread();
    }
  };
  const openRoom = (room: LeanRoom) => {
    setEnvironment("agents");
    setMainPage("chat");
    setThreads((prev) => (prev.some((t) => t.id === room.thread_id) ? prev : [{ id: room.thread_id, name: room.name, at: Date.now(), environment: "agents" }, ...prev]));
    switchThread(room.thread_id);
  };
  /** Removes a project; its chats stay and become ordinary chats. The page you're on doesn't change. */
  const deleteProject = async (id: string) => {
    const response = await fetch(`${apiBase}/projects/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!response.ok) return;
    setThreads(items => items.map(item => item.projectId === id ? { ...item, projectId: "" } : item));
    if (activeProjectId === id) { setActiveProjectId(""); await refreshThreadState(activeThreadId); }
    // Nothing keeps pointing at the removed project (Code's picker, the open project page).
    if (codeProjectId === id) setCodeProjectId("");
    if (workspaceProjectId === id) setWorkspaceProjectId("");
    await refreshProjects();
  };

  const openArtifactFromPage = (item: ArtifactSummary) => {
    setMainPage("chat");
    if (item.session_id && item.session_id !== activeThreadId) switchThread(item.session_id);
    setOpenArtifact({ id: item.id, version: item.version });
  };

  return (
    <div
      className="echo-root"
      data-execution-profile={desktopMode ? desktopExecutionProfile(desktopSurface) : undefined}
      style={{
        width: "100%",
        height: "100%",
        maxHeight: "100dvh",
        background: colors.bg,
        color: colors.text,
        overflow: "hidden",
        position: "relative",
      }}
    >
      <FirstRunSetup apiBase={apiBase} autoShow={!desktopSettingsWindow} onReady={async () => {
        setMainPage("chat");
        setLeftTab("chat");
        if (!activeThreadIdRef.current && !await createNewThread("", "First chat")) throw new Error("Could not open your first chat. Try again.");
      }} />
      <style>{globalCss}</style>
      <style>{leanCss}</style>
      <style>{learningCss}</style>
      <style>{settingsCss}</style>
      <style>{chatPolishCss}</style>
      <style>{workspaceCss}</style>
      <style>{workbenchCss}</style>
      {agentEditor.open ? (
        <AgentEditor
          agent={agentEditor.agent}
          toolsets={toolsetIds.length ? toolsetIds : ["core", "research", "terminal", "vision", "memory", "skills", "desktop", "comms"]}
          onClose={() => setAgentEditor({ open: false, agent: null })}
          onSave={async (payload) => {
            if (agentEditor.agent) await leanClient.updateAgent(agentEditor.agent.id, payload);
            else await leanClient.createAgent(payload);
            await refreshRoster();
          }}
          onDelete={
            agentEditor.agent && !agentEditor.agent.builtin
              ? async () => {
                  await leanClient.deleteAgent(agentEditor.agent!.id);
                  await refreshRoster();
                }
              : undefined
          }
        />
      ) : null}
      {roomDialog.open ? (
        <RoomDialog
          room={roomDialog.room}
          agents={agents}
          defaultProvider={providerInfo?.provider}
          onClose={() => setRoomDialog({ open: false, room: null })}
          onSave={async (payload) => {
            if (roomDialog.room) {
              await leanClient.updateRoom(roomDialog.room.id, payload);
              await refreshRoster();
              return;
            }
            const room = await leanClient.createRoom({ ...payload, kind: "group" });
            await refreshRoster();
            setThreads((prev) => [{ id: room.thread_id, name: room.name, at: Date.now() }, ...prev.filter((t) => t.id !== room.thread_id)]);
            switchThread(room.thread_id);
          }}
        />
      ) : null}
      {!showSidebar && !studioOpen ? (
        <button
          className="icon-button"
          onClick={() => setShowSidebar(true)}
          title="Show sidebar"
          style={{ position: "fixed", left: 10, top: 10, zIndex: 100 }}
        >
          ☰
        </button>
      ) : null}
      <div
        ref={shellRef}
        className={
          "app-shell" +
          (studioOpen && !desktopMode ? " is-studio-covered" : "") +
          (desktopMode ? " desktop-single-workspace" : "") +
          (workbench.bottomOpen && !voiceConversationMode ? " has-bottom-terminal" : "") +
          (voiceConversationMode && mainPage === "chat" ? " is-voice-mode" : "")
        }
        style={{
          gridTemplateColumns: shellColumns,
          gridTemplateRows: workbench.bottomOpen && !voiceConversationMode ? `minmax(0, 1fr) ${workbench.bottomHeight}px` : undefined,
          "--wb-terminal-height": `${workbench.bottomHeight}px`,
        } as React.CSSProperties}
        aria-hidden={!desktopMode && studioOpen || undefined}
      >
        {showSidebar ? <ProjectSidebar
          desktop={desktopMode}
          hydrating={!initialHydrationComplete}
          collapsed={sidebarCollapsed || narrowLayout}
          projects={projects}
          sessions={unifiedLayout ? conversationRows : environment === "agents"
            // Groups, then conversations agents started (routine results, channels). Contacts are listed above.
            ? [...rooms.filter((room) => room.kind === "group").map((room) => ({ id: room.thread_id, name: room.name, at: Math.max(room.last_message_at || 0, room.updated_at || 0) * 1000 })),
               ...threads.filter((thread) => environmentOf(thread, roomThreadIds) === "agents" && !roomThreadIds.has(thread.id))]
            : threads.filter((thread) => environmentOf(thread, roomThreadIds) === "chat")}
          environment={environment}
          onEnvironment={unifiedLayout ? undefined : switchEnvironment}
          unified={unifiedLayout ? { scope: conversationScope, onScope: setConversationScope, projectId: activeProjectId } : undefined}
          codeQuery={codeQuery} onCodeQuery={setCodeQuery}
          codeTree={<CodeTree searchQuery={codeQuery} apiBase={apiBase} revision={codeTreeRevision + threads.filter(thread => thread.surface === "code").length} workingSessionIds={inFlightSessionIds}
            activeThreadId={mainPage === "code" && codeConversationOpen ? activeThreadId : ""}
            activeExternalId={mainPage === "code" && !codeConversationOpen ? codeOpen?.sessionId || "" : ""}
            onOpenNative={(session) => { setCodeProjectId(session.project_id); setThreads(previous => previous.some(thread => thread.id === session.thread_id) ? previous : [{ id: session.thread_id, name: session.title, at: normalizeTimestampMs(session.last_active_at), projectId: session.project_id, messageCount: session.message_count, surface: "code", agentRuntime: session.agent_runtime, environment: "code" }, ...previous]); switchThread(session.thread_id); setCodeConversationOpen(true); setMainPage("code"); }}
            onOpenExternal={(projectId, runtimeId, sessionId) => { setCodeProjectId(projectId); setCodeOpen({ runtimeId, sessionId, nonce: Date.now() }); setCodeConversationOpen(false); setMainPage("code"); }}
            onNewSession={(projectId) => { setCodeProjectId(projectId); setCodeOpen(null); setCodeConversationOpen(false); setMainPage("code"); }}
            onAddFolder={() => void attachFolder()} />}
          agents={agents.length ? {
            count: agents.length,
            onNew: () => setAgentEditor({ open: true, agent: null }),
            list: (
              <AgentRows
                agents={agents}
                rooms={rooms}
                activeThreadId={activeThreadId}
                onOpenAgent={(agent) => void openAgentChat(agent)}
                onEditAgent={(agent) => setAgentEditor({ open: true, agent })}
              />
            ),
          } : undefined}
          collapsedRoster={agents.length ? <CollapsedRoster agents={agents} onOpenAgent={(agent) => void openAgentChat(agent)} /> : undefined}
          page={mainPage}
          onPage={(page) => { if (page === "agents") setAgentPageId(""); if (page === "projects") setWorkspaceProjectId(""); if (page === "code") setCodeConversationOpen(false); if (page === "chat" && environment === "agents" && !roomThreadIds.has(activeThreadId) && threadEnvironment(activeThreadId) !== "agents") page = "agents"; setMainPage(page); }}
          pageWarnings={failedCount ? { routines: `${failedCount} failed` } : undefined}
          pageCounts={{ groups: rooms.filter((r) => r.kind === "group").length, projects: projects.filter((p) => !p.archived).length }}
          activeProjectId={activeProjectId}
          activeSessionId={activeThreadId}
          activeView="chat"
          onToggleCollapsed={() => setSidebarCollapsed(v => !v)}
          onNewSession={(projectId) => {
            if (unifiedLayout) {
              // One assistant: a new chat is with Echo until you choose someone else in it.
              void startChat("echo", projectId);
              return;
            }
            if (environment === "agents") { setAgentEditor({ open: true, agent: null }); return; }
            if (environment === "code") { setCodeOpen(null); setCodeConversationOpen(false); setMainPage("code"); return; }
            setMainPage("chat");
            void createNewThread(projectId);
          }}
          onAddFolder={() => void attachFolder()}
          onSelectSession={(id) => {
            // It waits for an answer on the board: show the board, not just the chat.
            if (overviewRows?.find((row) => row.thread_id === id)?.status === "needs_board") {
              if (id === activeThreadId) workbench.open("board");
              else useWorkbench.setState((state) => ({ tabOf: { ...state.tabOf, [id]: "board" }, rightOpen: true }));
            }
            const room = rooms.find((row) => row.thread_id === id);
            if (room) { openRoom(room); return; }
            // A search hit can be in any environment: go where it lives.
            const env = threadEnvironment(id);
            setEnvironment(env);
            setCodeConversationOpen(env === "code");
            setMainPage(env === "code" ? "code" : "chat");
            switchThread(id);
          }}
          onSearchChats={searchChats}
          onRenameSession={(id, title) => void renameThread(id, title)}
          onDeleteSession={(id) => void deleteThread(id)}
          workingSessionIds={inFlightSessionIds}
          onDeleteProject={(id) => void deleteProject(id)}
          onSettings={() => openSettingsAt()}
          footerExtra={<><div className="wb-sidebar-actions"><button aria-label="Pull requests" title="Pull requests" aria-pressed={rightOpen && workbench.active === "pull_requests"} onClick={() => workbench.open("pull_requests")}><WorkbenchIcon kind="pull_requests" /></button><button aria-label="Usage and limits" title="Usage and limits" aria-pressed={rightOpen && workbench.active === "usage"} onClick={() => workbench.open("usage")}><WorkbenchIcon kind="usage" /></button></div><StopEverythingButton apiBase={apiBase} /></>}
          settingsOpen={studioOpen}
          onView={() => {
            setLeftTab("chat");
            if (mediaRouteActive) navigate("/app");
          }}
        /> : null}
        {mediaWorkspaceOpen ? (
          <div className="visualizer-pane media-workspace-pane" data-testid="media-workspace-pane">
            <MediaLibraryView
              apiBase={apiBase}
              sessionId={activeThreadId}
              projectId={activeProjectId}
            />
          </div>
        ) : null}
        {desktopMode && studioOpen ? (
          <div
            className="desktop-studio-host"
            ref={setDesktopStudioHost}
            data-testid="desktop-studio-host"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) closeStudio();
            }}
          />
        ) : null}
        {rightOpen ? (
          <RightPanel
            workbench={{ tabs: <WorkbenchTabs homes={panelHomes} running={conversationVisible ? activityItems.filter(item => item.status === "running").length : 0}
              board={!conversationVisible || !board.board?.place ? null : board.board.on ? { open: openPosts.length, waits: openPosts.some(post => post.waits) } : "off"} />,
              content: <WorkbenchContent apiBase={apiBase} />, native: panelNative }}
            apiBase={apiBase}
            sessionId={activeThreadId}
            tab={(isNative(workbench.active) ? workbench.active : "activity") as RightTab}
            resourceOnly={!conversationVisible}
            onTab={workbench.select}
            onOpenArtifact={id => setOpenArtifact({ id })}
            artifact={openArtifact}
            observation={currentObservation}
            activity={activityItems}
            board={boardShown ? board : undefined}
            boardPeople={board.board?.shared ? agents : roomMembers}
            activityContext={{ live: lean.live, title: openRow ? chatTitle(openRow) : "", people: agents, onStop: stopActiveTurn,
              assistant: messages.reduce((name, message) => message.lean?.agent?.name || name, "Echo"),
              onChanged: () => { setOverviewTick(tick => tick + 1); void loadHistory(activeThreadId); },
              onOpenAddress: url => useWorkbench.getState().open("browser", { id: `browser:${url}`, path: url, title: "Preview" }) }}
            replyId={replyId}
            onEditArtifact={async (id, version, passage) => {
              if (mainPage === "projects" && workspaceProjectId) await createNewThread(workspaceProjectId);
              setMainPage("chat");
              setInput(`Read artifact ${id} at version ${version}, then revise it and save a new version. Preserve the original version.${passage ? `\nSelected passage:\n${passage}\n` : "\n"}Changes I'd like: `);
              window.setTimeout(() => textareaRef.current?.focus(), 0);
            }}
            width={dockedPanelWidth}
            onWidth={setPanelWidth}
            measureRoom={measurePanelRoom}
            overlay={rightOverlay}
            onClose={() => {
              useWorkbench.getState().closeRight();
              setOpenArtifact(null);
              setOpenObservation(null);
            }}
          />
        ) : null}
        {workbench.bottomOpen && !voiceConversationMode ? <TerminalDock apiBase={apiBase} /> : null}
        {!conversationVisible ? (
          <PageCloseContext.Provider value={closePage}>
          <div className="glow-panel es-page-host" data-testid="sidebar-page">
            {mainPage === "code" ? (
              <WidgetEnvProvider value={widgetEnv}>
                <EchoCodeWorkspace apiBase={apiBase} projects={projects} projectId={codeProjectId}
                  openRequest={codeOpen} onSessionsChanged={() => setCodeTreeRevision(value => value + 1)}
                  nativeInfo={providerInfo} nativeLocked={lmStudioOnly} onConfigureProviders={() => openSettingsAt("models")}
                  nativeEffort={reasoningEffort} onNativeEffort={(value) => setReasoningEffort(value as ReasoningEffort)}
                  onProject={setCodeProjectId} onAddFolder={() => void attachFolder()}
                  onSession={(session, draft) => {
                    setThreads(previous => [{ id: session.thread_id, name: session.title,
                      at: normalizeTimestampMs(session.last_active_at), projectId: session.project_id,
                      messageCount: session.message_count, surface: session.surface, agentRuntime: session.agent_runtime },
                    ...previous.filter(thread => thread.id !== session.thread_id)]);
                    switchThread(session.thread_id);
                    activeProjectIdRef.current = session.project_id;
                    setActiveProjectId(session.project_id);
                    if (draft) setInput(draft);
                    setCodeConversationOpen(true); setMainPage("code");
                  }} />
              </WidgetEnvProvider>
            ) : mainPage === "agents" && unifiedLayout ? (
              <AgentsPage apiBase={apiBase} agents={agents} rooms={rooms} chats={overviewRows || []} routines={routines}
                agentId={agentPageId} onAgent={setAgentPageId}
                onNewChat={(agent) => void startChat(agent.id)}
                onOpenChat={(id) => { setEnvironment(threadEnvironment(id)); setMainPage("chat"); switchThread(id); }}
                onOpenGroup={openRoom}
                onEdit={(agent) => setAgentEditor({ open: true, agent })}
                onNewAgent={() => setAgentEditor({ open: true, agent: null })}
                onRoutines={() => setMainPage("routines")} />
            ) : mainPage === "agents" ? (
              <AgentsHome agents={agents} rooms={rooms}
                onOpenAgent={(agent) => void openAgentChat(agent)}
                onEditAgent={(agent) => setAgentEditor({ open: true, agent })}
                onNewAgent={() => setAgentEditor({ open: true, agent: null })}
                onOpenRoom={openRoom}
                onNewGroup={() => setRoomDialog({ open: true, room: null })} />
            ) : mainPage === "groups" ? (
              <GroupChatsPage
                agents={agents}
                rooms={rooms}
                activeThreadId={activeThreadId}
                onOpen={openRoom}
                onNew={() => setRoomDialog({ open: true, room: null })}
                onDelete={room => void deleteThread(room.thread_id)}
              />
            ) : mainPage === "projects" ? (
              workspaceProjectId ? <ProjectWorkspace key={workspaceProjectId} apiBase={apiBase} projectId={workspaceProjectId}
                onBack={() => setWorkspaceProjectId("")}
                onNewChat={() => { setMainPage("chat"); void createNewThread(workspaceProjectId); }}
                onChat={id => { setMainPage("chat"); switchThread(id); }}
                onArtifact={id => { setOpenArtifact({ id }); }}
                onCreations={() => setMainPage("creations")}
                onRoutines={() => setMainPage("routines")}
              /> :
              <ProjectsPage
                onUpdate={async (project, value) => {
                  const response = await fetch(`${apiBase}/projects/${encodeURIComponent(project.id)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
                  const result = await response.json();
                  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : `Could not update project (${response.status})`);
                  setProjects(previous => previous.map(row => row.id === result.id ? result : row));
                }}
                projects={projects}
                activeProjectId={activeProjectId}
                chatCounts={threads.reduce<Record<string, number>>((acc, t) => {
                  if (t.projectId) acc[t.projectId] = (acc[t.projectId] || 0) + 1;
                  return acc;
                }, {})}
                onAdd={() => void attachFolder()}
                onNewChat={(project) => {
                  setMainPage("chat");
                  void createNewThread(project.id);
                }}
                onDelete={(project) => void deleteProject(project.id)}
                onOpen={(project) => {
                  setWorkspaceProjectId(project.id);
                }}
              />
            ) : mainPage === "creations" ? (
              <CreationsPage apiBase={apiBase} sessionId={activeThreadId} onChat={id => { setMainPage("chat"); switchThread(id); }} onEdit={asset => { setMainPage("chat"); switchThread(asset.session_id); setInput(`Edit this image using input_asset_ids ["${asset.id}"]. Keep the composition and change the lighting to soft morning light.`); }} />
            ) : mainPage === "artifacts" ? (
              <ArtifactsPage apiBase={apiBase} onOpen={openArtifactFromPage} />
            ) : (
              <RoutinesPage apiBase={apiBase} agents={agents} />
            )}
          </div>
          </PageCloseContext.Provider>
        ) : null}
        <div
          className={`glow-panel${emptyConversation ? " is-empty-conversation" : ""}${desktopContextualWorkspace ? " desktop-contextual-workspace" : desktopMode ? " desktop-chat-workspace" : ""}`}
          data-page-hidden={!conversationVisible ? "true" : undefined}
        >
          <div className="panel-header">
            <div className="title">
              <img src="/logo.png" alt="" style={{ width: 15, height: 15 }} />
              <span>{activeWorkspaceLabel}</span>
              {activeProjectId && leftTab === "chat" && threadState?.mode === "coding" && (
                <span style={{ fontSize: 10, padding: "2px 8px", borderRadius: 6, background: "linear-gradient(135deg, rgba(34,197,94,0.15), rgba(34,197,94,0.05))", border: "1px solid rgba(34,197,94,0.25)", color: "var(--es-ok)", fontWeight: 600, marginLeft: 8 }}>
                  📁 {projects.find(p => p.id === activeProjectId)?.name || "Project Active"}
                </span>
              )}
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <button
                type="button"
                className="icon-button"
                onClick={() => {
                  if (studioOpen) {
                    closeStudio();
                    return;
                  }
                  setLeftTab("overview");
                  if (desktopMode && !desktopSettingsWindow) {
                    void openDesktopSettingsWindow().catch(() => setDesktopSettingsOpen(true));
                  } else if (desktopMode) {
                    setDesktopSettingsOpen(true);
                  }
                }}
                title={studioOpen ? "Close Settings" : "Open Settings"}
                style={{
                  display: "none",
                  height: 32,
                  padding: "0 12px",
                  fontSize: 12,
                  fontWeight: 700,
                  color: "var(--es-text-strong)",
                  background: studioOpen ? "rgba(140,180,255,0.16)" : "transparent",
                  border: `1px solid ${studioOpen ? "rgba(140,180,255,0.38)" : colors.line}`,
                }}
              >
                Settings
              </button>
              <div
                className={`switcher-dot ${backendOnline ? "online" : "offline"}`}
                title={backendOnline ? "Connected" : "Disconnected"}
              />
              <button
                type="button"
                className="icon-button"
                onClick={() => setSpeechEnabled(!speechEnabled)}
                title={speechEnabled ? "Mute Speech" : "Unmute Speech"}
                style={{
                  display: "none",
                  color: "var(--es-text-strong)",
                  background: speechEnabled ? "#222" : "transparent",
                  border: `1px solid ${colors.line}`,
                }}
              >
                {speechEnabled ? (
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"></path></svg>
                ) : (
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><line x1="23" y1="9" x2="17" y2="15"></line><line x1="17" y1="9" x2="23" y2="15"></line></svg>
                )}
              </button>

            </div>
          </div>
          <div className="panel-body">
            <div
              className="research-panel"
              onMouseMove={(event) => {
                const box = event.currentTarget.getBoundingClientRect();
                const near = event.clientX > box.right - 260 && event.clientY < box.top + 80;
                if (near !== rpPeek) setRpPeek(near);
              }}
              onMouseLeave={() => setRpPeek(false)}
            >
              {/* Chat Tab */}
                <>
                  <WidgetEnvProvider value={widgetEnv}>
                  <PausedNotice apiBase={apiBase} />
                  <SystemCheckNotice apiBase={apiBase} onOpen={() => openSettingsAt("system")} />
                  <ChatThread
                    contextBar={<div className={`ec-conversation-bar${unifiedLayout ? " is-unified" : ""}`}>{unifiedLayout ? <><strong className="workspace-breadcrumb">{openRow ? chatTitle(openRow) : chatTitle({ title: threads.find(thread => thread.id === activeThreadId)?.name || "", kind: "echo", agents: [] })}</strong><span className="es-identity" aria-label="Who is answering, the model, the project and the approval mode">{conversationIdentity.map(part => <span key={part.key} className={`es-identity-${part.key}`} title={part.hint}>{part.text}</span>)}</span></> : <strong className="workspace-breadcrumb"><span>{mainPage === "code" ? "Code · Echo native" : environment === "agents" ? "Agents" : "Chat"}</span><i aria-hidden>/</i>{threads.find(thread => thread.id === activeThreadId)?.name || "New chat"}</strong>}<div className="workspace-header-actions">{mainPage === "code" ? <button className="es-btn es-btn-quiet es-btn-sm" onClick={() => setCodeConversationOpen(false)}>Workspace</button> : null}{environment === "agents" && activeRoom?.kind === "direct" && roomMembers[0] ? <button className="es-btn es-btn-quiet es-btn-sm" onClick={() => setAgentEditor({ open: true, agent: roomMembers[0] })}>{roomMembers[0].name}'s profile</button> : null}{!voiceConversationMode && activeThreadId ? (
                    <button
                      type="button"
                      className="rp-toggle workspace-research-button"
                      aria-label={workbench.unseen && !rightOpen ? "Activity, something new" : "Activity"}
                      aria-pressed={rightOpen}
                      onClick={() => workbench.toggleActivity()}
                      title={rightOpen ? "Close the side panel" : "See what is happening in this chat"}
                    >
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M4 12h3l2-6 4 12 2-6h5" /></svg>
                      <span>Activity</span>
                      {workbench.unseen && !rightOpen ? <i className="wb-new" aria-hidden /> : null}
                    </button>
                  ) : null}</div></div>}
                    activeThreadId={activeThreadId} streaming={streaming} scrollRef={attachChatScroll}
                    showJumpToLatest={showJumpToLatest} onJumpToLatest={jumpToLatest}
                    onScroll={onChatScroll} onWheel={onChatWheel} onKeyDown={onChatKeyDown}
                    onTouchStart={onChatTouchStart} onTouchEnd={onChatTouchEnd}
                    activeRoom={activeRoom} agents={agents}
                    onEditRoom={(room) => setRoomDialog({ open: true, room })}
                    timeline={timeline} live={lean.live} providerInfo={providerInfo}
                    onQuickReply={(text) => void sendText(text)}
                    onLeanApproval={decideLeanApproval}
                    waiting={<WaitingCards apiBase={apiBase} sessionId={activeThreadId} streaming={streaming} status={openRow?.status} agents={agents}
                      onChanged={session => { setOverviewTick(tick => tick + 1); if (session === activeThreadIdRef.current) void loadHistory(session); }} />}
                    actions={{ ...(environment === "chat" && mainPage === "chat" ? { agentTargets: agents.map(agent => ({ id: agent.id, name: agent.name })), onSendToAgent: (message: Message, agentId: string) => void sendToAgent(message, agentId) } : {}), onRevise: reviseMessage, onRead: readMessage, onFeedback: (message, value, note) => leanClient.feedback(message.executionId || "", value, note || "", message.lean?.agent?.id || ""), readingId: speaking ? readingId : "", actionBusy: messageActionBusy }}
                    voiceStage={voiceConversationMode ? <VoiceStage apiBase={apiBase} phase={voicePhase} notice={voiceNotice} listening={listening} speaking={speaking} streaming={streaming} native={nativeLiveVoice} level={voiceInputLevel} tool={activityItems.find(item => item.status === "running")?.label || ""} online={Boolean(backendOnline)} onListen={() => { if (streaming) stopActiveTurn(); void start(); }} onPause={pauseVoice} onEnd={toggleVoiceMode} onSettings={openVoiceSettings} /> : undefined}
                  />
                  </WidgetEnvProvider>
                  {newChat ? <WinterScene /> : null}
                  {!voiceConversationMode || mainPage !== "chat" ? <div className="input-bar">
                    {emptyConversation && newChat ? <div className="conversation-welcome has-echo">
                      <WelcomeTitle text={`What should ${activeRoom?.kind === "group" ? "the team" : roomMembers[0]?.name || "Echo"} do?`} onTyped={setTitleTyped} />
                      <WelcomeTypewriter agents={Boolean(activeRoom)} waiting={!titleTyped} />
                    </div> : emptyConversation ? <div className="conversation-welcome"><h1>{mainPage === "code" ? "What should we build" : environment === "agents" && activeRoom ? (activeRoom.kind === "direct" && roomMembers[0] ? `What should ${roomMembers[0].name} work on` : "What should the team work on") : "What can I help you with"}{mainPage === "code" && activeProjectId ? <> in <span>{projects.find(project => project.id === activeProjectId)?.name || "this project"}</span></> : null}?</h1><WelcomeTypewriter coding={mainPage === "code"} agents={environment === "agents"} /></div> : null}
                    <TaskStrip live={lean.live} streaming={streaming} threadId={activeThreadId} apiBase={apiBase} />
                    <LiveStatusPill live={streaming ? lean.live : null} onStop={stopActiveTurn} />
                    {/* One card: session strip, the text box, then tools · context · send */}
                    <ComposerInput
                      start={newChat ? <NewChatBar agents={agents} room={activeRoom}
                        onAgent={(id) => chooseAgent(activeThreadId, id)} onSeveral={() => setRoomDialog({ open: true, room: null })} /> : undefined}
                      mascot={newChat && !followUps.items.length && !followUps.unsent.length && !followUps.notice ? <ComposerEcho text={input} /> : undefined}
                      coding={mainPage === "code"}
                      activeThreadId={activeThreadId} providerError={providerError || settingError}
                      folderPathFromDrop={folderPathFromDrop} attachFolder={attachFolder}
                      textareaRef={textareaRef} input={input} onInput={updateComposerInput}
                      onSend={() => void (streaming ? queueFromComposer() : sendText())}
                      busy={streaming} onSteer={() => void steerFromComposer()}
                      queue={<FollowUpQueue items={followUps.items} paused={followUps.paused} notice={followUps.notice} busy={streaming}
                        unsent={followUps.unsent} chatName={(id) => threads.find((thread) => thread.id === id)?.name || "another chat"}
                        onRequeue={(row) => void requeueUnsent(row).catch(() => undefined)} onDropUnsent={followUps.dropUnsent}
                        onEdit={(id, message) => void followUps.edit(id, message)} onRemove={(id) => void followUps.remove(id)}
                        onResume={() => void runNextQueued()} />}
                      activeRoom={activeRoom} roomMembers={roomMembers} mention={mention} setMention={setMention}
                      messages={messages} providerInfo={providerInfo}
                      toolbar={
                        <ComposerToolbar apiBase={apiBase}
                          onPermissions={() => openSettingsAt("permissions")}
                          project={<ProjectChip projects={projects} projectId={activeProjectId} disabled={!activeThreadId}
                            folder={String(threadState?.workspace_root || threadState?.project_path || "")}
                            onProject={chooseProject} onFolder={() => attachFolder()} />}
                          onProviderSettings={() => openSettingsAt("models")}
                          listening={listening} voicePhase={voicePhase} voiceNotice={voiceNotice}
                          voiceInputLevel={voiceInputLevel} startMic={() => void start()} stopMic={() => void stop()}
                          monitoring={monitoring} toggleMonitor={toggleMonitor}
                          speechEnabled={speechEnabled} setSpeechEnabled={setSpeechEnabled}
                          providerDraft={providerDraft} pickModel={pickModel}
                          setProviderModels={setProviderModels} switchingProvider={switchingProvider}
                          lmStudioOnly={lmStudioOnly} providerInfo={providerInfo}
                          modelPickerValue={modelPickerValue} modelPickerOptions={modelPickerOptions}
                          showModelPicker={showModelPicker} modelsLoading={modelsLoading} reasoningEffort={reasoningEffort}
                          setReasoningEffort={setReasoningEffort} thinkingEnabled={thinkingEnabled}
                          setThinkingEnabled={setThinkingEnabled} voiceReadAloud={voiceReadAloud}
                          toggleReadAloud={toggleReadAloud} voiceConversationMode={voiceConversationMode}
                          toggleVoiceMode={toggleVoiceMode} wakeWordEnabled={wakeWordEnabled} toggleWakeWord={toggleWakeWord}
                        />
                      }
                    />
                    {newChat && !activeRoom && !input ? <StarterJobs apiBase={apiBase} onPick={text => { setInput(text); textareaRef.current?.focus(); }} /> : null}
                  </div> : null}
                </>

              {studioOpen && (!desktopMode || desktopStudioHost) && createPortal(
                <SettingsPanel
                  apiBase={apiBase}
                  fullscreen={Boolean(desktopMode && desktopSettingsWindow)}
                  agents={agents}
                  onClose={closeStudio}
                  onEditAgent={(agent) => setAgentEditor({ open: true, agent })}
                  sessionId={activeThreadId}
                  projectId={activeProjectId}
                />,
                desktopMode ? desktopStudioHost! : document.body
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
