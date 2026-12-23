import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import {
  fitLayout,
  loadStackLayout,
  pairShare,
  resetLayout,
  resizePair,
  saveStackLayout,
  sectionFractions,
  toggleSection,
  type SectionKey,
  type StackLayout,
} from "./sidebarSections";
import { SplitHandle, type SplitGeometry } from "./SplitHandle";
import { useDesktopUpdate } from "../dashboard/useDesktopUpdate";
import "./sidebar.css";
import { ENVIRONMENTS, ENVIRONMENT_PAGES, NEW_LABEL, type Environment } from "../app/environments";
import type { Scope } from "../app/sessionOverview";
import { ChatFaces, ChatList } from "./ChatList";

type Project = { id: string; name: string; workspace_root?: string; archived?: boolean; git_metadata?: Record<string, any> };
/** A conversation row. The overview's extra facts (who answers, state) are shown when present. */
type Session = { id: string; name: string; at: number; projectId?: string; status?: string; detail?: string; agents?: { id: string; name: string }[] };
export type ChatSearchHit = { session_id: string; title: string; snippet: string; role: string; agent: string; created_at: number; matches: number };

type SidebarProps = {
  desktop?: boolean;
  hydrating?: boolean;
  collapsed: boolean;
  projects: Project[];
  sessions: Session[];
  activeProjectId: string;
  activeSessionId: string;
  activeView: string;
  onToggleCollapsed(): void;
  onNewSession(projectId?: string): void;
  onAddFolder(): void;
  onSelectSession(id: string): void;
  onRenameSession(id: string, title: string): void;
  onDeleteSession(id: string): void;
  onDeleteProject(id: string): void;
  onView(view: "chat"): void;
  onSettings(): void;
  /** Shown above Settings in the open sidebar (Stop everything). */
  footerExtra?: React.ReactNode;
  settingsOpen?: boolean;
  /** Agents section (lean runtime): compact rows, a count and a + action. */
  agents?: { count: number; list: React.ReactNode; onNew(): void };
  /** Agent faces for the icon-only sidebar. */
  collapsedRoster?: React.ReactNode;
  /** Pages listed under search (Group chats, Projects, Artifacts, Routines). */
  page?: SidebarPage;
  onPage?(page: SidebarPage): void;
  pageCounts?: Partial<Record<SidebarPage, number>>;
  /** Something on a page that needs attention, in words ("1 failed"). Shown in place of its count. */
  pageWarnings?: Partial<Record<SidebarPage, string>>;
  /** Full-text search over past chats. */
  onSearchChats?(query: string): Promise<ChatSearchHit[]>;
  /** Chat, Agents or Code: the same sidebar, with that environment's content. */
  environment?: Environment;
  onEnvironment?(environment: Environment): void;
  /** Sessions with a turn running right now: shown with a live indicator, so you can see what's being worked on. */
  workingSessionIds?: Set<string>;
  /** Code's projects and sessions, shown in place of the lists in Code. */
  codeTree?: React.ReactNode;
  codeQuery?: string;
  onCodeQuery?(query: string): void;
  /**
   * One assistant (unified mode, app/sessionOverview.ts): no Chat / Agents / Code switch. Every
   * chat is in one list (ChatList.tsx), filtered like the terminal's session manager. Agents are a page.
   */
  unified?: { scope: Scope; onScope(scope: Scope): void; projectId: string };
};

// Learning isn't a page: it runs on its own; its diagnostics are in Settings › Advanced.
export type SidebarPage = "chat" | "code" | "agents" | "groups" | "projects" | "artifacts" | "routines" | "creations";

const SECTION_TITLES: Record<SectionKey, string> = { agents: "Agents", chats: "Chats", projects: "Projects" };
/** In Agents the second list holds groups and conversations agents started (routines, check-ins, channels). */
const sectionTitle = (key: SectionKey, environment: Environment) =>
  key === "chats" && environment === "agents" ? "Conversations" : SECTION_TITLES[key];

type NavPage = Exclude<SidebarPage, "chat" | "code">;
type NavId = NavPage | "new";
const NAV_ITEMS: { id: NavPage; label: string; hint: string }[] = [
  // One assistant only: in the older layout Agents is a place of its own, not a page.
  { id: "agents", label: "Agents", hint: "Your team: what each agent does and its chats" },
  { id: "groups", label: "Group chats", hint: "Chats with several agents" },
  { id: "projects", label: "Projects", hint: "Your project folders" },
  { id: "artifacts", label: "Artifacts", hint: "Apps, documents and diagrams your agents made" },
  { id: "creations", label: "Creations", hint: "Your generated images and videos" },
  { id: "routines", label: "Routines", hint: "Tasks that run on a schedule" },
];

const NAV_ORDER: NavId[] = ["new", ...NAV_ITEMS.map(item => item.id)];
const NAV_PREFERENCE = "echospeak.sidebar.navigation.v1";

