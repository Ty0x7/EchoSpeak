import { create } from "zustand";

/** The tabs of a chat. The first three are always there; "board" only where there is one (widgets/Board.tsx). */
export const HOME_TABS = ["activity", "research", "results", "board"] as const;
export type HomeTab = typeof HOME_TABS[number];
/** Behind the +: the owner's own tools. "usage" opens from the left bar, "file" from Files. */
export type ToolKind = "browser" | "terminal" | "files" | "diff" | "pull_requests" | "usage" | "file";
/** What a chat made or captured, shown large inside Results. */
export type ResultKind = "artifact" | "screen";
export type SurfaceKind = HomeTab | ToolKind | ResultKind;
export type Surface = { id: string; kind: SurfaceKind; title: string; path?: string; terminalId?: string };
export type WorkbenchContext = { project_id: string; external_session_id: string };
/** The open conversation, for Workspace details: its id and how much of the model's context it uses. */
export type ConversationMeter = { session_id: string; used: number; window: number; model: string };
export const surfaceTitle: Record<SurfaceKind, string> = { files: "Files", file: "File", diff: "Changes", terminal: "Terminal", browser: "Browser", pull_requests: "Pull requests", usage: "Usage & limits", research: "Sources", activity: "Activity", results: "Results", board: "Board", artifact: "Result", screen: "Picture of your screen" };
export const isHome = (id: string): id is HomeTab => (HOME_TABS as readonly string[]).includes(id);
/** Shown by the app itself, not by a tool tab. */
export const isNative = (id: string) => isHome(id) || id === "artifact" || id === "screen";
/** The fixed tab something belongs to; "" for a tool. */
export const homeOf = (id: string): HomeTab | "" => id === "artifact" || id === "screen" ? "results" : isHome(id) ? id : "";
export const contextKey = (context: WorkbenchContext) => `${context.project_id}:${context.external_session_id}`;

type State = {
  /** ``tabs`` holds the opened tools; the three fixed tabs are not in it. ``active`` is a fixed tab, a result or a tool's id. */
  context: WorkbenchContext; tabs: Surface[]; active: string; home: HomeTab; tabOf: Record<string, HomeTab>; rightOpen: boolean; bottomOpen: boolean;
  detailsOpen: boolean; bottomHeight: number; terminalIds: Record<string, string[]>; terminalLabels: Record<string, string>; revision: number;
  setContext(context: WorkbenchContext): void; open(kind: SurfaceKind, props?: Partial<Surface>): void;
  select(id: string): void; close(id: string): void; toggleRight(): void; toggleBottom(): void;
  /** The Activity button: open on Activity (or on the result that is waiting), or close. */
  toggleActivity(): void;
  toggleDetails(): void; setBottomHeight(value: number): void; refresh(): void;
  addTerminal(id: string, context?: WorkbenchContext, label?: string): void; removeTerminal(id: string, context?: WorkbenchContext): void;
  meter: ConversationMeter; setMeter(meter: ConversationMeter): void;
  /** Conversations where the owner closed the side panel: nothing opens it there but the owner. */
  closedIn: string[];
  /** Something new that was not looked at: a dot on the button, or on Results while the panel is open. */
  unseen: boolean;
  /** This chat already showed a result by itself. The next ones only get the dot. */
  presented: boolean;
  /** Show a surface nobody clicked for (a new artifact). Opens the panel unless the owner closed it in this conversation. */
  present(kind: SurfaceKind): void;
  /** Note new activity without opening anything. */
  notice(): void;
  /** The owner closed the panel. */
  closeRight(): void;
};

function height(): number {
  try { return Math.max(150, Math.min(600, Number(localStorage.getItem("echospeak.workbench.height")) || 260)); }
  catch { return 260; }
}

const TAB_KEY = "echospeak.panel.tab.v1";
function savedTabs(): Record<string, HomeTab> {
  try { return Object.fromEntries(Object.entries(JSON.parse(localStorage.getItem(TAB_KEY) || "{}")).filter(([, tab]) => isHome(String(tab)))) as Record<string, HomeTab>; }
  catch { return {}; }
}
/** Remember the fixed tab of this chat, for the newest 100 chats. */
function remember(state: State, home: HomeTab): Partial<State> {
  const id = state.meter.session_id;
  if (!id || state.tabOf[id] === home) return { home };
  const { [id]: _, ...rest } = state.tabOf;
  const tabOf = Object.fromEntries([...Object.entries(rest).slice(-99), [id, home]]) as Record<string, HomeTab>;
  try { localStorage.setItem(TAB_KEY, JSON.stringify(tabOf)); } catch { /* optional persistence */ }
  return { home, tabOf };
}
const show = (state: State, id: string): Partial<State> => { const home = homeOf(id); return { active: id, ...(home ? remember(state, home) : {}) }; };

/** The owner opened the panel: this conversation may present things again. */
const opened = (state: State, id = state.active) => ({ rightOpen: true, unseen: state.rightOpen && state.unseen && homeOf(id) !== "results", closedIn: state.closedIn.filter(id => id !== state.meter.session_id) });

