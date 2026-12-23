import { controlOptions, sharedHelp, sharedLabel } from "./sharedSettings";
import { BrandMark } from "../components/BrandMark";
import { ConnectorGallery } from "./ConnectorGallery";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AvatarEditor } from "../components/AvatarEditor";
import { isDesktopRuntime, pickDesktopConnectionFolder } from "../desktop/bridge";
import { Group, ListEditor, Row, SecretField, Segmented, Select, Status, TextField, Toggle } from "./controls";
import { SearchModelCard } from "./SearchModelCard";
import { LearningPage } from "../lean/LearningPage";
import type { SettingsMap } from "./useSettings";

/**
 * Settings › Advanced: settings that are still in use but rarely changed and have
 * no feature section of their own. Settings for a feature live in that feature's
 * section (voice in Voice, channel accounts in Channels, and so on).
 */

type Save = (patch: SettingsMap) => Promise<void>;
export type AdvancedPage = "settings" | "memory" | "learning" | "companion";

const asBool = (v: any) => v === true || v === "true";
const asList = (v: any): string[] => (Array.isArray(v) ? v.map(String) : String(v || "").split(/[,\n]/).map((s) => s.trim()).filter(Boolean));
const num = (v: string, fallback: number) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
};

// Theme tokens (theme/tokens.css), so the preview matches the companion in light and dark.
const COMPANION_COLORS = {
  bg: "var(--es-bg-0)",
  panel: "var(--es-surface-1)",
  panel2: "var(--es-surface-2)",
  accent: "var(--es-text-strong)",
  text: "var(--es-text-strong)",
  textDim: "var(--es-text-3)",
  line: "var(--es-border)",
  danger: "var(--es-err)",
};

export function AdvancedSection(props: {
  s: SettingsMap;
  save: Save;
  apiBase: string;
  sessionId: string;
  projectId: string;
  page: AdvancedPage;
  onPage(page: AdvancedPage): void;
  onAvatarConfigChange?(config: any): void;
}) {
  return (
    <>
      <div className="st-advanced-pages">
        <Segmented
          value={props.page}
          onChange={(v) => props.onPage(v as AdvancedPage)}
          options={[
            { value: "settings", label: "Settings" },
            { value: "memory", label: "Memory & documents" },
            { value: "learning", label: "Learning" },
            { value: "companion", label: "Companion" },
          ]}
        />
      </div>
      {props.page === "settings" ? <AdvancedSettings s={props.s} save={props.save} /> : null}
      {props.page === "learning" ? <div className="st-learning"><LearningPage apiBase={props.apiBase} /></div> : null}
      {props.page === "memory" ? <MemoryPage s={props.s} save={props.save} apiBase={props.apiBase} sessionId={props.sessionId} projectId={props.projectId} /> : null}
      {props.page === "companion" ? (
        <Group title="Echo companion" description="Echo’s shared appearance in voice conversations and the floating companion window.">
          <div className="st-embed">
            <AvatarEditor apiBase={props.apiBase} colors={COMPANION_COLORS} onConfigChange={props.onAvatarConfigChange} />
          </div>
        </Group>
      ) : null}
    </>
  );
}

// ── Settings ────────────────────────────────────────────────────────────

function AdvancedSettings({ s, save }: { s: SettingsMap; save: Save }) {
  return (
    <>
      <Group title="Assistant" description="How conversations are organised.">
        <Row label={sharedLabel("assistant_mode")} help={sharedHelp("assistant_mode")}>
          <Segmented
            value={String(s.assistant_mode || "unified")}
            onChange={(v) => save({ assistant_mode: v })}
            options={controlOptions("assistant_mode")}
          />
        </Row>
      </Group>

      <Group title="Models" description="Rarely needed. Chat models are chosen in Models.">
        <Row label="LM Studio only" help="Every chat uses LM Studio, whatever a chat had selected.">
          <Toggle checked={asBool(s.lm_studio_only)} onChange={(v) => save({ lm_studio_only: v })} label="LM Studio only" />
        </Row>
        <Row label="Memory search" help="How memories, documents and tools are found by meaning is now under Memory & documents › Search by meaning." />
      </Group>

      <Group title="Traces" description="Every reply records where its time went (thinking, tools, waiting for you). See it under Activity › Where the time went. Traces hold timings, tool names and token counts, never message text.">
        <Row label="Send to an OpenTelemetry collector" help="Optional. An OTLP/HTTP address such as http://localhost:4318/v1/traces (Jaeger, Grafana, Arize Phoenix). Leave empty to keep traces on this PC." stack>
          <TextField wide mono value={s.trace_export_url || ""} placeholder="http://localhost:4318/v1/traces" onCommit={(v) => save({ trace_export_url: v.trim() })} />
        </Row>
      </Group>

      <Group title="Folders">
        <Row label="Artifacts" help="Where agents save generated files."><TextField mono value={s.artifacts_dir || ""} onCommit={(v) => save({ artifacts_dir: v })} /></Row>
        <Row label="Skills"><TextField mono value={s.skills_dir || ""} onCommit={(v) => save({ skills_dir: v })} /></Row>
        <Row label="Skill workspaces"><TextField mono value={s.workspaces_dir || ""} onCommit={(v) => save({ workspaces_dir: v })} /></Row>
        <Row label="Default workspace" help="Loads that workspace's skills at start-up. Blank: none."><TextField mono value={s.default_workspace || ""} onCommit={(v) => save({ default_workspace: v })} /></Row>
      </Group>
    </>
  );
}

