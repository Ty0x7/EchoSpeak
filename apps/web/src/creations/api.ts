export async function creationRequest(base: string, path: string, method = "GET", body?: unknown) {
  const response = await fetch(`${base}${path}`, { method, headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Request failed (${response.status})`);
  }
  return response.json();
}
export type CreationAsset = { id: string; name: string; media_kind: "image" | "video"; prompt: string; provider: string; model: string; session_id: string; archived: boolean; settings?: { input_asset_ids?: string[] } };
export type CreationJob = { id: string; status: string; prompt: string; error: string; provider_id: string; provider_job_id?: string; error_code?: string; detail?: string; progress?: number; cancellation_requested: boolean };
/** GET /creations/pictures: pictures made on this PC (agent/local_images.py). */
export type PictureModel = { id: string; label: string; maker: string; installed: boolean; recommended: boolean; tested: boolean; fits: string; download_bytes: number; removable_bytes: number; license: { name: string; url: string; summary: string; confirm: string; notice: string; page: string; policy: string; copy: string } };
export type PicturesStatus = { enabled: boolean; supported: boolean; reason: string; current: string; free_bytes: number; install: { running: boolean; model: string; downloaded: number; total: number; error: string; stopped: boolean }; models: PictureModel[]; loras: PictureLora[]; found_loras: { path: string; name: string; size_bytes: number; trigger: string }[] };
export type PictureLora = { id: string; name: string; path: string; on: boolean; strength: number; trigger: string; size_bytes: number; missing: boolean };
export const gb = (bytes: number) => (bytes / 1e9).toFixed(1);