export const useWorkbench = create<State>((set, get) => ({
  context: { project_id: "", external_session_id: "" }, tabs: [], active: "activity", home: "activity", tabOf: savedTabs(), rightOpen: false,
  bottomOpen: false, detailsOpen: false, bottomHeight: height(), terminalIds: {}, terminalLabels: {}, revision: 0,
  meter: { session_id: "", used: 0, window: 0, model: "" }, closedIn: [], unseen: false, presented: false,
  setMeter(meter) {
    const current = get().meter;
    if (current.session_id !== meter.session_id) {
      // Every chat keeps its own fixed tab. A tool the owner has open stays in front.
      const home = get().tabOf[meter.session_id] || "activity";
      set(state => ({ unseen: false, presented: false, home, active: isNative(state.active) ? home : state.active }));
    }
    if (current.session_id === meter.session_id && current.used === meter.used && current.window === meter.window && current.model === meter.model) return;
    set({ meter });
  },
  setContext(context) {
    if (contextKey(context) === contextKey(get().context)) return;
    // Resource tabs cannot silently follow a different repository or agent.
    set(state => ({ context, tabs: [], active: isNative(state.active) ? state.active : state.home, detailsOpen: false, revision: state.revision + 1 }));
  },
  open(kind, props = {}) {
    if (isNative(kind)) { set(state => ({ ...show(state, kind), ...opened(state, kind), presented: state.presented || kind === "artifact" })); return; }
    const id = props.id || (props.path ? `${kind}:${props.path}` : kind);
    const tab = { id, kind, title: props.title || surfaceTitle[kind], ...props };
    set(state => ({ tabs: state.tabs.some(item => item.id === id) ? state.tabs : [...state.tabs, tab], active: id, ...opened(state, id) }));
  },
  present(kind) {
    const { active, rightOpen, closedIn, meter, presented } = get();
    if (rightOpen && (presented || !isNative(active))) {
      // A new version, or the owner is using a tool: what is on screen stays. The result waits under Results, with a dot.
      if (active !== kind) set({ unseen: true });
      return;
    }
    if (rightOpen || !closedIn.includes(meter.session_id)) { get().open(kind); return; }
    // Closed by the owner: it waits behind the button.
    set(state => ({ ...show(state, kind), unseen: true, presented: true }));
  },
  notice: () => { if (!get().rightOpen && !get().unseen) set({ unseen: true }); },
  closeRight: () => set(state => ({ rightOpen: false, closedIn: [...state.closedIn.filter(id => id !== state.meter.session_id), state.meter.session_id] })),
  select: id => set(state => ({ ...show(state, id), ...opened(state, id) })),
  close(id) {
    set(state => {
      const tabs = state.tabs.filter(tab => tab.id !== id);
      return { tabs, active: state.active === id ? tabs[tabs.length - 1]?.id || state.home : state.active };
    });
  },
  toggleRight() {
    if (get().rightOpen) get().closeRight();
    else set(state => opened(state));
  },
  toggleActivity() {
    const { rightOpen, unseen, active } = get();
    if (rightOpen) get().closeRight();
    else get().open(unseen && homeOf(active) === "results" ? active as SurfaceKind : "activity");
  },
  toggleBottom: () => set(state => ({ bottomOpen: !state.bottomOpen })),
  toggleDetails: () => set(state => ({ detailsOpen: !state.detailsOpen })),
  setBottomHeight(value) {
    const bottomHeight = Math.round(Math.max(150, Math.min(innerHeight * .65, value)));
    set({ bottomHeight });
    try { localStorage.setItem("echospeak.workbench.height", String(bottomHeight)); } catch { /* optional persistence */ }
  },
  refresh: () => set(state => ({ revision: state.revision + 1 })),
  addTerminal(id, context, label) {
    const key = contextKey(context || get().context);
    set(state => ({
      terminalIds: { ...state.terminalIds, [key]: [...(state.terminalIds[key] || []), id] },
      terminalLabels: label ? { ...state.terminalLabels, [id]: label } : state.terminalLabels,
    }));
  },
  removeTerminal(id, context) {
    const key = contextKey(context || get().context);
    set(state => {
      const terminalLabels = { ...state.terminalLabels };
      delete terminalLabels[id];
      return { terminalIds: { ...state.terminalIds, [key]: (state.terminalIds[key] || []).filter(item => item !== id) }, terminalLabels };
    });
  },
}));

export function workbenchUrl(apiBase: string, context: WorkbenchContext, resource: string, extra: Record<string, string> = {}) {
  const query = new URLSearchParams({ external_session_id: context.external_session_id, ...extra });
  return `${apiBase}/workbench/${encodeURIComponent(context.project_id)}/${resource}?${query}`;
}

/** Only sandboxed loopback previews are embedded; backend and credential URLs are refused. */
export function previewUrl(value: string, apiBase: string): string | null {
  try {
    const url = new URL(value);
    const backend = new URL(apiBase, typeof location === "undefined" ? "http://127.0.0.1" : location.href);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    if (!["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) return null;
    if ((url.port || (url.protocol === "https:" ? "443" : "80")) === (backend.port || (backend.protocol === "https:" ? "443" : "80"))) return null;
    return url.href;
  } catch { return null; }
}
