/**
 * EchoBench results: the one file to edit when a ranking run is finished. Empty means "not run yet", and the page
 * (EchoBench.tsx) says so everywhere by itself. Nothing here may be typed by hand:
 *
 *   1. Score the judged runs: `python scripts/echobench_v2_score.py --row … --json …` (apps/backend).
 *   2. Commit what it prints as a report under docs/research/.
 *   3. Add one entry per model below: the report's path, and the model's whole line from the report's "By tier" table.
 *
 * The page reads the counts from that line and links each one to the report. evidence.test.ts fails when the report
 * does not hold the line word for word, or when the counts in it do not add up.
 */
export interface ResultLine {
  /** One of MODELS (echobench.ts), by its id. */
  model: string;
  /** A committed file in this repository, such as "docs/research/echobench-first-ranking.md". */
  report: string;
  /** The line as the scorer prints it: | name | runs | T1 | T2 | T3 | T4 | */
  line: string;
}

export const RESULTS: ResultLine[] = [];

export interface Cell {
  passed: number;
  tries: number;
  /** Tasks passed in each run. */
  perRun: number[];
}

export interface Row {
  runs: number;
  /** The scorer's own word for a row with too few runs to rely on. */
  provisional: boolean;
  /** One per level, easy first. A level the model did not run is undefined. */
  levels: (Cell | undefined)[];
}

const CELL = /^(\d+) of (\d+) \(per run (\d+(?:, \d+)*) of \d+(?:\/\d+)*\)$/;

/** Reads a line of the scorer's "By tier" table. It throws on anything it does not know, so a wrong line never shows. */
export function readLine(line: string): Row {
  const [, runs = "", ...cells] = line.trim().replace(/^\||\|$/g, "").split("|").map((part) => part.trim());
  const count = /^(\d+)( \(provisional\))?$/.exec(runs);
  if (!count || cells.length !== 4) throw new Error(`not a line of the scorer's table: ${line}`);
  const levels = cells.map((cell) => {
    if (cell === "–") return undefined;
    const found = CELL.exec(cell);
    if (!found) throw new Error(`not a cell of the scorer's table: ${cell}`);
    return { passed: Number(found[1]), tries: Number(found[2]), perRun: found[3].split(", ").map(Number) };
  });
  return { runs: Number(count[1]), provisional: Boolean(count[2]), levels };
}