/** Settings › Automations: other apps starting a routine. */
export function WebhookSettings({ s, save }: { s: SettingsMap; save: Save }) {
  return (
    <Group title="Webhooks" description="Let other apps start a routine with a signed POST to /webhooks/<path>.">
      <Row label="Enable webhooks" help="Requests must be signed with the secret below.">
        <Toggle checked={asBool(s.webhook_enabled)} onChange={(v) => save({ webhook_enabled: v })} label="Webhooks" />
      </Row>
      <Row label="Signing secret" stack><SecretField isSet={Boolean(s.webhook_secret)} onCommit={(v) => save({ webhook_secret: v })} /></Row>
      <Row label="Or read the secret from a file"><TextField mono value={s.webhook_secret_path || ""} onCommit={(v) => save({ webhook_secret_path: v })} /></Row>
    </Group>
  );
}

/** Settings › Connections: other agents sending Echo tasks. */
export function InboundA2A({ s, save }: { s: SettingsMap; save: Save }) {
  return (
    <Group title="Agent-to-agent (A2A)" description="Let other A2A agents send Echo tasks.">
      <Row label="Enable A2A"><Toggle checked={asBool(s.a2a_enabled)} onChange={(v) => save({ a2a_enabled: v })} label="A2A" /></Row>
      <Row label="Agent name"><TextField value={s.a2a_agent_name || ""} onCommit={(v) => save({ a2a_agent_name: v })} /></Row>
      <Row label="Description"><TextField wide value={s.a2a_agent_description || ""} onCommit={(v) => save({ a2a_agent_description: v })} /></Row>
      <Row label="Auth key" help="Required while A2A is on." stack><SecretField isSet={Boolean(s.a2a_auth_key)} onCommit={(v) => save({ a2a_auth_key: v })} /></Row>
    </Group>
  );
}

// ── Memory & documents ──────────────────────────────────────────────────

type Memory = { id: string; text: string; memory_type?: string; pinned?: boolean; timestamp?: string };
const MEMORY_TYPES = ["preference", "profile", "relationship", "project", "workflow_preference", "goal", "contacts", "note"];
/** Plain names for the stored memory types. */
const TYPE_LABEL: Record<string, string> = {
  preference: "Preference", profile: "About you", relationship: "People", project: "Project",
  workflow_preference: "How to work", goal: "Goal", contacts: "Contacts", note: "Fact", conversation: "Chat transcript",
};
const typeLabel = (t?: string) => TYPE_LABEL[t || ""] || (t ? t[0].toUpperCase() + t.slice(1).replace(/_/g, " ") : "Untyped");

function scope(sessionId: string, projectId: string, extra: Record<string, string> = {}) {
  const q = new URLSearchParams(extra);
  if (sessionId) q.set("thread_id", sessionId);
  q.set("project_id", projectId || "");
  return q.toString();
}

/** What "Clear all" covers: the backend keeps the memories every chat shares (api/routes/memory.py clear_memory). */
export const clearQuestion = (inProject: boolean) =>
  `Delete the memories saved only for this ${inProject ? "project and this chat" : "chat"}? Memories shared by all your chats are kept.`;
export const clearResult = (deleted: number, kept: number) =>
  `${deleted ? `Deleted ${deleted} ${deleted === 1 ? "memory" : "memories"}.` : "Nothing was deleted."}`
  + (kept ? ` Kept ${kept} shared by all your chats; you can delete ${kept === 1 ? "it" : "them"} one at a time.` : "");

async function post(url: string, body: unknown): Promise<any> {
  const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(String(data?.detail || `Request failed (${response.status})`));
  return data;
}

type TidyMemo = { id: string; text: string };
type TidyState = {
  report: { ran_at?: number; merged?: unknown[]; retired?: unknown[]; flagged?: unknown[] };
  contradictions: { a: TidyMemo; b: TidyMemo }[];
};

/** Idle clean-up (backend: agent/lean/memory_tidy.py): last run, Tidy now, and pairs that may disagree. */
function MemoryTidy({ apiBase }: { apiBase: string }) {
  const [state, setState] = useState<TidyState | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const call = useCallback(async (path: string, init?: RequestInit) => {
    const res = await fetch(`${apiBase}/lean/memory/${path}`, { cache: "no-store", ...init });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(String(data?.detail || `Request failed (${res.status})`));
    return data;
  }, [apiBase]);
  useEffect(() => {
    call("tidy").then((data) => setState({ report: data.report || {}, contradictions: data.contradictions || [] })).catch(() => setState(null));
  }, [call]);
  const run = async (key: string, work: () => Promise<any>) => {
    setBusy(key);
    setError("");
    try {
      const data = await work();
      setState((prev) => ({ report: data.report || prev?.report || {}, contradictions: data.contradictions || [] }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };
  const resolve = (a: string, b: string, keep: string) => run(`${a}|${b}`, () => call("contradictions/resolve", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ a, b, keep }),
  }));
  const report = state?.report || {};
  const when = report.ran_at ? new Date(report.ran_at * 1000).toLocaleString() : "";
  const counts = report.ran_at
    ? `Last tidy ${when}: merged ${report.merged?.length || 0}, retired ${report.retired?.length || 0}, flagged ${report.flagged?.length || 0}.`
    : "Runs once a day when the PC has been quiet for ten minutes.";
  return (
    <Group title="Clean-up" description="Merges memories saved twice, retires facts nobody has used for 90 days (never pinned ones), and flags pairs that may disagree. Nothing is deleted.">
      <Row label={counts}>
        <button type="button" className="es-btn es-btn-sm" disabled={Boolean(busy)} onClick={() => void run("tidy", () => call("tidy", { method: "POST" }))}>
          {busy === "tidy" ? "Tidying…" : "Tidy now"}
        </button>
      </Row>
      {(state?.contradictions || []).map(({ a, b }) => (
        <Row key={`${a.id}|${b.id}`} label={<span>These may disagree: <b>{a.text}</b> / <b>{b.text}</b></span>}>
          <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap" }}>
            <button type="button" className="es-btn es-btn-sm" disabled={Boolean(busy)} onClick={() => void resolve(a.id, b.id, a.id)} title={`Keep: ${a.text}`}>Keep first</button>
            <button type="button" className="es-btn es-btn-sm" disabled={Boolean(busy)} onClick={() => void resolve(a.id, b.id, b.id)} title={`Keep: ${b.text}`}>Keep second</button>
            <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={Boolean(busy)} onClick={() => void resolve(a.id, b.id, "both")}>Both are true</button>
          </span>
        </Row>
      ))}
      {error ? <Row label={<span className="st-muted">{error}</span>} /> : null}
    </Group>
  );
}