function loadNavigation(): { order: NavId[]; collapsed: boolean } {
  try {
    const saved = JSON.parse(localStorage.getItem(NAV_PREFERENCE) || "{}");
    const order = Array.isArray(saved?.order)
      ? NAV_ORDER.filter(id => saved.order.includes(id)).sort((a, b) => saved.order.indexOf(a) - saved.order.indexOf(b))
      : [];
    // Agents became a page later: in an order saved before that, it goes first instead of last.
    const added = NAV_ORDER.filter(id => !order.includes(id));
    return { order: [...added.filter(id => id === "agents"), ...order, ...added.filter(id => id !== "agents")], collapsed: saved?.collapsed === true };
  } catch {
    return { order: NAV_ORDER, collapsed: false };
  }
}

function NavIcon({ name }: { name: Exclude<SidebarPage, "chat"> }) {
  const common = { width: 15, height: 15, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
  switch (name) {
    case "code":
      return <svg {...common}><path d="m8 7-5 5 5 5m8-10 5 5-5 5M14 4l-4 16" /></svg>;
    case "agents":
      return <svg {...common}><circle cx="9" cy="8.5" r="3.2" /><path d="M3.5 19c.7-3 2.9-4.8 5.5-4.8s4.8 1.8 5.5 4.8" /><path d="M15 5.5a3 3 0 0 1 0 6M17 14.5c1.9.6 3 2.2 3.4 4.5" /></svg>;
    case "creations":
      return <svg {...common}><rect x="3" y="3" width="18" height="18" rx="3" /><circle cx="8" cy="8" r="1.5" /><path d="m3 17 6-6 5 5 3-3 4 4" /></svg>;
    case "groups":
      return (
        <svg {...common}>
          <path d="M4 5h11v8H8l-4 3z" />
          <path d="M18 9h2v10l-3-2.5h-7V16" />
        </svg>
      );
    case "projects":
      return (
        <svg {...common}>
          <path d="M3.5 8V6.5A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5V8z" />
        </svg>
      );
    case "artifacts":
      return (
        <svg {...common}>
          <rect x="4" y="4" width="7" height="7" rx="1.5" />
          <rect x="13" y="4" width="7" height="7" rx="3.5" />
          <path d="M4.5 19.5 7.5 14l3 5.5z" />
          <rect x="13" y="13" width="7" height="7" rx="1.5" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="8" />
          <path d="M12 7.5V12l3 2" />
        </svg>
      );
  }
}

/** Snippets mark matches as [word]; render those as <mark>. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/(\[[^\]]*\])/g);
  return (
    <>
      {parts.map((part, index) =>
        part.startsWith("[") && part.endsWith("]") ? <mark key={index}>{part.slice(1, -1)}</mark> : <React.Fragment key={index}>{part}</React.Fragment>,
      )}
    </>
  );
}

const surface = "var(--es-surface-1)";
const border = "rgba(var(--es-edge-rgb), calc(0.1 * var(--es-edge-k)))";

/** Minimal monochrome icons — readable in the 50px collapsed rail. */
function Icon({
  name,
  size = 15,
  active = false,
}: {
  name:
    | "chat"
     | "session"
     | "folder"
     | "avatar"
     | "studio"
    | "plus"
    | "more"
    | "trash"
    | "chevron"
    | "expand"
    | "collapse";
  size?: number;
  active?: boolean;
}) {
  const stroke = active ? "var(--es-text-strong)" : "rgba(var(--es-ink-rgb), 0.72)";
  const common = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none" as const,
    stroke,
    strokeWidth: 1.7,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true as const,
  };

  switch (name) {
    case "chat":
      return (
        <svg {...common}>
          <path d="M5 6.5h14a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5H10l-4 3v-3H5A1.5 1.5 0 0 1 3.5 15V8A1.5 1.5 0 0 1 5 6.5z" />
        </svg>
      );
    case "session":
      return (
        <svg {...common}>
          <rect x="4.5" y="5.5" width="15" height="13" rx="2" />
          <path d="M8 10h8M8 13.5h5" />
        </svg>
      );
    case "folder":
      return (
        <svg {...common}>
          <path d="M3.5 8.5V7a1.5 1.5 0 0 1 1.5-1.5h4l2 2H19A1.5 1.5 0 0 1 20.5 9v8a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 17V8.5z" />
        </svg>
      );
    case "avatar":
      return (
        <svg {...common}>
          <rect x="4" y="4" width="16" height="16" rx="2.5" />
          <circle cx="9.5" cy="11" r="1.15" fill={stroke} stroke="none" />
          <circle cx="14.5" cy="11" r="1.15" fill={stroke} stroke="none" />
          <path d="M9.2 15c.7 1 1.8 1.5 2.8 1.5s2.1-.5 2.8-1.5" />
        </svg>
      );
    case "studio":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="3" />
          <path d="M12 4.5v2.2M12 17.3v2.2M4.5 12h2.2M17.3 12h2.2M6.7 6.7l1.6 1.6M15.7 15.7l1.6 1.6M17.3 6.7l-1.6 1.6M8.3 15.7l-1.6 1.6" />
        </svg>
      );
    case "plus":
      return (
        <svg {...common}>
          <path d="M12 6v12M6 12h12" />
        </svg>
      );
    case "more":
      return (
        <svg {...common}>
          <circle cx="6" cy="12" r="1" fill={stroke} stroke="none" />
          <circle cx="12" cy="12" r="1" fill={stroke} stroke="none" />
          <circle cx="18" cy="12" r="1" fill={stroke} stroke="none" />
        </svg>
      );
    case "trash":
      return (
        <svg {...common}>
          <path d="M5.5 7.5h13M9 7.5V5.7h6v1.8M7.5 7.5l.7 11h7.6l.7-11M10 10.5v5M14 10.5v5" />
        </svg>
      );
    case "chevron":
      return (
        <svg {...common}>
          <path d="m8.5 10 3.5 3.5 3.5-3.5" />
        </svg>
      );
    case "expand":
      return (
        <svg {...common}>
          <path d="M9 6.5 14.5 12 9 17.5" />
        </svg>
      );
    case "collapse":
      return (
        <svg {...common}>
          <path d="M15 6.5 9.5 12 15 17.5" />
        </svg>
      );
    default:
      return null;
  }
}


