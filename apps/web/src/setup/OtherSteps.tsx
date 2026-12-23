import React, { useCallback, useEffect, useState } from "react";
import { creationRequest } from "../creations/api";
import { ChoiceCards, Group, Row } from "../settings/controls";
import { sharedOptions } from "../settings/sharedSettings";
import type { SettingsMap } from "../settings/useSettings";
import { ThemePicker } from "../theme/ThemePicker";
import { allowed, allowPatch, type Extra } from "./firstStart";

type Save = (patch: SettingsMap) => Promise<void>;
const PRIVACY = sharedOptions("privacy_mode").map(option => ({ value: option.value, title: option.label, body: option.description || "" }));

/** Nothing is saved until a card is clicked, so what someone chose in Settings stays as it is. */
export function AllowStep({ s, save }: { s: SettingsMap; save: Save }) {
  const now = allowed(s);
  const mode = String(s.privacy_mode || "standard");
  return <div className="fs-step">
    <div className="setup-intro"><h3>What may Echo do?</h3><p>These are the safe choices. You can change them any time in Settings.</p></div>
    <Group title="On this PC" description={now === "own" ? "You chose more than this in Settings › Permissions. It stays that way unless you pick a card here." : "Running commands, opening apps and email stay off. They are in Settings › Permissions."}>
      <ChoiceCards value={now} onChange={value => void save(allowPatch(value))} options={[
        { value: "read", title: "Talk, search and read", body: "Echo can chat, search the web and read files. It changes nothing on this PC." },
        { value: "files", title: "Also make and change files", body: "Only in folders Echo may use. It keeps a copy before it changes a file, and asks before deleting one." },
      ]} />
    </Group>
    <Group title="What may leave this PC" description="With a model on this PC, your messages stay here. A web search sends the search words.">
      <ChoiceCards value={mode} options={PRIVACY} onChange={value => void save({ privacy_mode: value })} />
      {s.use_local_models === false && mode !== "standard" ? <p className="fs-note" role="alert">Your cloud model can't answer in this mode. Choose Standard, or go back and pick a model on this PC.</p> : null}
    </Group>
  </div>;
}

function ExtraRow({ row, apiBase, onChanged }: { row: Extra; apiBase: string; onChanged(): void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const working = busy || row.busy;
  const start = async () => {
    setBusy(true); setError("");
    try { await creationRequest(apiBase, row.start.path, "POST", row.start.body); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); onChanged(); }
  };
  const problem = error || row.error;
  return <Row label={row.name} help={<>{row.text}{problem ? <span className="st-err" role="alert"> {problem}</span> : null}</>}>
    {row.on ? <span className="st-ok">On</span> : <button type="button" className="es-btn es-btn-sm" disabled={working} aria-label={`${row.name}: ${row.size_mb ? "download" : "turn on"}`} onClick={() => void start()}>
      {working ? "Getting it ready…" : problem ? "Try again" : row.size_mb ? `Download ${row.size_mb >= 1000 ? `${(row.size_mb / 1000).toFixed(1)} GB` : `${row.size_mb} MB`}` : "Turn on"}</button>}
  </Row>;
}

export function ExtrasStep({ apiBase }: { apiBase: string }) {
  const [rows, setRows] = useState<Extra[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => creationRequest(apiBase, "/onboarding/extras").then(data => { setRows(data.items); setError(""); })
    .catch(e => setError(e instanceof Error ? e.message : String(e))), [apiBase]);
  useEffect(() => { void load(); }, [load]);
  const busy = Boolean(rows?.some(row => row.busy));
  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [busy, load]);
  return <div className="fs-step">
    <div className="setup-intro"><h3>Extras</h3><p>All optional, and all free. They run on this PC. You can find them later in Settings.</p></div>
    {error ? <p role="alert">I couldn't load the extras. You can start chatting and find them in Settings. <button type="button" className="es-btn es-btn-sm" onClick={() => void load()}>Try again</button></p> : null}
    {rows?.length ? <Group>{rows.map(row => <ExtraRow key={row.id} row={row} apiBase={apiBase} onChanged={() => void load()} />)}</Group> : null}
    <Group title="How EchoSpeak looks"><div className="st-row is-stack"><ThemePicker label="Choose how EchoSpeak looks" /></div></Group>
  </div>;
}