function MemoryPage({ s, save, apiBase, sessionId, projectId }: { s: SettingsMap; save: Save; apiBase: string; sessionId: string; projectId: string }) {
  const [items, setItems] = useState<Memory[] | null>(null);
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const [doctor, setDoctor] = useState<any>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [docs, setDocs] = useState<{ enabled: boolean; items: any[] } | null>(null);
  const [docBusy, setDocBusy] = useState(false);
  const [obsidian, setObsidian] = useState<{ plan: any; status: string; busy: boolean }>({ plan: null, status: "", busy: false });

  const load = useCallback(async () => {
    setError("");
    try {
      const response = await fetch(`${apiBase}/memory?${scope(sessionId, projectId, { offset: "0", limit: "200" })}`);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(String(data?.detail || `HTTP ${response.status}`));
      setItems(Array.isArray(data.items) ? data.items : []);
    } catch (err) {
      setItems([]);
      setError(err instanceof Error ? err.message : String(err));
    }
    try {
      const response = await fetch(`${apiBase}/memory/doctor?${scope(sessionId, projectId, { max_scan: "300" })}`);
      if (response.ok) setDoctor(await response.json());
    } catch {
      setDoctor(null);
    }
    try {
      const q = new URLSearchParams({ session_id: sessionId });
      if (projectId) q.set("project_id", projectId);
      const response = await fetch(`${apiBase}/documents?${q}`);
      const data = await response.json().catch(() => ({}));
      setDocs({ enabled: Boolean(data.enabled), items: Array.isArray(data.items) ? data.items : [] });
    } catch {
      setDocs({ enabled: false, items: [] });
    }
  }, [apiBase, sessionId, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    setNotice("");
    try {
      await fn();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  const update = (id: string, patch: Record<string, unknown>) =>
    act(() => post(`${apiBase}/memory/update`, { id, ...patch, thread_id: sessionId, project_id: projectId }));

  const clearAll = async () => {
    const done = await post(`${apiBase}/memory/clear?${scope(sessionId, projectId)}`, {});
    setNotice(clearResult(Number(done.deleted) || 0, Number(done.kept) || 0));
  };

  const shown = useMemo(() => {
    const words = query.trim().toLowerCase();
    return (items || []).filter((m) => (!filter || m.memory_type === filter) && (!words || m.text.toLowerCase().includes(words)));
  }, [items, filter, query]);
  const transcripts = useMemo(() => (items || []).filter((m) => m.memory_type === "conversation"), [items]);
  const typeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const m of items || []) counts[m.memory_type || "note"] = (counts[m.memory_type || "note"] || 0) + 1;
    return Object.fromEntries(Object.entries(counts).sort((x, y) => y[1] - x[1]));
  }, [items]);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setDocBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const q = new URLSearchParams({ session_id: sessionId });
      if (projectId) q.set("project_id", projectId);
      const response = await fetch(`${apiBase}/documents/upload?${q}`, { method: "POST", body: form });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(String(data?.detail || `Upload failed (${response.status})`));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDocBusy(false);
    }
  };

  const obsidianPlan = async () => {
    setObsidian((o) => ({ ...o, busy: true, status: "" }));
    try {
      const q = new URLSearchParams({ session_id: sessionId, project_id: projectId });
      const response = await fetch(`${apiBase}/memory/obsidian/plan?${q}`);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(String(data?.detail || `Obsidian sync unavailable (${response.status})`));
      setObsidian({ plan: data, status: `${(data.actions || []).length} change(s) to review.`, busy: false });
    } catch (err) {
      setObsidian({ plan: null, status: err instanceof Error ? err.message : String(err), busy: false });
    }
  };
  const obsidianApply = async (direction: "export" | "import") => {
    const kinds = direction === "export" ? ["export_new", "export_update"] : ["import_new", "import_update"];
    const ids = (obsidian.plan?.actions || []).filter((a: any) => kinds.includes(String(a.kind))).map((a: any) => String(a.id));
    if (!ids.length) return;
    setObsidian((o) => ({ ...o, busy: true }));
    try {
      await post(`${apiBase}/memory/obsidian/apply`, { session_id: sessionId, project_id: projectId, direction, action_ids: ids });
      await load();
      await obsidianPlan();
    } catch (err) {
      setObsidian((o) => ({ ...o, busy: false, status: err instanceof Error ? err.message : String(err) }));
    }
  };

  return (
    <>
      <Group
        title="Saved memories"
        description="Short facts agents keep about you. Pinned ones ride along in every chat; the rest are recalled when they matter."
        action={<button type="button" className="es-btn es-btn-sm es-btn-quiet" onClick={() => void load()}>Refresh</button>}
      >
        {/* Overview: how much is remembered, what kinds, and whether it's healthy. */}
        <div className="st-mem-overview">
          <div className="st-mem-stats">
            <div><strong>{items ? items.length : "–"}</strong><span>memories</span></div>
            <div><strong>{items ? items.filter((m) => m.pinned).length : "–"}</strong><span>pinned · always recalled</span></div>
            <div><strong>{Object.keys(typeCounts).length}</strong><span>kinds</span></div>
            <div className={doctor ? (doctor.ok ? "is-ok" : "is-warn") : ""}><strong>{doctor ? (doctor.ok ? "Healthy" : "Review") : "…"}</strong><span>{doctor?.duplicate_groups?.length ? `${doctor.duplicate_groups.length} duplicate group(s)` : doctor?.warnings?.[0] || "no duplicates"}</span></div>
          </div>
          {items?.length ? (
            <div className="st-mem-bar" role="img" aria-label={Object.entries(typeCounts).map(([t, n]) => `${typeLabel(t)} ${n}`).join(", ")}>
              {Object.entries(typeCounts).map(([t, n]) => <i key={t} className={`t-${t}`} style={{ flexGrow: n }} title={`${typeLabel(t)}: ${n}`} />)}
            </div>
          ) : null}
          <div className="st-mem-chips" role="group" aria-label="Filter by kind">
            <button type="button" aria-pressed={!filter} onClick={() => setFilter("")}>All <small>{items?.length || 0}</small></button>
            {Object.entries(typeCounts).map(([t, n]) => (
              <button key={t} type="button" aria-pressed={filter === t} onClick={() => setFilter(filter === t ? "" : t)}><i className={`t-${t}`} />{typeLabel(t)} <small>{n}</small></button>
            ))}
          </div>
        </div>
        <div className="st-mem-toolbar">
          <TextField value={query} placeholder="Search memories" onCommit={setQuery} />
          <button type="button" className="es-btn es-btn-sm" disabled={!items?.length} onClick={() => void act(() => post(`${apiBase}/memory/compact?${scope(sessionId, projectId)}`, {}))}>Merge duplicates</button>
          {/* Older versions copied every chat turn into memory; those transcripts aren't facts. */}
          {transcripts.length ? (
            <button type="button" className="es-btn es-btn-sm" title="Chats stay in your history and chat search; this only removes the copies kept as memories."
              onClick={() => window.confirm(`Remove ${transcripts.length} saved chat transcript${transcripts.length === 1 ? "" : "s"} from memory? Your chats themselves are kept.`)
                && void act(() => post(`${apiBase}/memory/delete`, { ids: transcripts.map((m) => m.id), thread_id: sessionId, project_id: projectId }))}>
              Remove {transcripts.length} chat transcript{transcripts.length === 1 ? "" : "s"}
            </button>
          ) : null}
          <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={!items?.length}
            onClick={() => window.confirm(clearQuestion(Boolean(projectId))) && void act(clearAll)}>
            Clear all
          </button>
        </div>
        {error ? <Row label={<Status tone="err">{error}</Status>} /> : null}
        {notice ? <Row label={<span className="st-muted" role="status">{notice}</span>} /> : null}
        {items === null ? <Row label="Loading…" /> : null}
        {items !== null && !shown.length ? <Row label={<span className="st-muted">{items.length ? "No memories match." : "No saved memories yet. Agents save lasting facts as you chat."}</span>} /> : null}
        <div className="st-mem-list">
          {shown.slice(0, 200).map((m) => (
            <div key={m.id} className={`st-mem-item${m.pinned ? " is-pinned" : ""}`}>
              <button type="button" className="st-mem-pin" aria-pressed={Boolean(m.pinned)} title={m.pinned ? "Pinned: always recalled. Click to unpin." : "Pin: always recall this"}
                aria-label={m.pinned ? "Unpin memory" : "Pin memory"} onClick={() => void update(m.id, { pinned: !m.pinned })}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill={m.pinned ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z" /></svg>
              </button>
              <div className="st-mem-body">
                <MemoryText memory={m} onSave={(text) => update(m.id, { text })} />
                <small><span className={`st-mem-type t-${m.memory_type || "note"}`}>{typeLabel(m.memory_type)}</span>{m.timestamp ? ` · ${new Date(m.timestamp).toLocaleDateString()}` : ""}</small>
              </div>
              <Select value={m.memory_type || ""} onChange={(v) => update(m.id, { memory_type: v })} options={[{ value: "", label: "Kind" }, ...[...MEMORY_TYPES, ...(m.memory_type && !MEMORY_TYPES.includes(m.memory_type) ? [m.memory_type] : [])].map((t) => ({ value: t, label: typeLabel(t) }))]} />
              <button type="button" className="st-mem-delete" title="Delete memory" aria-label="Delete memory" onClick={() => void act(() => post(`${apiBase}/memory/delete`, { ids: [m.id], thread_id: sessionId, project_id: projectId }))}>
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden><path d="M5.5 7.5h13M9 7.5V5.7h6v1.8M7.5 7.5l.7 11h7.6l.7-11" /></svg>
              </button>
            </div>
          ))}
        </div>
      </Group>

      <MemoryTidy apiBase={apiBase} />

      <SearchModelCard apiBase={apiBase} />

      <Group title="Documents" description="Files agents can search when answering. Turn document search on in Memory.">
        {docs && !docs.enabled ? <Row label={<span className="st-muted">Document search is off.</span>} /> : null}
        {docs?.enabled ? (
          <Row label="Upload a document" help="PDF, Word (.docx), text or Markdown.">
            <label className="es-btn es-btn-sm">
              {docBusy ? "Uploading…" : "Choose file"}
              <input type="file" hidden disabled={docBusy} onChange={(e) => void upload(e.target.files?.[0])} />
            </label>
          </Row>
        ) : null}
        {(docs?.items || []).map((doc: any) => (
          <Row key={doc.id} label={doc.filename} help={`${doc.chunks} passages`}>
            <button type="button" className="es-btn es-btn-sm es-btn-quiet"
              onClick={() => void act(() => post(`${apiBase}/documents/delete`, { ids: [doc.id], session_id: sessionId, project_id: projectId || "" }))}>
              Delete
            </button>
          </Row>
        ))}
      </Group>

      <Group title="Document search settings" description="How uploaded documents are searched. Turn document search on in Memory.">
        <Row label="Rerank results"><Toggle checked={asBool(s.doc_rerank_enabled)} onChange={(v) => save({ doc_rerank_enabled: v })} label="Rerank" /></Row>
        <Row label="Graph expansion" help="Also pull in passages about related names."><Toggle checked={asBool(s.doc_graph_enabled)} onChange={(v) => save({ doc_graph_enabled: v })} label="Graph expansion" /></Row>
        <Row label="Largest upload (MB)">
          <TextField type="number" value={s.doc_upload_max_mb ?? 25} onCommit={(v) => save({ doc_upload_max_mb: num(v, 25) })} />
        </Row>
        <Row label="Context per answer (characters)">
          <TextField type="number" value={s.doc_context_max_chars ?? 6000} onCommit={(v) => save({ doc_context_max_chars: num(v, 6000) })} />
        </Row>
      </Group>

      <Group title="Obsidian sync" description="Optional: copy memories to and from an Obsidian vault connected to this project. EchoSpeak's memory stays the source of truth.">
        {projectId ? (
          <Row label={obsidian.status || "Check what would change first."}>
            <button type="button" className="es-btn es-btn-sm" disabled={obsidian.busy} onClick={() => void obsidianPlan()}>Check</button>
            <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={obsidian.busy || !obsidian.plan} onClick={() => void obsidianApply("export")}>Export</button>
            <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={obsidian.busy || !obsidian.plan} onClick={() => void obsidianApply("import")}>Import</button>
          </Row>
        ) : (
          <Row label={<span className="st-muted">Open a chat in a project with a connected vault to sync.</span>} />
        )}
      </Group>
    </>
  );
}

