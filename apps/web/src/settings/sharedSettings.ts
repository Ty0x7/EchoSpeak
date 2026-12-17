/** The shared settings list: the words the terminal shows too (apps/backend/settings_schema.py).
 *
 * `settingsSchema.json` is a copy of what the backend serves at GET /settings/schema; `sharedSettings.test.ts` and
 * the backend's tests fail when it differs. A screen may lay a setting out its own way but takes its label,
 * options and help from here, so the app and the terminal never word the same setting differently.
 */
import schema from "./settingsSchema.json";

export type SharedOption = { value: string; label: string; description?: string; hint?: string };
export type SharedSetting = {
  key: string; type: string; label: string; group: string; default: unknown; help?: string; short_label?: string;
  options?: SharedOption[]; requires?: string; surfaces: string[];
};

export const SHARED_SETTINGS = schema.settings as SharedSetting[];

export function shared(key: string): SharedSetting {
  const row = SHARED_SETTINGS.find((r) => r.key === key);
  if (!row) throw new Error(`Not in the shared settings list: ${key}`);
  return row;
}

export const sharedLabel = (key: string): string => shared(key).label;
export const sharedHelp = (key: string): string => shared(key).help || "";
export const sharedOptions = (key: string): SharedOption[] => shared(key).options || [];
export const optionLabel = (key: string, value: string): string => sharedOptions(key).find((o) => o.value === value)?.label || value;
export const optionDescription = (key: string, value: string): string => sharedOptions(key).find((o) => o.value === value)?.description || "";

/** Options for the app's Segmented/Select controls: value, label and the list's hint. */
export const controlOptions = (key: string): { value: string; label: string; hint?: string }[] =>
  sharedOptions(key).map((o) => ({ value: o.value, label: o.label, ...(o.hint ? { hint: o.hint } : {}) }));

/** The permission switches in the list's order, without the master switch. */
export const PERMISSION_ROWS = SHARED_SETTINGS.filter((r) => r.group === "permissions" && r.key !== "enable_system_actions");
