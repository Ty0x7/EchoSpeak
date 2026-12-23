import { useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { fetchWithTimeout, cloudProviders, isLmStudioOnlyLocked, listableProviders } from "../app/runtime";
import type { ProviderInfo, ProviderModelsResponse } from "../app/types";

const PROVIDER_LABELS: Record<string, string> = { lmstudio: "LM Studio", ollama: "Ollama", localai: "LocalAI", vllm: "vLLM" };

/** How long a pick waits for the chat's own model details before it is dropped. */
const PICK_WAIT_MS = 15000;

type Draft = { provider: string; model: string; base_url: string };
/** `before`: what the picker goes back to when the pick can't be applied. */
type Pick = { sessionId: string; before: Draft };

/** The model the active Session uses: provider info, the composer's provider/model picker,
 *  switching, and backend reachability (with slow retries while it is offline). */
export function useProviderSettings({
  apiBase,
  activeThreadIdRef,
  cancelSessionTurn,
}: {
  apiBase: string;
  activeThreadIdRef: MutableRefObject<string>;
  cancelSessionTurn: (sessionId: string, preserveStream?: boolean) => void;
}) {
  const backendRetryRef = useRef<{ attempt: number; timer: number | null }>({ attempt: 0, timer: null });

  const [providerInfo, setProviderInfo] = useState<ProviderInfo | null>(null);
  const [providerModels, setProviderModels] = useState<string[]>([]);
  const [providerDraft, setProviderDraft] = useState<Draft>({
    provider: "",
    model: "",
    base_url: "",
  });
  const lmStudioOnly = useMemo(() => isLmStudioOnlyLocked(providerInfo), [providerInfo]);
  const [providerError, setProviderError] = useState<string | null>(null);
  const [switchingProvider, setSwitchingProvider] = useState(false);
  // The picker says "Loading models…" instead of showing an empty list while a catalog loads.
  const [modelsLoading, setModelsLoading] = useState(false);
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);

  const lastAppliedProviderRef = useRef<{ provider: string; model: string } | null>(null);
  const suppressAutoApplyRef = useRef(true);
  /** The owner's pick, waiting to be applied to the chat it was made in. Nothing else switches a model:
   *  a switch stops the running reply and cancels pending approvals. */
  const pickRef = useRef<Pick | null>(null);
  /** Why the last pick in a chat was not applied. Kept apart from providerError, which every refresh clears. */
  const [pickError, setPickError] = useState<{ sessionId: string; text: string } | null>(null);

  const pickModel = (provider: string, model: string) => {
    setPickError(null);
    if (!lmStudioOnly) {
      const pick = { sessionId: String(activeThreadIdRef.current || ""), before: pickRef.current?.before || providerDraft };
      pickRef.current = pick;
      window.setTimeout(() => { if (pickRef.current === pick) dropPick("Echo didn't answer in time"); }, PICK_WAIT_MS);
    }
    setProviderDraft((d) => ({ ...d, provider, model }));
  };

  const dropPick = (why: string) => {
    const pick = pickRef.current;
    if (!pick) return;
    pickRef.current = null;
    setProviderDraft(pick.before);
    setPickError({ sessionId: pick.sessionId, text: `Model not changed: ${why}. Pick it again.` });
  };

  /** A reply starts in this chat: a pick still waiting must not stop it later. */
  const messageSent = (sessionId: string) => {
    if (pickRef.current?.sessionId === sessionId) dropPick("a message was sent first");
    else setPickError(null);
  };

  /** Show the model a chat already uses. Never switches it, and never replaces a pick still being applied. */
  const seedProviderDraft = (provider?: string, model?: string, baseUrl?: string) => {
    const seeded = (d: Draft) => ({ provider: provider || d.provider, model: model || d.model, base_url: baseUrl || d.base_url });
    const pick = pickRef.current;
    if (pick?.sessionId === String(activeThreadIdRef.current || "")) { pick.before = seeded(pick.before); return; }
    pickRef.current = null;
    setProviderDraft(seeded);
  };

  const scheduleBackendRetry = () => {
    if (backendRetryRef.current.timer != null) return;
    const attempt = backendRetryRef.current.attempt;
    // Backoff is deliberately slow after the initial recovery window. The old
    // six-second ceiling could hammer a failing provider endpoint indefinitely
    // and turn one backend exception into a noisy desktop-wide failure loop.
    const delay = Math.min(30000, Math.round(900 * Math.pow(1.8, attempt)));
    backendRetryRef.current.attempt = Math.min(attempt + 1, 8);
    backendRetryRef.current.timer = window.setTimeout(() => {
      backendRetryRef.current.timer = null;
      refreshProviderInfo({ allowRetry: true });
    }, delay);
  };

  const refreshProviderInfo = async (opts: { allowRetry?: boolean } = {}) => {
    try {
      setProviderError(null);
      const session = String(activeThreadIdRef.current || "default");
      const scope = new URLSearchParams({ session_id: session });
      const resp = await fetchWithTimeout(`${apiBase}/provider?${scope.toString()}`, undefined, 10000);
      if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
      const info = (await resp.json()) as ProviderInfo;
      // Another chat was opened meanwhile: its own answer is on the way, this one is not about it.
      if (session !== String(activeThreadIdRef.current || "default")) return;
      setProviderInfo(info);
      setBackendOnline(true);
      backendRetryRef.current.attempt = 0;
      if (backendRetryRef.current.timer != null) {
        window.clearTimeout(backendRetryRef.current.timer);
        backendRetryRef.current.timer = null;
      }
      lastAppliedProviderRef.current = { provider: info.provider, model: info.model };
      suppressAutoApplyRef.current = false;
      seedProviderDraft(info.provider, info.model, info.base_url ? String(info.base_url) : "");
    } catch (e) {
      setBackendOnline(false);
      const err = e instanceof Error ? e : new Error(String(e));
      const msg = err.message || String(e);
      const aborted = err.name === "AbortError" || msg.toLowerCase().includes("aborted");
      const offline = aborted || msg.includes("Failed to fetch");
      const serverFailure = /\b5\d\d\b/.test(msg);
      const pretty = offline ? "Backend offline" : msg;
      const shouldRetry = Boolean(opts.allowRetry && (offline || serverFailure));
      setProviderError(offline && shouldRetry ? "Backend offline — retrying" : pretty);
      if (shouldRetry) scheduleBackendRetry();
    }
  };

  const modelsRequestRef = useRef(0);
  const modelsProviderRef = useRef("");
  const savedModelRef = useRef<{ provider: string; model: string }>({ provider: "", model: "" });
  const refreshProviderModels = async (provider: string) => {
    const request = ++modelsRequestRef.current;
    setModelsLoading(true);
    try {
      const resp = await fetchWithTimeout(`${apiBase}/provider/models?provider=${encodeURIComponent(provider)}`, undefined, 30000);
      if (!resp.ok) throw new Error(`Could not load models (HTTP ${resp.status})`);
      const data = (await resp.json()) as ProviderModelsResponse;
      if (modelsRequestRef.current !== request) return;
      const models = Array.isArray(data.models) ? data.models : [];
      modelsProviderRef.current = provider;
      savedModelRef.current = { provider, model: String(data.saved_model || "") };
      setProviderModels(models);
      if (cloudProviders.includes(provider)) setProviderError(data.reachable ? null : data.message || "Save an API key in Settings → Models, then refresh.");
      if (!models.length && listableProviders.includes(provider)) {
        const name = PROVIDER_LABELS[provider] || provider;
        setProviderError(`${name} isn't answering. Open ${name}, load a model and start its local server, then pick it again.`);
      } else {
        setProviderError((prev) => (prev && prev.includes("isn't answering") ? null : prev));
      }
    } catch (err) {
      if (modelsRequestRef.current === request) { setProviderModels([]); setProviderError(err instanceof Error ? err.message : String(err)); }
    } finally {
      if (modelsRequestRef.current === request) setModelsLoading(false);
    }
  };

  const applyProviderSwitch = async (next: Draft, pick: Pick) => {
    if (lmStudioOnly) return;
    if (!next.provider) return;
    setSwitchingProvider(true);
    setProviderError(null);
    cancelSessionTurn(String(activeThreadIdRef.current || ""));
    try {
      const body: any = {
        provider: next.provider,
        session_id: String(activeThreadIdRef.current || "default"),
        expected_revision: Number(providerInfo?.binding_revision || 1),
      };
      body.model = next.model || undefined;

      const resp = await fetchWithTimeout(`${apiBase}/provider/switch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!resp.ok) {
        const t = await resp.text();
        throw new Error(t || `${resp.status} ${resp.statusText}`);
      }
      lastAppliedProviderRef.current = { provider: next.provider, model: next.model || "" };
      await refreshProviderInfo();
    } catch (e) {
      setPickError({ sessionId: pick.sessionId, text: e instanceof Error ? e.message : String(e) });
      if (!pickRef.current && pick.sessionId === String(activeThreadIdRef.current || "")) setProviderDraft(pick.before);
      await refreshProviderInfo(); // what the chat really uses now, and the revision the next pick needs
    } finally {
      setSwitchingProvider(false);
    }
  };

  useEffect(() => {
    return () => {
      if (backendRetryRef.current.timer != null) {
        window.clearTimeout(backendRetryRef.current.timer);
        backendRetryRef.current.timer = null;
      }
    };
  }, []);

  useEffect(() => {
    if (backendOnline === false) return;
    if ([...cloudProviders, ...listableProviders].includes(providerDraft.provider)) {
      setProviderModels([]);
      void refreshProviderModels(providerDraft.provider);
      return;
    }
    setProviderModels([]);
  }, [providerDraft.provider, backendOnline]);

  useEffect(() => {
    // Switching providers restores that provider's saved model (kept even when the catalog
    // omits it or can't be reached); only with nothing saved does the first catalog model apply.
    if (modelsProviderRef.current !== providerDraft.provider || providerDraft.model || modelsLoading) return;
    const saved = savedModelRef.current.provider === providerDraft.provider ? savedModelRef.current.model : "";
    const pick = saved || providerModels[0] || "";
    if (pick) setProviderDraft((d) => ({ ...d, model: pick }));
  }, [providerModels, providerDraft.provider, providerDraft.model, modelsLoading]);

  useEffect(() => {
    if (lmStudioOnly) return;
    if (suppressAutoApplyRef.current) return;
    if (switchingProvider) return;
    const pick = pickRef.current;
    if (!pick) return;
    // Still the previous chat's binding: the switch would be refused, so wait for this chat's own.
    if (providerInfo?.session_id && providerInfo.session_id !== (pick.sessionId || "default")) return;

    const next = { provider: providerDraft.provider, model: providerDraft.model, base_url: providerDraft.base_url };
    if ([...cloudProviders, ...listableProviders].includes(next.provider) && !next.model) return;

    const t = window.setTimeout(() => {
      if (pickRef.current !== pick) return;
      pickRef.current = null;
      if (pick.sessionId !== String(activeThreadIdRef.current || "")) return;
      const last = lastAppliedProviderRef.current;
      if (last && last.provider === next.provider && last.model === (next.model || "")) return;
      applyProviderSwitch(next, pick);
    }, next.provider === "llama_cpp" ? 800 : 250);

    return () => window.clearTimeout(t);
  }, [providerDraft, providerInfo, switchingProvider]);

  useEffect(() => {
    const onSettingsSaved = () => {
      void refreshProviderInfo();
      if (providerDraft.provider) void refreshProviderModels(providerDraft.provider);
    };
    window.addEventListener("echospeak:settings-saved", onSettingsSaved);
    return () => window.removeEventListener("echospeak:settings-saved", onSettingsSaved);
  }, [apiBase, providerDraft.provider]);

  const showModelPicker = cloudProviders.includes(providerDraft.provider) || providerModels.length > 0;
  const modelPickerOptions = [...new Set([providerDraft.model, ...providerModels].filter(Boolean))];
  const modelPickerValue = showModelPicker ? providerDraft.model : modelPickerOptions[0];

  return {
    providerInfo, providerModels, setProviderModels, providerDraft, pickModel, messageSent, seedProviderDraft, setProviderError,
    providerError: (pickError?.sessionId === String(activeThreadIdRef.current || "") && pickError.text) || providerError,
    switchingProvider, backendOnline, setBackendOnline, lmStudioOnly,
    refreshProviderInfo,
    showModelPicker, modelPickerOptions, modelPickerValue, modelsLoading,
  };
}
