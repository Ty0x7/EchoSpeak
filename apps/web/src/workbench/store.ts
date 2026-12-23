import { create } from "zustand";

export type SurfaceKind = "surfaces" | "files" | "file" | "diff" | "terminal" | "browser" | "pull_requests" | "linked_prs" | "device" | "usage" | "research" | "activity" | "artifact" | "screen";
export type Surface = { id: string; kind: SurfaceKind; title: string; path?: string; terminalId?: string };
export type WorkbenchContext = { project_id: string; external_session_id: string };
/** The open conversation, for Workspace details: its id and how much of the model's context it uses. */
export type ConversationMeter = { session_id: string; used: number; window: number; model: string };
export const surfaceTitle: Record<SurfaceKind, string> = { surfaces: "Open a surface", files: "Files", file: "File", diff: "Changes", terminal: "Terminal", browser: "Browser", pull_requests: "Pull requests", linked_prs: "Linked pull requests", device: "Device", usage: "Usage", research: "Research", activity: "Activity", artifact: "Artifact", screen: "Screen" };
export const contextKey = (context: WorkbenchContext) => `${context.project_id}:${context.external_session_id}`;

type State = {
  context: WorkbenchContext; tabs: Surface[]; active: string; rightOpen: boolean; bottomOpen: boolean;
  detailsOpen: boolean; bottomHeight: number; terminalIds: Record<string, string[]>; terminalLabels: Record<string, string>; revision: number;
  setContext(context: WorkbenchContext): void; open(kind: SurfaceKind, props?: Partial<Surface>): void;
  select(id: string): void; close(id: string): void; toggleRight(): void; toggleBottom(): void;
  toggleDetails(): void; setBottomHeight(value: number): void; refresh(): void;
  addTerminal(id: string, context?: WorkbenchContext, label?: string): void; removeTerminal(id: string, context?: WorkbenchContext): void;
  meter: ConversationMeter; setMeter(meter: ConversationMeter): void;
  /** Conversations where the owner closed the side panel: nothing opens it there but the owner. */
  closedIn: string[];
  /** Something happened while the panel was closed: a dot on its button, never a panel that opens itself. */
  unseen: boolean;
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

/** The owner opened the panel: this conversation may present things again. */
const opened = (state: State) => ({ rightOpen: true, unseen: false, closedIn: state.closedIn.filter(id => id !== state.meter.session_id) });

export const useWorkbench = create<State>((set, get) => ({
  context: { project_id: "", external_session_id: "" }, tabs: [], active: "", rightOpen: false,
  bottomOpen: false, detailsOpen: false, bottomHeight: height(), terminalIds: {}, terminalLabels: {}, revision: 0,
  meter: { session_id: "", used: 0, window: 0, model: "" }, closedIn: [], unseen: false,
  setMeter(meter) {
    const current = get().meter;
    if (current.session_id !== meter.session_id) set({ unseen: false });
    if (current.session_id === meter.session_id && current.used === meter.used && current.window === meter.window && current.model === meter.model) return;
    set({ meter });
  },
  setContext(context) {
    if (contextKey(context) === contextKey(get().context)) return;
    // Resource tabs cannot silently follow a different repository or agent.
    set({ context, tabs: [], active: "", detailsOpen: false, revision: get().revision + 1 });
  },
  open(kind, props = {}) {
    const id = props.id || (props.path ? `${kind}:${props.path}` : kind);
    const tab = { id, kind, title: props.title || surfaceTitle[kind], ...props };
    set(state => { const tabs = state.tabs.filter(item => kind === "surfaces" || item.kind !== "surfaces"); return { tabs: tabs.some(item => item.id === id) ? tabs : [...tabs, tab], active: id, ...opened(state) }; });
  },
  present(kind) {
    const { tabs, rightOpen, closedIn, meter } = get();
    const known = tabs.some(item => item.id === kind);
    if (rightOpen && known) return; // already there: a new version never takes the owner off the tab they are reading
    if (rightOpen || !closedIn.includes(meter.session_id)) { get().open(kind); return; }
    // Closed by the owner: the surface waits behind the button.
    set({ tabs: known ? tabs : [...tabs.filter(item => item.kind !== "surfaces"), { id: kind, kind, title: surfaceTitle[kind] }], active: kind, unseen: true });
  },
  notice: () => { if (!get().rightOpen && !get().unseen) set({ unseen: true }); },
  closeRight: () => set(state => ({ rightOpen: false, closedIn: [...state.closedIn.filter(id => id !== state.meter.session_id), state.meter.session_id] })),
  select: active => set(state => ({ active, ...opened(state) })),
  close(id) {
    set(state => {
      const tabs = state.tabs.filter(tab => tab.id !== id);
      return { tabs, active: state.active === id ? tabs[tabs.length - 1]?.id || "" : state.active };
    });
  },
  toggleRight() {
    if (get().rightOpen) get().closeRight();
    else if (!get().tabs.length) get().open("surfaces");
    else set(opened);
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
