import React, { useEffect, useState } from "react";
import type { ArtifactSummary } from "../lean/Pages";
import { request } from "../projects/model";
import { ArtifactKindIcon, ARTIFACT_KIND_LABEL, type OpenArtifact } from "../widgets/ArtifactPanel";
import type { ObservationRef } from "../widgets/types";
import { WorkbenchIcon } from "./icons";
import { useWorkbench } from "./store";

/** What this chat made. ``saved`` changes when a new version is saved, so the list is read again. */
export function ResultsPanel({ apiBase, sessionId, active, saved, observation, onArtifact }: {
  apiBase: string; sessionId: string; active: boolean; saved: OpenArtifact | null; observation?: ObservationRef | null;
  onArtifact(id: string): void;
}) {
  const [items, setItems] = useState<ArtifactSummary[] | null>(null);
  const [error, setError] = useState("");
  const project = useWorkbench(state => state.context.project_id);
  const open = useWorkbench(state => state.open);
  useEffect(() => { setItems(null); setError(""); }, [sessionId]);
  useEffect(() => {
    if (!active || !sessionId) return;
    let live = true;
    request<{ items: ArtifactSummary[] }>(`${apiBase}/lean/artifacts?session_id=${encodeURIComponent(sessionId)}`)
      .then(value => { if (live) { setItems((value.items || []).slice().sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0))); setError(""); } })
      .catch(err => { if (live) setError(err instanceof Error ? err.message : "The results could not be read."); });
    return () => { live = false; };
  }, [active, apiBase, sessionId, saved]);
  return <div className="rs">
    <h3 className="rs-title">Made in this chat</h3>
    {error ? <p className="wb-error" role="alert">{error}</p> : null}
    {items?.length ? <ul className="rs-list">{items.map(item => <li key={item.id}>
      <button type="button" className="rs-row" onClick={() => onArtifact(item.id)}>
        <span className="rs-icon"><ArtifactKindIcon kind={item.kind} /></span>
        <span className="rs-text"><strong>{item.title || "Untitled"}</strong><small>{ARTIFACT_KIND_LABEL[item.kind] || "File"} · version {item.version}</small></span>
        <span className="rs-open">Open</span>
      </button></li>)}</ul>
      : items && !error ? <p className="rs-empty">Nothing yet. Pages, documents and pictures made in this chat appear here.</p> : null}
    {observation ? <><h3 className="rs-title">Picture of your screen</h3><ul className="rs-list"><li>
      <button type="button" className="rs-row" onClick={() => open("screen")}><span className="rs-icon"><WorkbenchIcon kind="screen" /></span>
        <span className="rs-text"><strong>The picture you opened</strong></span><span className="rs-open">Open</span></button></li></ul></> : null}
    {project ? <><h3 className="rs-title">In the project folder</h3><ul className="rs-list"><li>
      <button type="button" className="rs-row" onClick={() => open("diff")}><span className="rs-icon"><WorkbenchIcon kind="diff" /></span>
        <span className="rs-text"><strong>Changed files</strong><small>Check and save changes</small></span><span className="rs-open">Open</span></button></li></ul></> : null}
  </div>;
}