export function ProjectSidebar(props: SidebarProps) {
  const updateInfo = useDesktopUpdate(Boolean(props.desktop));
  const openUpdate = () => {
    localStorage.setItem("echospeak.settings.section", "about");
    window.dispatchEvent(new CustomEvent("echospeak.settings.navigate", { detail: "about" }));
    props.onSettings();
  };
  const updateNotice = updateInfo?.configured && updateInfo.available ? <button type="button" className="sidebar-update-notice" onClick={openUpdate} title={`EchoSpeak ${updateInfo.version} is available`} aria-label={`Update to EchoSpeak ${updateInfo.version}`}><span aria-hidden>↑</span>{!props.collapsed ? <span><strong>Update available</strong><small>EchoSpeak {updateInfo.version}</small></span> : null}</button> : null;
  const [layout, setLayout] = useState<StackLayout>(() => loadStackLayout());
  const [dragging, setDragging] = useState(false);
  const [navigation, setNavigation] = useState(loadNavigation);
  const [drop, setDrop] = useState<{ id: NavId; after: boolean } | null>(null);
  const navDrag = useRef<{ id: NavId; x: number; y: number; moved: boolean } | null>(null);
  const suppressNavClick = useRef(false);
  const navListId = useId();
  useEffect(() => {
    try { localStorage.setItem(NAV_PREFERENCE, JSON.stringify(navigation)); } catch { /* Optional persistence. */ }
  }, [navigation]);
  const reorderNav = (id: NavId, target: NavId, after: boolean) => {
    if (id === target) return;
    setNavigation(value => {
      const order = value.order.filter(item => item !== id);
      order.splice(order.indexOf(target) + Number(after), 0, id);
      return { ...value, order };
    });
  };
  const splitRef = useRef<HTMLDivElement | null>(null);
  const sectionRefs = useRef<Partial<Record<SectionKey, HTMLElement | null>>>({});
  useEffect(() => {
    saveStackLayout(layout);
  }, [layout]);
  // Height of the stack, so the default layout can fit the Agents list to its rows.
  const [splitHeight, setSplitHeight] = useState(0);
  useLayoutEffect(() => {
    const el = splitRef.current;
    if (!el) return;
    setSplitHeight(el.clientHeight);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setSplitHeight(el.clientHeight));
    observer.observe(el);
    return () => observer.disconnect();
  }, [props.collapsed]);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<ChatSearchHit[] | null>(null);
  const searching = props.environment !== "code" && query.trim().length >= 2;
  const onSearchChats = props.onSearchChats;
  useEffect(() => {
    if (!searching || !onSearchChats) {
      setHits(null);
      return;
    }
    let live = true;
    const timer = window.setTimeout(() => {
      onSearchChats(query.trim())
        .then((items) => live && setHits(items))
        .catch(() => live && setHits([]));
    }, 180);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [query, searching, onSearchChats]);
  const iconOnly = props.collapsed;
  const unified = props.unified;
  const environment: Environment = unified ? "chat" : props.environment || "chat";
  // Each environment lists its own pages; the shell stays the same. One assistant lists them all.
  const availableNav = navigation.order.filter(id => id === "new"
    ? !unified && !(environment === "code" && props.codeTree)
    : unified || (ENVIRONMENT_PAGES[environment] as string[]).includes(id));
  const canFoldNav = availableNav.length > 3;
  const foldedNav = availableNav.slice(0, 3);
  if (availableNav.includes("projects") && !foldedNav.includes("projects")) foldedNav[2] = "projects";
  const shownNav = canFoldNav && navigation.collapsed ? foldedNav : availableNav;
  const sessions = props.sessions;
  const switcher = props.onEnvironment && !unified ? (
    <div className={`es-env-switch${iconOnly ? " is-rail" : ""}`} role="tablist" aria-label="Environment" aria-orientation={iconOnly ? "vertical" : "horizontal"}>
      {ENVIRONMENTS.map((item) => (
        <button key={item.id} type="button" role="tab" aria-selected={environment === item.id} title={item.hint}
          aria-label={item.label} className={environment === item.id ? "is-active" : ""} onClick={() => props.onEnvironment?.(item.id)}>
          {item.id === "chat" ? <Icon name="chat" size={15} active={environment === "chat"} /> : <NavIcon name={item.id} />}
          {!iconOnly ? <span>{item.label}</span> : null}
        </button>
      ))}
    </div>
  ) : null;

  const collapseButton = (
    <button type="button" className="es-side-collapse" onClick={props.onToggleCollapsed} aria-label="Collapse sidebar" title="Collapse sidebar">
      <Icon name="collapse" size={14} />
    </button>
  );
  const startChat = () => { props.onView("chat"); props.onNewSession(); };

  const railButton = (active = false): React.CSSProperties => ({
    // Do not force width:100% here — row items share space with fixed action buttons.
    width: iconOnly ? "100%" : undefined,
    maxWidth: "100%",
    minHeight: iconOnly ? 38 : 36,
    border: 0,
    borderRadius: 2,
    background: active
      ? "linear-gradient(90deg, rgba(var(--es-wash-rgb), calc(0.10 * var(--es-wash-k))), rgba(var(--es-wash-rgb), calc(0.025 * var(--es-wash-k))) 62%, transparent)"
      : "transparent",
    color: active ? "var(--es-text-strong)" : "rgba(var(--es-ink-rgb), 0.62)",
    display: "flex",
    alignItems: "center",
    justifyContent: iconOnly ? "center" : "flex-start",
    gap: 8,
    // Each side on its own, never the shorthand: a row below overrides paddingLeft, and when React clears a
    // longhand on an update the browser's default button padding (6px left) would show and push the icon off centre.
    paddingTop: 0,
    paddingBottom: 0,
    paddingLeft: iconOnly ? 0 : 8,
    paddingRight: iconOnly ? 0 : 8,
    cursor: "pointer",
    fontFamily: "'Inter', 'Segoe UI Variable', 'Segoe UI', sans-serif",
    fontSize: 12,
    textAlign: "left",
    minWidth: 0,
    boxSizing: "border-box",
  });

  const iconSlot = (active = false): React.CSSProperties => ({
    width: iconOnly ? 23 : 21,
    height: iconOnly ? 23 : 21,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    flexShrink: 0,
    opacity: active ? 1 : 0.88,
  });

  /** Title text: always truncates; never steals space from trailing action buttons. */
  const titleEllipsis: React.CSSProperties = {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    minWidth: 0,
    flex: "1 1 auto",
  };

  const sessionRow = (session: Session, nested = false) => (
    <div
      key={session.id}
      className="echo-side-row"
      style={{
        display: "flex",
        alignItems: "center",
        width: "100%",
        maxWidth: "100%",
        minWidth: 0,
        // Indent title only via padding — marginLeft + width 100% was clipping × off the right.
        paddingLeft: !iconOnly && nested ? 13 : 0,
        boxSizing: "border-box",
      }}
    >
      <button
        className={`echo-side-button ${props.activeSessionId === session.id ? "is-active" : ""}`}
        type="button"
        style={{
          ...railButton(props.activeSessionId === session.id),
          flex: "1 1 auto",
          minWidth: 0,
          width: "auto",
          // Nested: slightly less left pad so label still reads as indented under project
          paddingLeft: iconOnly ? 0 : nested ? 4 : 8,
        }}
        onClick={() => props.onSelectSession(session.id)}
        title={session.name}
        aria-label={`Session: ${session.name}`}
      >
        <span style={iconSlot(props.activeSessionId === session.id)}>
          {iconOnly && session.agents ? <ChatFaces agents={session.agents} size={22} />
            : <Icon name="session" size={iconOnly ? 16 : 15} active={props.activeSessionId === session.id} />}
        </span>
        {!iconOnly && <span className="es-session-copy"><span className="es-session-title">{session.name}</span><small>{props.projects.find(p => p.id === session.projectId)?.name || (environment === "agents" ? "Agent conversation" : "Conversation")}<time>{new Date(session.at).toLocaleDateString(undefined, {month:"short",day:"numeric"})}</time></small></span>}
        {props.workingSessionIds?.has(session.id) ? <span className="echo-side-working" role="status" aria-label="Working">
          <span className="echo-side-working-dot" aria-hidden />{!iconOnly ? <span className="echo-side-working-text">Working</span> : null}</span> : null}
      </button>
      {!iconOnly && (
        <div className="echo-row-actions" aria-label="Session actions">
          <button
            type="button"
            title="Rename Session"
            aria-label={`Rename ${session.name}`}
            onClick={() => {
              const title = window.prompt("Rename Session", session.name)?.trim();
              if (title && title !== session.name) props.onRenameSession(session.id, title);
            }}
          >
            <Icon name="more" size={15} />
          </button>
          <button
            type="button"
            title="Delete Session"
            aria-label={`Delete ${session.name}`}
            onClick={() => {
              if (window.confirm(`Delete “${session.name}”?`)) props.onDeleteSession(session.id);
            }}
          >
            <Icon name="trash" size={14} />
          </button>
        </div>
      )}
    </div>
  );

  // Agents / Chats / Projects stack (full sidebar only). Sections share the
  // space by flex-grow, so the browser sizes them and changes animate; only a
  // drag needs to measure.
  const SECTION_HEAD_PX = 30;
  const present: SectionKey[] = environment === "agents" && props.agents ? ["agents", "chats"] : ["chats"];
  const listArea = Math.max(0, splitHeight - SECTION_HEAD_PX * present.length - 9 * (present.length - 1));
  const effective = fitLayout(layout, props.agents?.count || 0, listArea);
  const fractions = sectionFractions(effective, present);
  const sectionFlex = (key: SectionKey): React.CSSProperties => {
    if (!effective.open[key]) return { flex: `0 0 ${SECTION_HEAD_PX}px` };
    return { flex: `${fractions[key] ?? 1} 1 0px` };
  };
  /** Where the upper list starts and how tall both lists are, for pointer/keyboard resizing. */
  const measurePair = (a: SectionKey, b: SectionKey): SplitGeometry => {
    const elA = sectionRefs.current[a];
    const elB = sectionRefs.current[b];
    if (!elA || !elB) return { top: 0, area: 0, scale: 1 };
    const rect = elA.getBoundingClientRect();
    // The app shell may be zoomed: convert screen px to layout px.
    const scale = rect.height / (elA.clientHeight || 1) || 1;
    const area = Math.max(0, elA.clientHeight + elB.clientHeight - SECTION_HEAD_PX * 2);
    return { top: rect.top + SECTION_HEAD_PX * scale, area, scale };
  };
  const sectionHead = (key: SectionKey, count: number, actions: React.ReactNode) => (
    <div className="es-sec-head">
      <button
        type="button"
        className="es-sec-toggle"
        aria-expanded={layout.open[key]}
        aria-controls={`es-sec-${key}`}
        onClick={() => setLayout((value) => toggleSection(value, key))}
      >
        <span className="es-sec-chev" aria-hidden><Icon name="chevron" size={12} /></span>
        <span className="es-sec-title">{sectionTitle(key, environment)}</span>
        <span className="es-sec-count">{count}</span>
      </button>
      {actions}
    </div>
  );
  const renderSection = (key: SectionKey) => {
    const sectionProps = {
      className: "es-sec",
      "aria-label": sectionTitle(key, environment),
      "data-open": layout.open[key] ? "true" : "false",
      "data-section": key,
      style: sectionFlex(key),
      ref: (el: HTMLElement | null) => {
        sectionRefs.current[key] = el;
      },
    };
    if (key === "agents" && props.agents) {
      return (
        <section {...sectionProps}>
          {sectionHead("agents", props.agents.count, (
            <button className="es-sec-action" type="button" onClick={props.agents.onNew} title="New agent" aria-label="New agent">
              <Icon name="plus" size={14} />
            </button>
          ))}
          <div className="es-sec-list es-agent-list" id="es-sec-agents" hidden={!layout.open.agents}>
            {props.agents.list}
          </div>
        </section>
      );
    }
    if (key === "chats") {
      return (
        <section {...sectionProps}>
          {sectionHead("chats", sessions.length, (
            <>
              {environment === "chat" ? <button className="es-sec-action" type="button" onClick={() => { props.onPage?.("chat"); props.onNewSession(); }} title="Start new chat" aria-label="Start new chat">
                <Icon name="plus" size={14} />
              </button> : null}

            </>
          ))}
          <div className="es-sec-list" id="es-sec-chats" hidden={!layout.open.chats}>
            {props.hydrating ? (
              <div role="status" className="es-sec-empty">Restoring chats…</div>
            ) : sessions.length ? (
              sessions.map((session) => sessionRow(session))
            ) : (
              <div className="es-sec-empty">{environment === "agents" ? "Group chats and conversations your agents start appear here." : "No chats yet. Start one with +."}</div>
            )}
          </div>
        </section>
      );
    }
    return null;
  };


  return (
    <aside
      className={`echo-sidebar es-sidebar-refined${iconOnly ? " is-collapsed" : ""}`}
      data-environment={environment}
      aria-label="Project and Session sidebar"
      style={{
        minWidth: 0,
        width: "100%",
        height: "100%",
        overflow: "hidden",
        borderRight: `1px solid ${border}`,
        background: `linear-gradient(180deg, rgba(var(--es-wash-rgb), calc(0.018 * var(--es-wash-k))) 0%, transparent 18%), ${surface}`,
        /* No right padding — scroll track must sit on the sidebar edge */
        padding: iconOnly ? "6px 0 6px 6px" : "10px 0 10px 10px",
        display: "flex",
        flexDirection: "column",
        gap: iconOnly ? 8 : 12,
      }}
    >
      <style>{`
      .echo-side-button { transition: background .14s ease, color .14s ease, opacity .14s ease; }
      .echo-side-button:hover { background: linear-gradient(90deg, rgba(var(--es-wash-rgb), calc(0.065 * var(--es-wash-k))), rgba(var(--es-wash-rgb), calc(0.018 * var(--es-wash-k))) 68%, transparent) !important; color: var(--es-text-strong) !important; }
      .echo-side-button:focus-visible, .echo-row-actions button:focus-visible { outline: 1px solid rgba(var(--es-edge-rgb), calc(0.72 * var(--es-edge-k))); outline-offset: 2px; }
      .echo-side-button.is-active { font-weight: 600; position: relative; }
      .echo-side-button.is-active::before {
        content: "";
        position: absolute;
        left: 0;
        top: 9px;
        bottom: 9px;
        width: 2px;
        border-radius: 2px;
        background: rgba(var(--es-wash-rgb), calc(0.9 * var(--es-wash-k)));
        box-shadow: 0 0 12px rgba(255,255,255,.22);
      }
      .echo-side-button:active { background: linear-gradient(90deg, rgba(var(--es-wash-rgb), calc(0.09 * var(--es-wash-k))), rgba(var(--es-wash-rgb), calc(0.025 * var(--es-wash-k))) 68%, transparent) !important; }
      /* Fixed trailing slot — never shrinks when titles are long */
      .echo-row-actions {
        display: flex;
        flex: 0 0 auto;
        flex-shrink: 0;
        align-items: center;
        opacity: 0.55;
        transition: opacity .14s ease;
      }
      .echo-side-row:hover .echo-row-actions,
      .echo-side-row:focus-within .echo-row-actions { opacity: 1; }
      .echo-row-actions button {
        width: 24px;
        height: 30px;
        border: 0;
        background: transparent;
        color: rgba(var(--es-ink-rgb), 0.7);
        cursor: pointer;
        padding: 0;
        font-size: 13px;
        flex-shrink: 0;
        display: grid;
        place-items: center;
        border-radius: 2px;
      }
      .echo-row-actions button:hover { color: var(--es-text-strong); background: var(--es-surface-3); }
      .echo-side-row {
        min-width: 0;
        max-width: 100%;
        overflow: hidden;
        box-sizing: border-box;
      }
      /* Keep action cluster flush to content edge (padding clears the scrollbar) */
      .echo-side-row .echo-row-actions {
        margin-left: auto;
        margin-right: 0;
      }
      .echo-sidebar-scroll {
        flex: 1 1 auto;
        min-height: 0;
        overflow-x: hidden;
        overflow-y: auto;
        display: flex;
        flex-direction: column;
        gap: ${iconOnly ? 8 : 12}px;
        /* Icon rail: the same 6px inset as the left side, and no scrollbar, so every icon shares one centre line
           whether or not the list overflows (it still scrolls by wheel, touch and keyboard). */
        padding-right: 6px;
        scrollbar-width: ${iconOnly ? "none" : "thin"};
        scrollbar-color: rgba(var(--es-edge-rgb), calc(0.12 * var(--es-edge-k))) transparent;
        scrollbar-gutter: auto;
      }
      .echo-sidebar-scroll::-webkit-scrollbar {
        width: ${iconOnly ? 0 : 4}px;
      }
      .echo-sidebar-scroll::-webkit-scrollbar-track {
        background: transparent;
        margin: 0;
      }
      .echo-sidebar-scroll::-webkit-scrollbar-thumb {
        background: rgba(var(--es-wash-rgb), calc(0.12 * var(--es-wash-k)));
        border-radius: 0;
      }
      .echo-sidebar-scroll::-webkit-scrollbar-thumb:hover {
        background: rgba(var(--es-wash-rgb), calc(0.2 * var(--es-wash-k)));
      }
      /* Brand / footer keep the previous right inset since they sit outside the scroller */
      .echo-sidebar-edge-pad {
        padding-right: ${iconOnly ? 6 : 10}px;
        box-sizing: border-box;
      }
      .echo-sidebar-footer {
        flex: 0 0 auto;
        border: 0;
        background: transparent;
        box-shadow: none;
      }
      .echo-footer-action {
        border: 1px solid rgba(var(--es-edge-rgb), calc(0.09 * var(--es-edge-k)));
        background: var(--es-surface-1);
        color: rgba(var(--es-ink-rgb), 0.72);
        transition: background .14s ease, border-color .14s ease, color .14s ease;
      }
      .echo-footer-action:hover {
        background: var(--es-surface-2);
        border-color: rgba(var(--es-edge-rgb), calc(0.16 * var(--es-edge-k)));
        color: var(--es-text-strong);
      }
      .echo-footer-action:focus-visible { outline: 1px solid rgba(var(--es-edge-rgb), calc(0.72 * var(--es-edge-k))); outline-offset: 2px; }
      .echo-rail-divider {
        height: 1px;
        background: rgba(var(--es-wash-rgb), calc(0.07 * var(--es-wash-k)));
        margin: ${iconOnly ? "4px 6px" : "5px 3px"};
      }
    `}</style>

      {iconOnly ? (
        <div className="sidebar-navigation">
          <button type="button" onClick={props.onToggleCollapsed} aria-label="Expand sidebar" title="Expand sidebar">
            <Icon name="expand" size={14} />
          </button>
        </div>
      ) : null}

      {!iconOnly ? (
        <div className="es-side-body">
          <div className="es-side-top">
            {unified ? <div className="es-side-start">
              <button type="button" className="es-nav-item es-nav-new" onClick={startChat} title="Start a new chat">
                <Icon name="plus" size={15} /><span>New chat</span>{props.desktop ? <kbd>Ctrl N</kbd> : null}
              </button>
              {collapseButton}
            </div> : null}
            <div className="es-side-search-row">
            {props.onSearchChats || environment === "code" ? (
              <label className="es-chat-search">
                <svg width={13} height={13} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.5-3.5" />
                </svg>
                <input
                  type="search"
                  value={environment === "code" ? props.codeQuery || "" : query}
                  onChange={(event) => environment === "code" ? props.onCodeQuery?.(event.target.value) : setQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") { setQuery(""); props.onCodeQuery?.(""); }
                  }}
                  placeholder="Search"
                  aria-label={environment === "code" ? "Search coding sessions" : environment === "agents" ? "Search messages" : "Search chats"}
                />
              </label>
            ) : null}
            {unified ? null : collapseButton}
            </div>
            {switcher}
            {props.onPage ? (
              <nav className="es-nav" aria-label="Pages">
                <div className="es-nav-entries" id={navListId}>
                  {shownNav.map((id, index) => {
                    const item = NAV_ITEMS.find(page => page.id === id);
                    const active = props.page === id;
                    const count = item && props.pageCounts?.[item.id];
                    const warning = item && props.pageWarnings?.[item.id];
                    const label = item?.label || NEW_LABEL[environment];
                    const dropAt = (event: React.PointerEvent<HTMLButtonElement>) => {
                      const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-nav-id]");
                      if (!target || target.parentElement?.id !== navListId) return null;
                      const rect = target.getBoundingClientRect();
                      return { id: target.dataset.navId as NavId, after: event.clientY > rect.top + rect.height / 2 };
                    };
                    return <button key={id} type="button" data-nav-id={id}
                      data-drop={drop?.id === id ? (drop.after ? "after" : "before") : undefined}
                      className={`es-nav-item${item ? "" : " es-nav-new"}${active ? " is-active" : ""}`}
                      aria-current={active ? "page" : undefined} aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                      title={`${item?.hint || label} · Drag or use Alt+↑/↓ to reorder`}
                      onPointerDown={event => {
                        if (event.button !== 0 || event.pointerType !== "mouse") return;
                        suppressNavClick.current = false;
                        navDrag.current = { id, x: event.clientX, y: event.clientY, moved: false };
                        event.currentTarget.setPointerCapture(event.pointerId);
                      }}
                      onPointerMove={event => {
                        const drag = navDrag.current;
                        if (!drag || drag.id !== id) return;
                        if (!drag.moved && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
                        drag.moved = true;
                        const target = dropAt(event);
                        setDrop(target?.id !== id ? target : null);
                      }}
                      onPointerUp={event => {
                        const drag = navDrag.current;
                        navDrag.current = null;
                        setDrop(null);
                        if (!drag?.moved) return;
                        suppressNavClick.current = true;
                        const target = dropAt(event);
                        if (target) reorderNav(id, target.id, target.after);
                      }}
                      onLostPointerCapture={() => { navDrag.current = null; setDrop(null); }}
                      onKeyDown={event => {
                        if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
                        event.preventDefault();
                        const down = event.key === "ArrowDown";
                        const target = shownNav[index + (down ? 1 : -1)];
                        if (target) {
                          const button = event.currentTarget;
                          reorderNav(id, target, down);
                          requestAnimationFrame(() => button.focus());
                        }
                      }}
                      onClick={event => {
                        if (event.detail && suppressNavClick.current) { suppressNavClick.current = false; return; }
                        if (item) {
                          props.onPage?.(active ? (environment === "agents" ? "agents" : "chat") : item.id);
                        } else {
                          if (environment === "chat") { props.onView("chat"); props.onPage?.("chat"); }
                          props.onNewSession();
                        }
                      }}>
                      {item ? <NavIcon name={item.id} /> : <Icon name="plus" size={15} />}
                      <span>{label}</span>
                      {warning ? <small className="is-warn">{warning}</small> : count ? <small>{count}</small> : null}
                    </button>;
                  })}
                </div>
                {canFoldNav ? <button className="es-nav-fold" type="button" aria-expanded={!navigation.collapsed} aria-controls={navListId}
                  onClick={() => setNavigation(value => ({ ...value, collapsed: !value.collapsed }))}>
                  <Icon name="chevron" size={14} />{navigation.collapsed ? "Show more" : "Show less"}
                </button> : null}
              </nav>
            ) : null}
          </div>

          {searching ? (
            <section className="es-search-results" aria-label="Search results">
              {hits === null ? (
                <div role="status" className="es-sec-empty">Searching…</div>
              ) : hits.length ? (
                hits.map((hit) => (
                  <button
                    key={hit.session_id}
                    type="button"
                    className={`es-search-hit${props.activeSessionId === hit.session_id ? " is-active" : ""}`}
                    onClick={() => {
                      props.onView("chat");
                      props.onSelectSession(hit.session_id);
                      setQuery("");
                    }}
                  >
                    <span className="es-search-title">
                      {hit.title}
                      {hit.matches > 1 ? <small>{hit.matches} matches</small> : null}
                    </span>
                    <span className="es-search-snippet">
                      <b>{hit.role === "user" ? "You" : hit.agent || "Echo"}:</b> <Snippet text={hit.snippet} />
                    </span>
                  </button>
                ))
              ) : (
                <div className="es-sec-empty">No chats mention “{query.trim()}”.</div>
              )}
            </section>
          ) : null}
          {environment === "code" && props.codeTree ? <div className="es-code-tree-host" hidden={searching}>{props.codeTree}</div> : null}
          {unified ? <ChatList rows={sessions} activeId={props.page && props.page !== "chat" ? "" : props.activeSessionId} workingIds={props.workingSessionIds}
            hydrating={props.hydrating} hidden={searching} scope={unified.scope} projectId={unified.projectId} onScope={unified.onScope}
            onSelect={props.onSelectSession} onRename={props.onRenameSession} onDelete={props.onDeleteSession} /> : null}
          {unified ? null : <div className="es-split" ref={splitRef} data-dragging={dragging ? "true" : "false"} hidden={searching || (environment === "code" && Boolean(props.codeTree))}>
            {present.map((key, index) => {
              const next = present[index + 1];
              const handle = next && layout.open[key] && layout.open[next] ? (
                <SplitHandle
                  key={`h-${key}`}
                  label={`Resize ${SECTION_TITLES[key]} and ${SECTION_TITLES[next]}`}
                  share={pairShare(effective, key, next)}
                  measure={() => measurePair(key, next)}
                  onShare={(share) => setLayout(() => resizePair(effective, key, next, share))}
                  onReset={() => setLayout((value) => resetLayout(value))}
                  onDragging={setDragging}
                />
              ) : null;
              return (
                <React.Fragment key={key}>
                  {renderSection(key)}
                  {handle}
                </React.Fragment>
              );
            })}
          </div>}
        </div>
      ) : (
      <div className="echo-sidebar-scroll">
        <nav
          aria-label="Primary views"
          style={{
            display: "grid",
            gridTemplateColumns: "1fr",
            gap: 3,
            padding: iconOnly ? "0 1px 5px" : "0 1px 7px",
            flex: "0 0 auto",
          }}
        >
          <button
            className="echo-side-button es-new-chat"
            type="button"
            onClick={() => {
              props.onView("chat");
              props.onNewSession();
            }}
            title={NEW_LABEL[environment]}
            aria-label={NEW_LABEL[environment]}
          >
            <span style={iconSlot(false)}>
              <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" aria-hidden>
                <path d="M12 5v14M5 12h14" />
              </svg>
            </span>
            {!iconOnly && <span style={titleEllipsis}>{NEW_LABEL[environment]}</span>}
          </button>
          {switcher}
          {unified && props.onPage ? availableNav.map(id => {
            const item = NAV_ITEMS.find(page => page.id === id);
            if (!item) return null;
            const active = props.page === item.id;
            const warning = props.pageWarnings?.[item.id];
            return <button key={item.id} type="button" className={`echo-side-button${active ? " is-active" : ""}`} style={railButton(active)}
              title={warning ? `${item.label}: ${warning}` : item.label} aria-label={warning ? `${item.label}, ${warning}` : item.label}
              aria-current={active ? "page" : undefined} onClick={() => props.onPage?.(active ? "chat" : item.id)}>
              <span style={iconSlot(active)}><NavIcon name={item.id} /></span>
            </button>;
          }) : null}
        </nav>

        <div className="echo-rail-divider" />

        {environment === "agents" && props.collapsedRoster ? props.collapsedRoster : environment === "code" ? null : (
          <section aria-label="Chats" style={{ padding: "0 1px", display: "grid", gap: 2, flex: "0 0 auto" }}>
            {!props.hydrating && sessions.map((session) => sessionRow(session))}
          </section>
        )}

      </div>
      )}

      {!iconOnly ? (
        <footer className="echo-sidebar-footer" style={{ padding: "6px 10px 0 0" }}>
          {updateNotice}
          {props.footerExtra}
          <button
            className={`echo-footer-action ${props.settingsOpen ? "is-active" : ""}`}
            type="button"
            onClick={props.onSettings}
            aria-pressed={props.settingsOpen}
            aria-label="Settings" title="Settings"
            style={{ width: "100%", minHeight: 36, borderRadius: 4, cursor: "pointer", display: "grid", placeItems: "center", padding: 0, fontFamily: "'Inter', 'Segoe UI', sans-serif", fontSize: 11.5 }}
          >
            <Icon name="studio" size={14} active={props.settingsOpen} />
          </button>
        </footer>
      ) : (
        <div className="echo-sidebar-edge-pad" style={{ display: "grid", gap: 4, flexShrink: 0, paddingTop: 5, borderTop: "1px solid rgba(var(--es-edge-rgb), calc(0.07 * var(--es-edge-k)))" }}>
          {updateNotice}
          {props.footerExtra}
          <button className="echo-side-button" type="button" title="Settings" aria-label="Settings" aria-pressed={props.settingsOpen} onClick={props.onSettings} style={railButton(Boolean(props.settingsOpen))}>
            <span style={iconSlot(Boolean(props.settingsOpen))}><Icon name="studio" size={16} active={Boolean(props.settingsOpen)} /></span>
          </button>
        </div>
      )}
    </aside>
  );
}