function MemoryText({ memory, onSave }: { memory: Memory; onSave(text: string): void }) {
  const [editing, setEditing] = useState(false);
  if (!editing) {
    return (
      <button type="button" className="st-memory-text" title="Edit" onClick={() => setEditing(true)}>
        {memory.text}
      </button>
    );
  }
  return (
    <TextField
      wide
      value={memory.text}
      onCommit={(text) => {
        setEditing(false);
        if (text.trim() && text !== memory.text) onSave(text.trim());
      }}
    />
  );
}

// ── Connections, skills, MCP ────────────────────────────────────────────

export type McpApproval = { name: string; approval: string; detail: string; message: string };

type McpVerb = "approve" | "reconnect";

export async function sendMcpAction(apiBase: string, name: string, verb: McpVerb): Promise<void> {
  const res = await fetch(`${apiBase}/lean/mcp/${encodeURIComponent(name)}/${verb}`, { method: "POST" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(String(data?.detail || `${verb === "approve" ? "Approval" : "Starting it"} failed (${res.status})`));
}

export function McpServerRow({ item, busy, onAct }: { item: McpApproval; busy: boolean; onAct(verb: McpVerb): void }) {
  const why: Record<string, string> = { new: "New server", changed: "How it starts changed", tools_changed: "Its tools changed", stopped: "Stopped by itself" };
  return (
    <Row
      label={<span><b>{item.name}</b> · {why[item.approval] || "Needs review"}</span>}
      help={item.approval === "stopped" ? item.message : item.detail}>
      {item.approval === "stopped" ? (
        <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy} onClick={() => onAct("reconnect")}>
          {busy ? "Starting…" : "Start again"}
        </button>
      ) : (
        <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy} onClick={() => onAct("approve")}>
          {busy ? "Approving…" : "Approve"}
        </button>
      )}
    </Row>
  );
}

