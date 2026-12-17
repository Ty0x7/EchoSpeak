// Where commands run, in the words the backend gives (agent/lean/terminal.py where_label), so the app and the TUI match.
export function terminalWhere(info: { label?: string; resolved?: string } | null | undefined): { label: string; sandboxed: boolean } | null {
  const label = String(info?.label || "").trim();
  if (!label) return null;
  return { label, sandboxed: info?.resolved === "bwrap" || info?.resolved === "docker" };
}
