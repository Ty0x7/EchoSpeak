/** Context length in Settings › Models, for every local app (GET /settings/context-windows).
 *
 * A model served from an EchoSpeak preset (Qwen4, Bonsai) has its window in the preset, and choosing one has to
 * rewrite that preset and restart the service (POST /settings/context-window/preset), exactly as the terminal's
 * /context does. Saving only `local.context_length` changed nothing there and showed a size the server was not
 * serving.
 */
export type WindowChoice = { tokens: number; label: string; note?: string; default?: boolean };
export type WindowInfo = {
  provider?: string; model?: string; configured?: number; saved?: number; served?: number; state?: string;
  preset?: string; choices?: WindowChoice[]; note?: string;
};

export const FALLBACK_WINDOWS = [8192, 16384, 32768, 65536, 131072];
export const kTokens = (n: number): string => `${Math.round(n / 1024)}K`;

export type WindowView = {
  tokens: number[];
  value: number;                 // the size to show as chosen
  preset: boolean;               // choosing rewrites the preset and restarts the model's service
  help: string;
};

export function windowView(info: WindowInfo | null, provider: string, savedLength: number): WindowView {
  const saved = savedLength || 32768;
  const choices = (info?.choices || []).map((c) => c.tokens);
  if (info?.preset) {
    // The preset's own window is what the model is given; the saved number only mirrors it.
    const value = Number(info.configured) || saved;
    const served = Number(info.served) || 0;
    const now = info.state === "served" ? ` The model is serving ${kTokens(served)}.`
      : info.state === "different" ? ` The model is serving ${kTokens(served)}, not the size set in its preset.`
      : " The model isn't loaded right now; it loads at this size with the next message.";
    return {
      tokens: choices.length ? choices : FALLBACK_WINDOWS, value, preset: true,
      help: `Served from an EchoSpeak preset: choosing a size rewrites the preset (a backup is kept) and restarts the model's service.${now}`,
    };
  }
  if (provider === "ollama" && choices.length) {
    const served = Number(info?.served) || 0;
    const now = info?.state === "served" ? ` The model is serving ${kTokens(served)}.`
      : info?.state === "different" ? ` The model is serving ${kTokens(served)}, not the size chosen.`
      : " The chosen size loads with the next message.";
    return {
      tokens: choices, value: saved, preset: false,
      help: `How much of the conversation and the work Echo keeps in view. 32K is the standard; 64K suits coding and long tasks and uses more memory.${now}`,
    };
  }
  return {
    tokens: FALLBACK_WINDOWS, value: saved, preset: false,
    help: "Match what you set in LM Studio. Agents trim old messages to stay inside it.",
  };
}

export type WindowSave =
  | { kind: "preset"; path: string; body: { tokens: number } }
  | { kind: "setting"; patch: { local: { context_length: number } } };

/** What choosing ``tokens`` has to do. */
export function windowSave(view: WindowView, tokens: number): WindowSave {
  if (view.preset) return { kind: "preset", path: "/settings/context-window/preset", body: { tokens } };
  return { kind: "setting", patch: { local: { context_length: tokens } } };
}

/** The Default model row's notice when the saved model isn't one this app lists. Shown, never saved for the owner. */
export function unlistedModelNotice(models: string[] | null, saved: string, providerLabel: string): string {
  if (!models || !models.length || !saved || models.includes(saved)) return "";
  return `The saved model, ${saved}, isn't one ${providerLabel} lists right now. Choose another here, or load it in ${providerLabel}. Nothing was changed.`;
}