/** MCP servers waiting for the owner (backend: agent/mcp_trust.py): new, launch settings changed, tools changed, or
 *  stopped by themselves too often to be started again without asking. */
function McpApprovals({ apiBase }: { apiBase: string }) {
  const [items, setItems] = useState<McpApproval[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/lean/mcp/approvals`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      setItems(Array.isArray(data?.items) ? data.items : []);
    } catch {
      setItems([]);
    }
  }, [apiBase]);
  useEffect(() => { void load(); }, [load]);
  const act = async (name: string, verb: McpVerb) => {
    setBusy(name);
    setError("");
    try {
      await sendMcpAction(apiBase, name, verb);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };
  if (!items.length && !error) return null;
  return (
    <>
      {items.map((item) => (
        <McpServerRow key={item.name} item={item} busy={busy === item.name} onAct={(verb) => void act(item.name, verb)} />
      ))}
      {error ? <Row label={<span className="st-muted">{error}</span>} /> : null}
    </>
  );
}

type McpSignIn = { name: string; running: boolean; state: "needed" | "signing_in" | "signed_in" | "failed"; url?: string; error?: string };

/** Hosted MCP servers that need you to sign in (backend: agent/mcp_oauth.py). Tokens stay encrypted on this PC. */
function McpSignIns({ apiBase }: { apiBase: string }) {
  const [items, setItems] = useState<McpSignIn[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/lean/mcp/signin`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      setItems(Array.isArray(data?.items) ? data.items : []);
    } catch {
      setItems([]);
    }
  }, [apiBase]);
  useEffect(() => { void load(); }, [load]);
  // While a browser sign-in is open, check back every two seconds.
  const waiting = items.some((item) => item.state === "signing_in");
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [waiting, load]);
  const post = async (name: string, verb: "signin" | "signout") => {
    setError("");
    try {
      const res = await fetch(`${apiBase}/lean/mcp/${encodeURIComponent(name)}/${verb}`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(data?.detail || `Request failed (${res.status})`));
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  if (!items.length && !error) return null;
  const help: Record<McpSignIn["state"], string> = {
    needed: "This server needs you to sign in before Echo can use it.",
    signing_in: "Finish signing in in your browser. This page updates when you're done.",
    signed_in: "Signed in. Echo refreshes the sign-in by itself.",
    failed: "Sign-in didn't finish.",
  };
  return (
    <>
      {items.map((item) => (
        <Row key={item.name} label={<span><b>{item.name}</b> · {item.state === "signed_in" ? "Signed in" : item.state === "signing_in" ? "Signing in…" : "Sign-in needed"}</span>}
          help={item.state === "failed" && item.error ? `${help.failed} ${item.error}` : help[item.state]}>
          <div className="st-inline-actions">
            {item.state === "signing_in" && item.url ? <a className="es-btn es-btn-sm" href={item.url} target="_blank" rel="noreferrer">Open sign-in page</a> : null}
            {item.state === "signed_in"
              ? <button type="button" className="es-btn es-btn-sm" onClick={() => void post(item.name, "signout")}>Sign out</button>
              : item.state !== "signing_in" ? <button type="button" className="es-btn es-btn-sm es-btn-primary" onClick={() => void post(item.name, "signin")}>Sign in</button> : null}
          </div>
        </Row>
      ))}
      {error ? <Row label={<span className="st-muted">{error}</span>} /> : null}
    </>
  );
}

type RemoteAgent = { name: string; url: string; fingerprint: string; has_token?: boolean; skills?: string[]; description?: string };

/** Other agents Echo may ask (backend: agent/a2a_trust.py). Only agents whose signed card you confirmed. */
function RemoteAgents({ apiBase }: { apiBase: string }) {
  const [items, setItems] = useState<RemoteAgent[]>([]);
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [checked, setChecked] = useState<RemoteAgent | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/lean/a2a/agents`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      setItems(Array.isArray(data?.items) ? data.items : []);
    } catch {
      setItems([]);
    }
  }, [apiBase]);
  useEffect(() => { void load(); }, [load]);
  const call = async (path: string, init: RequestInit) => {
    const res = await fetch(`${apiBase}/lean/a2a/agents${path}`, init);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(String(data?.detail || `Request failed (${res.status})`));
    return data;
  };
  const run = async (step: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try { await step(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return (
    <>
      {items.map((agent) => (
        <Row key={agent.url} label={<span><b>{agent.name}</b> · <span className="st-muted">{agent.url}</span></span>}
          help={`Key fingerprint ${agent.fingerprint.slice(0, 16)}…${agent.has_token ? " · token saved" : ""}. Echo asks you before every message it sends.`}>
          <button type="button" className="es-btn es-btn-sm" disabled={busy}
            onClick={() => void run(async () => { await call(`?url=${encodeURIComponent(agent.url)}`, { method: "DELETE" }); await load(); })}>Remove</button>
        </Row>
      ))}
      <Row label="Add an agent" help="Its address. Echo checks that its card is signed by a key it publishes, then shows you that key's fingerprint to confirm." stack>
        <TextField wide mono value={url} placeholder="https://agent.example.com" onCommit={(v) => { setUrl(v.trim()); setChecked(null); }} />
        <SecretField isSet={Boolean(token)} onCommit={(v) => setToken(v)} />
        <div className="st-inline-actions">
          <button type="button" className="es-btn es-btn-sm" disabled={busy || !url}
            onClick={() => void run(async () => setChecked(await call("/inspect", json({ url }))))}>Check</button>
        </div>
      </Row>
      {checked ? (
        <Row label={<span><b>{checked.name}</b> wants to be trusted</span>}
          help={`Key fingerprint: ${checked.fingerprint}. Compare it with what the agent's owner gave you.${checked.skills?.length ? ` Skills: ${checked.skills.join(", ")}.` : ""}`}>
          <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy}
            onClick={() => void run(async () => { await call("", json({ url, fingerprint: checked.fingerprint, token })); setChecked(null); setUrl(""); setToken(""); await load(); })}>Trust</button>
        </Row>
      ) : null}
      {error ? <Row label={<span className="st-muted">{error}</span>} /> : null}
    </>
  );
}

