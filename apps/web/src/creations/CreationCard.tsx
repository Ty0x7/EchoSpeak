import React, { useEffect, useState } from "react";
import { creationRequest, gb, type CreationAsset, type CreationJob, type PicturesStatus } from "./api";
import "./creations.css";

export function CreationPreview({ asset, apiBase }: { asset: CreationAsset; apiBase: string }) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl = "";
    setUrl(""); setError("");
    void fetch(`${apiBase}/creations/assets/${encodeURIComponent(asset.id)}/content`, { signal: controller.signal })
      .then(async response => { if (!response.ok) throw new Error("Media file unavailable"); return response.blob(); })
      .then(blob => { if (!controller.signal.aborted) { objectUrl = URL.createObjectURL(blob); setUrl(objectUrl); } })
      .catch(e => { if (!controller.signal.aborted) setError(String(e.message)); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [apiBase, asset.id]);
  return <div className="creation-preview">
    {error ? <p role="alert">{error}</p> : !url ? <p>Loading media…</p> : asset.media_kind === "video"
      ? <video src={url} controls preload="metadata" aria-label={asset.prompt || asset.name} />
      : <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={asset.prompt || asset.name} loading="lazy" /></a>}
    {url && <a className="es-btn es-btn-sm" href={url} download={asset.name.endsWith(asset.media_kind === "video" ? ".mp4" : ".png") ? asset.name : asset.name + (asset.media_kind === "video" ? ".mp4" : ".png")}>Download {asset.media_kind}</a>}
  </div>;
}

export function CreationCard({ id, apiBase }: { id: string; apiBase: string }) {
  const [revision, setRevision] = useState(0);
  const [job, setJob] = useState<CreationJob | null>(null);
  const [assets, setAssets] = useState<CreationAsset[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let disposed = false, timer = 0;
    const refresh = async () => {
      try {
        const data = await creationRequest(apiBase, `/creations/jobs/${encodeURIComponent(id)}`);
        if (disposed) return;
        setJob(data.job); setAssets(data.assets); setError("");
        if (["queued", "running"].includes(data.job.status)) timer = window.setTimeout(refresh, data.job.provider_id === "echo-local" ? 1000 : 3000);
      } catch (e) { if (!disposed) { setError(e instanceof Error ? e.message : String(e)); timer = window.setTimeout(refresh, 10000); } }
    };
    void refresh();
    return () => { disposed = true; clearTimeout(timer); };
  }, [apiBase, id, revision]);
  if (job?.provider_id === "echo-local") return <LocalPicture job={job} assets={assets} error={error} apiBase={apiBase} onChange={() => setRevision(v => v + 1)} />;
  return <article className="creation-card">
    <strong>Creation · {job?.status || "Loading"}</strong>
    {job && <p>{job.prompt}</p>}
    {(error || job?.error) && <p role="alert">{error || job?.error}</p>}
    {job?.status === "failed" && job.provider_job_id && ["gemini-video", "minimax-video", "comfyui-local"].includes(job.provider_id) && <button className="es-btn es-btn-sm" onClick={() => void creationRequest(apiBase, `/creations/jobs/${encodeURIComponent(id)}/recover`, "POST").then(() => setRevision(v => v + 1)).catch(e => setError(e.message))}>Reconnect to existing job</button>}
    {assets.map(asset => <CreationPreview key={asset.id} asset={asset} apiBase={apiBase} />)}
    {job && ["queued", "running"].includes(job.status) && <button className="es-btn es-btn-sm" onClick={() => void creationRequest(apiBase, `/creations/jobs/${encodeURIComponent(id)}/cancel`, "POST").then(data => setError(data.detail)).catch(e => setError(e.message))}>Stop waiting</button>}
    <small>Saved in Creations when complete. Cloud jobs may continue and incur charges after stopping.</small>
  </article>;
}

/** A picture made on this PC: the one question before the first download, then progress, Stop and the result. */
function LocalPicture({ job, assets, error, apiBase, onChange }: { job: CreationJob; assets: CreationAsset[]; error: string; apiBase: string; onChange(): void }) {
  const [pictures, setPictures] = useState<PicturesStatus | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [later, setLater] = useState(false);
  const asking = job.error_code === "needs_download";
  const working = ["queued", "running"].includes(job.status);
  useEffect(() => {
    if (!asking) return;
    let disposed = false;
    creationRequest(apiBase, "/creations/pictures").then(data => { if (!disposed) setPictures(data); }).catch(e => { if (!disposed) setProblem(e.message); });
    return () => { disposed = true; };
  }, [apiBase, asking]);
  const send = async (action: "start" | "cancel") => {
    setBusy(true); setProblem("");
    try { await creationRequest(apiBase, `/creations/jobs/${encodeURIComponent(job.id)}/${action}`, "POST"); onChange(); }
    catch (e) { setProblem(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const model = pictures?.models.find(m => m.id === pictures.current);
  return <article className="creation-card">
    {asking ? <>
      <strong>I can make that on this PC. I need to download a picture maker first.</strong>
      {model && pictures && <p>{model.label}, by {model.maker}. {model.license.summary}{"\n"}Download: <b>{gb(model.download_bytes)} GB</b>. You have {gb(pictures.free_bytes)} GB free.{"\n"}It comes from GitHub and Hugging Face, and I check every file.{"\n"}Your pictures stay on this PC.</p>}
      {later ? <p role="status">Not now. Ask me again when you want it.</p> : <div className="creation-actions">
        <button className="es-btn es-btn-sm es-btn-primary" disabled={busy || !model} onClick={() => void send("start")}>Download and make my picture</button>
        <button className="es-btn es-btn-sm" onClick={() => setLater(true)}>Not now</button>
      </div>}
    </> : <>
      <strong>{job.status === "completed" ? "Your picture" : working ? "Making your picture" : "No picture"}</strong>
      <p>{job.prompt}</p>
      {working && <>
        <p role="status">{job.detail || "Starting"}</p>
        <div className="creation-actions"><button className="es-btn es-btn-sm" disabled={busy || job.cancellation_requested} onClick={() => void send("cancel")}>{job.cancellation_requested ? "Stopping…" : "Stop"}</button></div>
      </>}
      {job.error && <p role="alert">{job.error}</p>}
      {["failed", "cancelled"].includes(job.status) && job.error_code !== "refused" && <div className="creation-actions"><button className="es-btn es-btn-sm" disabled={busy} onClick={() => void send("start")}>{job.error_code === "download_stopped" ? "Continue" : "Try again"}</button></div>}
      {assets.map(asset => <CreationPreview key={asset.id} asset={asset} apiBase={apiBase} />)}
    </>}
    {(problem || error) && <p role="alert">{problem || error}</p>}
    {job.status === "completed" && <small>Made by AI on this PC. Saved in Creations.</small>}
  </article>;
}
