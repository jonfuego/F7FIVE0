// The Admin > Audio analysis readout. Failed tracks (three failed analyses) are counted apart from
// pending ones; a track with no ready file is not counted at all.
export type AudioProgress = { analyzed: number; total: number; pending: number; failed?: number };

export function audioProgressText(p: AudioProgress): string {
  if (p.total <= 0) return "No music to analyze.";
  const failed = p.failed ?? 0;
  const parts: string[] = [];
  if (p.pending > 0) parts.push(`${p.pending} pending`);
  if (failed > 0) parts.push(`${failed} failed`);
  return `${p.analyzed} of ${p.total} tracks analyzed${parts.length ? ` (${parts.join(", ")})` : ""}`;
}