type SuggestionSetting = { name: string; secret?: boolean; required?: boolean; default?: string; about?: string };
type Suggestion = {
  id: string; title: string; summary: string; publisher: string; version: string; server_name: string;
  launch: { command?: string; args?: string[]; url?: string }; settings: SuggestionSetting[];
  needs: string[]; missing: string[]; steps: string[]; watch_out: string[]; homepage: string; reason: string;
};

/** Connections an agent suggested (backend: agent/integrations.py). Nothing runs until approved here;
 * keys are typed here only and stored encrypted like every MCP secret. */
function ConnectionSuggestions({ apiBase }: { apiBase: string }) {
  const [items, setItems] = useState<Suggestion[]>([]);
  const [values, setValues] = useState<Record<string, Record<string, string>>>({});
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const load = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/lean/integrations/proposals`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      setItems(Array.isArray(data?.items) ? data.items : []);
    } catch {
      setItems([]);
    }
  }, [apiBase]);
  useEffect(() => { void load(); }, [load]);
  const act = async (item: Suggestion, verb: "approve" | "dismiss") => {
    setBusy(item.id);
    setMessage("");
    try {
      const res = await fetch(`${apiBase}/lean/integrations/proposals/${encodeURIComponent(item.id)}/${verb}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(verb === "approve" ? { values: values[item.id] || {} } : {}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(data?.detail || `Failed (${res.status})`));
      if (verb === "approve") {
        const server = data?.server || {};
        setMessage(server.running
          ? `${item.title} is connected with ${server.tool_count || 0} tools. Ask Echo to check it.`
          : `${item.title} was added but isn't running yet${server.last_error ? `: ${server.last_error}` : ""}. Ask Echo to check it.`);
      }
      setValues((current) => ({ ...current, [item.id]: {} }));
      await load();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };
  if (!items.length && !message) return null;
  return (
    <>
      {items.map((item) => {
        const runs = item.launch.url || [item.launch.command, ...(item.launch.args || [])].filter(Boolean).join(" ");
        const typed = values[item.id] || {};
        const missingRequired = item.settings.some((s) => s.required && !s.default && !String(typed[s.name] || "").trim());
        return (
          <div key={item.id} className="st-suggestion">
            <Row stack
              label={<span><b>{item.title}</b> · suggested by Echo</span>}
              help={
                <>
                  {item.reason ? <div>For: {item.reason}</div> : null}
                  <div>{item.publisher}{item.version ? ` · version ${item.version}` : ""}</div>
                  <div className="is-mono">Runs: {runs}</div>
                  {item.needs.length ? <div>Needs: {item.needs.join(", ")}{item.missing.length ? ` (not installed: ${item.missing.join(", ")})` : ""}</div> : null}
                  {item.steps.length ? <ol>{item.steps.map((s) => <li key={s}>{s}</li>)}</ol> : null}
                  {item.watch_out.map((w) => <div key={w}>Watch out: {w}</div>)}
                  {item.homepage ? <div><a href={item.homepage} target="_blank" rel="noreferrer">Project page</a></div> : null}
                </>
              }
            />
            {item.settings.map((s) => (
              <Row key={s.name} label={<span className="is-mono">{s.name}{s.required ? "" : " (optional)"}</span>} help={s.about}>
                <input
                  className="st-input is-wide is-mono"
                  type={s.secret ? "password" : "text"}
                  aria-label={s.name}
                  value={typed[s.name] || ""}
                  placeholder={s.default || (s.secret ? "Paste key" : "")}
                  onChange={(e) => setValues((current) => ({ ...current, [item.id]: { ...typed, [s.name]: e.target.value } }))}
                />
              </Row>
            ))}
            <Row label="">
              <button type="button" className="es-btn es-btn-sm" disabled={busy === item.id} onClick={() => void act(item, "dismiss")}>
                Not now
              </button>
              <button type="button" className="es-btn es-btn-sm es-btn-primary" disabled={busy === item.id || missingRequired}
                title={missingRequired ? "Fill in the required settings first" : undefined}
                onClick={() => void act(item, "approve")}>
                {busy === item.id ? "Connecting…" : "Approve and connect"}
              </button>
            </Row>
          </div>
        );
      })}
      {message ? <Row label={<span className="st-muted">{message}</span>} /> : null}
    </>
  );
}

