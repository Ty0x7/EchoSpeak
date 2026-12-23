type Run = { id: string; status: string; continued?: boolean };

/** The run to show again when a chat is opened: one that still goes, or one a restart cut off, unless the chat went on since. */
export function runToRecover(items: Run[]): Run | undefined {
  return items.find(item => item.status === "running") || (items[0]?.status === "interrupted" && !items[0].continued ? items[0] : undefined);
}

const RESTARTED = "EchoSpeak restarted during this run";

/** The saved chat already says that a restart cut this run off; the run's own copy of that line would say it twice. */
export const alreadyTold = (message: string, shown: { kind: string; message?: string }[]) =>
  message.startsWith(RESTARTED) && shown.some(item => item.kind === "error" && String(item.message || "").startsWith(RESTARTED));
