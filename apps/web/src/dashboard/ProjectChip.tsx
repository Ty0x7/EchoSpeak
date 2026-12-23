import React, { useCallback, useRef, useState } from "react";
import { WorkspacePopover } from "../components/WorkspacePopover";
import "./newChat.css";

export type ChipProject = { id: string; name: string; workspace_root?: string; archived?: boolean; git_metadata?: Record<string, any> };

const Chevron = () => <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden><path d="m6 9 6 6 6-6" /></svg>;
const Folder = () => <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M3.5 8V6.500A1.5 1.5 0 0 1 5 5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.500v9A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.500z" /></svg>;

/** What the chip says: the project's name, or the folder's own name for a folder that is no longer a saved project. */
export function chipLabel(project: ChipProject | undefined, folder: string): string {
  return project?.name || folder.trim().replace(/[\\/]+$/, "").split(/[/\\]/).filter(Boolean).pop() || "";
}

/** Where this chat works, in the message box's tool row: the same place before and after the first message. */
export function ProjectChip({ projects, projectId, folder, disabled, onProject, onFolder }: {
  projects: ChipProject[]; projectId: string;
  /** The open chat's folder. It also tells of a folder without a saved project. */
  folder: string; disabled?: boolean;
  /** An empty id means no project. */
  onProject(id: string): Promise<void>; onFolder(): Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const anchor = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => { setOpen(false); setError(""); }, []);
  const run = async (work: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await work(); setOpen(false); anchor.current?.focus(); }
    catch (problem) { setError(problem instanceof Error ? problem.message : "That didn't work. Try again."); setOpen(true); }
    finally { setBusy(false); }
  };
  const project = projects.find(item => item.id === projectId);
  const name = chipLabel(project, folder);
  const branch = project?.git_metadata?.is_repository ? String(project.git_metadata.branch || "") : "";
  const path = project?.workspace_root || folder;
  return (
    <span className="composer-project">
      <button type="button" ref={anchor} className="composer-tool composer-project-pick" disabled={disabled || busy} aria-haspopup="dialog" aria-expanded={open}
        aria-label={`Project: ${name || "none"}`} title={name ? [name, path, branch && `Branch: ${branch}`].filter(Boolean).join("\n") : "Choose a project or folder"}
        onClick={() => { setError(""); setOpen(!open); }}>
        <Folder /><span>{name || "No project"}</span>{name ? null : <Chevron />}
      </button>
      {name ? <button type="button" className="composer-tool composer-project-clear" disabled={disabled || busy}
        aria-label={`Take this chat out of ${name}`} title={`Take this chat out of ${name}`} onClick={() => void run(() => onProject(""))}>
        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden><path d="M6 6l12 12M18 6 6 18" /></svg>
      </button> : null}
      {open ? <WorkspacePopover anchor={anchor} label="Which project?" width={330} onClose={close} className="nc-menu">
        <p>Which project?</p>
        {error ? <p className="nc-error" role="alert">{error}</p> : null}
        <button type="button" disabled={busy} aria-pressed={!name} onClick={() => void run(() => onProject(""))}><span><strong>No project</strong><small>Just a chat</small></span></button>
        {projects.filter(item => !item.archived).map(item => (
          <button key={item.id} type="button" disabled={busy} aria-pressed={item.id === projectId} onClick={() => void run(() => onProject(item.id))}>
            <span className="nc-tile" aria-hidden><Folder /></span>
            <span><strong>{item.name}</strong><small>{item.workspace_root || ""}</small></span>
          </button>
        ))}
        <button type="button" className="nc-last" disabled={busy} onClick={() => void run(onFolder)}><span className="nc-tile" aria-hidden>+</span><span><strong>Choose a folder…</strong><small>It becomes a project</small></span></button>
      </WorkspacePopover> : null}
    </span>
  );
}
