import React, { useCallback, useEffect, useState } from "react";
import { Group, Row, Toggle } from "../settings/controls";
import type { SettingsMap } from "../settings/useSettings";
import { creationRequest, gb, type PicturesStatus } from "./api";

/** Pictures made on this PC (preview, off by default): what it needs, one download, and how that is going. */
export function LocalPictures({ s, save, apiBase }: { s: SettingsMap; save(patch: SettingsMap): Promise<void>; apiBase: string }) {
  const [pictures, setPictures] = useState<PicturesStatus | null>(null);
  const [error, setError] = useState("");
  const on = Boolean(s.local_pictures_enabled);
  const send = useCallback(async (path: string, body?: unknown) => {
    try { setPictures(await creationRequest(apiBase, `/creations/pictures${path}`, path ? "POST" : "GET", body)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [apiBase]);
  useEffect(() => { void send(""); }, [send, on]);
  const running = Boolean(pictures?.install.running);
  useEffect(() => { if (!running) return; const timer = setInterval(() => void send(""), 1500); return () => clearInterval(timer); }, [running, send]);
  const install = pictures?.install;
  return <Group title="Pictures on this PC (preview)" description="Echo makes the picture itself. Free, and nothing is uploaded. While it works, the chat model steps aside. Requests are checked, but finished pictures aren't checked yet, so this is off until you turn it on.">
    <Row label="Make pictures on this PC"><Toggle label="Make pictures on this PC" checked={on} onChange={value => void save({ local_pictures_enabled: value })} /></Row>
    {on && pictures && !pictures.supported && <p role="status">{pictures.reason}</p>}
    {on && pictures?.supported && install && pictures.models.map(m => {
      const busy = running && install.model === m.id;
      return <Row key={m.id} label={m.label} help={<>By {m.maker}. {m.license.summary} <a href={m.license.url} target="_blank" rel="noreferrer">{m.license.name}</a>{!m.installed && <><br />Download: {gb(m.download_bytes)} GB. You have {gb(pictures.free_bytes)} GB free.</>}</>}>
        {m.installed ? <span>Ready</span>
          : busy ? <button className="es-btn es-btn-sm" onClick={() => void send("/cancel")}>Stop</button>
          : <button className="es-btn es-btn-sm" disabled={running} onClick={() => void send("/install", { model: m.id })}>{install.stopped && install.model === m.id ? "Continue" : "Download"}</button>}
      </Row>;
    })}
    {running && install && <><progress max={install.total || 1} value={install.downloaded} aria-label="Picture maker download" /><p role="status">Downloading the picture maker: {gb(install.downloaded)} of {gb(install.total)} GB</p></>}
    {(error || (!running && install?.error)) && <p role="alert">{error || install?.error}</p>}
  </Group>;
}