/** The logo id for a settings card: "connection:github" → "github", "mcp:Notion" → "notion". */
function brandId(card: any): string {
  return String(card?.id || card?.name || "").replace(/^(connection|mcp|skill):/, "").toLowerCase().replace(/[^a-z0-9_-]/g, "");
}

export function ConnectionsPage({ s, save, apiBase, sessionId, projectId }: { s: SettingsMap; save: Save; apiBase: string; sessionId: string; projectId: string }) {
  const [cards, setCards] = useState<any[] | null>(null);
  const [providers, setProviders] = useState<any[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    if (!sessionId) {
      setCards([]);
      return;
    }
    try {
      const q = new URLSearchParams({ session_id: sessionId, project_id: projectId });
      const [catalog, connections] = await Promise.all([
        fetch(`${apiBase}/settings/catalog?${q}`).then((r) => r.json()),
        fetch(`${apiBase}/connections/catalog?${q}`).then((r) => r.json()),
      ]);
      setCards(Array.isArray(catalog.cards) ? catalog.cards : []);
      setProviders(Array.isArray(connections.items) ? connections.items : []);
      setError("");
    } catch (err) {
      setCards([]);
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [apiBase, sessionId, projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError("");
    try {
      await fn();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };

  const connectionAction = (provider: any, action: "connect" | "probe" | "reconnect" | "disable" | "disconnect") =>
    run(String(provider?.connection?.id || provider?.id), async () => {
      const connection = provider.connection;
      const body = { session_id: sessionId, project_id: projectId, expected_revision: connection?.revision };
      if (action === "connect") {
        if (provider.id !== "obsidian") throw new Error(`${provider.name} sign-in isn't available yet.`);
        if (!isDesktopRuntime()) throw new Error("Connect local folders from the EchoSpeak desktop app.");
        const vaultPath = await pickDesktopConnectionFolder(provider.name);
        if (!vaultPath) return;
        return post(`${apiBase}/connections/authorize`, {
          provider_id: provider.id, session_id: sessionId, project_id: projectId, display_name: provider.name,
          configuration: { vault_path: vaultPath }, credentials: {}, allow_global: false,
        });
      }
      if (action === "disconnect") {
        const q = new URLSearchParams({ session_id: sessionId, project_id: projectId, expected_revision: String(connection.revision) });
        const response = await fetch(`${apiBase}/connections/${encodeURIComponent(connection.id)}?${q}`, { method: "DELETE" });
        if (!response.ok) throw new Error(`Disconnect failed (${response.status})`);
        return;
      }
      return post(`${apiBase}/connections/${encodeURIComponent(connection.id)}/${action}`, body);
    });

  const toggleCapability = (connection: any, capability: any) =>
    run(String(connection.id), async () => {
      const response = await fetch(`${apiBase}/connections/${encodeURIComponent(connection.id)}/capabilities/${encodeURIComponent(capability.id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, project_id: projectId, expected_revision: connection.revision, enabled: !capability.enabled }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(String(data?.detail || `Update failed (${response.status})`));
    });

  const byCategory = (category: string) => (cards || []).filter((c) => c.category === category);
  const tone = (card: any): "ok" | "warn" | "err" | "idle" =>
    card.ready ? "ok" : card.status === "disabled" ? "idle" : card.issue ? "warn" : "idle";

  const summary = [
    { key: "connections", label: "Connections", noun: "connected" },
    { key: "skills", label: "Skills", noun: "ready" },
    { key: "mcp", label: "MCP servers", noun: "running" },
  ].map((kind) => ({ ...kind, total: byCategory(kind.key).length, ready: byCategory(kind.key).filter((c) => c.ready).length }));
  /** The app's logo (or a letter tile), then the name and its status. */
  const nameOf = (card: any) => (
    <span className="st-conn-name">
      <BrandMark id={brandId(card)} name={String(card.name || "?")} size={24} />
      <span>{card.name}</span>
      <Status tone={tone(card)}>{card.status_label}</Status>
    </span>
  );
  // Accounts that are connected, plus Obsidian (a local folder). Apps without a working
  // sign-in here are added from "Add apps" above instead.
  const accountCards = byCategory("connections").filter((card) => {
    const provider = providers.find((p) => `connection:${p.id}` === card.id || p.id === card.id);
    return provider?.connection || provider?.id === "obsidian";
  });

  return (
    <>
      {error ? <Group><Row label={<Status tone="err">{error}</Status>} /></Group> : null}
      <div className="st-conn-summary">
        {summary.map((item) => (
          <div key={item.key}>
            <strong>{cards === null ? "…" : item.total ? `${item.ready}/${item.total}` : "0"}</strong>
            <span>{item.label}{item.total ? ` ${item.noun}` : ""}</span>
            <i className="st-conn-meter" aria-hidden><b style={{ width: `${item.total ? (item.ready / item.total) * 100 : 0}%` }} /></i>
          </div>
        ))}
      </div>
      <ConnectorGallery apiBase={apiBase} />
      <Group
        title="Accounts and folders"
        description={projectId ? "Accounts and local folders agents can use in this project." : "Open a chat in a project to connect a local folder, such as an Obsidian vault, to it."}
        action={<button type="button" className="es-btn es-btn-sm es-btn-quiet" onClick={() => void load()}>Refresh</button>}
      >
        {cards === null ? <Row label="Loading…" /> : null}
        {cards !== null && !accountCards.length ? <Row label={<span className="st-muted">Nothing connected to this project yet.</span>} /> : null}
        {accountCards.map((card) => {
          const provider = providers.find((p) => `connection:${p.id}` === card.id || p.id === card.id);
          const connection = provider?.connection;
          const key = String(connection?.id || provider?.id || card.id);
          const reconnect = card.status === "reconnect_required" || connection?.authentication === "expired";
          return (
            <React.Fragment key={card.id}>
              <Row label={nameOf(card)} help={card.issue || card.description}>
                {connection && projectId ? (
                  <>
                    <button type="button" className="es-btn es-btn-sm" disabled={busy === key} onClick={() => void connectionAction(provider, reconnect ? "reconnect" : "probe")}>{reconnect ? "Reconnect" : "Check"}</button>
                    <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={busy === key} onClick={() => void connectionAction(provider, connection.enabled ? "disable" : "reconnect")}>{connection.enabled ? "Disable" : "Enable"}</button>
                    <button type="button" className="es-btn es-btn-sm es-btn-quiet" disabled={busy === key}
                      onClick={() => window.confirm(`Disconnect ${card.name}?`) && void connectionAction(provider, "disconnect")}>Disconnect</button>
                  </>
                ) : provider?.id === "obsidian" && projectId ? (
                  <button type="button" className="es-btn es-btn-sm" disabled={busy === key} onClick={() => void connectionAction(provider, "connect")}>Connect</button>
                ) : null}
              </Row>
              {connection && projectId
                ? (card.capabilities || []).map((capability: any) => (
                    <Row key={`${card.id}:${capability.id}`} label={<span className="st-indent">{capability.label || capability.id}</span>} help={capability.access}>
                      <Toggle checked={Boolean(capability.enabled)} disabled={busy === key || capability.available === false} onChange={() => void toggleCapability(connection, capability)} label={capability.label || capability.id} />
                    </Row>
                  ))
                : null}
            </React.Fragment>
          );
        })}
      </Group>
      <Group title="Skills" description="Installed workflow packages and whether the tools they need are reachable.">
        {cards !== null && !byCategory("skills").length ? <Row label={<span className="st-muted">No skills installed.</span>} /> : null}
        {byCategory("skills").map((card) => (
          <Row key={card.id} label={nameOf(card)} help={card.issue || `${card.capabilities?.length || 0} tools`} />
        ))}
      </Group>
      <Group title="Other agents (A2A)" description="AI agents Echo may ask for help, such as another EchoSpeak. Only agents whose signed card you confirm here; their answers count as outside content.">
        <RemoteAgents apiBase={apiBase} />
      </Group>
      <Group title="MCP servers" description="Servers listed in settings.json under mcp_servers, and the tools they provide. A new or changed server waits for your approval before it runs, and so does any connection Echo suggests.">
        <ConnectionSuggestions apiBase={apiBase} />
        <McpApprovals apiBase={apiBase} />
        <McpSignIns apiBase={apiBase} />
        <Row label="Sign-in client document" help="Optional. The HTTPS address where you host docs/oauth/echospeak-client.json (its client_id must be that same address). Servers that support it then skip registering EchoSpeak. Leave empty to register automatically." stack>
          <TextField wide mono value={s.mcp_oauth_client_metadata_url || ""} placeholder="https://example.com/oauth/echospeak-client.json" onCommit={(v) => save({ mcp_oauth_client_metadata_url: v.trim() })} />
        </Row>
        {cards !== null && !byCategory("mcp").length ? <Row label={<span className="st-muted">No MCP servers configured.</span>} /> : null}
        {byCategory("mcp").map((card) => (
          <Row key={card.id} label={nameOf(card)} help={card.issue || card.detail} />
        ))}
      </Group>
    </>
  );
}
