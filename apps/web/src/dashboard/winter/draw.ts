/** The winter scene in big pixels: hills, our tree, a snowman that looks like Echo. One canvas pixel is 2 screen pixels. */
export type Place = { w: number; h: number; boxLeft: number; boxRight: number; boxBottom: number; dark: boolean };
export type Light = { x: number; y: number; size: number; color: string; phase: number };
type Pen = CanvasRenderingContext2D;

const TREE_WIDE = 39, TREE_HIGH = 57;
const GREEN = { light: "#35b277", mid: "#1f8a5b", dark: "#156343" };
const BULBS = ["#ff5a5f", "#ffd166", "#6f9bff", "#ffffff"];
const COLORS: Record<string, string> = { r: "#e5484d", R: "#b4232c", y: "#ffd166", b: "#2f6bff", B: "#1b4fd0", g: "#1f8a5b", G: "#156343", w: "#ffffff", s: "#dbe7ff", l: "#7ea4ff", k: "#0a1020", o: "#7a4a2b" };

const TIERS = [[5, 9, 0, 7], [13, 11, 3, 11], [23, 13, 5, 15], [35, 17, 7, 19]] as const;
/** The widest the tree is, from its middle, anywhere above this row. */
const halfAbove = (row: number) => Math.max(row > 0 ? 3 : 0, ...TIERS.filter(([start]) => row > start).map(([start, rows, from, to]) => from + (to - from) * Math.min(1, (row - start) / (rows - 1))));

/** How big one drawn pixel is and where the tree stands: as big as fits, right of the message box or below it, never behind it. */
export function plan({ w, h, boxLeft, boxRight, boxBottom }: Place) {
  const inside = (x: number, unit: number) => Math.round(Math.max(TREE_WIDE * unit / 2 + 4, Math.min(w - TREE_WIDE * unit / 2 - 4, x)));
  for (let unit = 4; unit > 0; unit--) {
    const high = (TREE_HIGH + 10) * unit, tree = inside(Math.max(w * 0.8, (boxRight + w) / 2), unit), above = Math.ceil((high - (h - boxBottom)) / unit) + 1;
    if (high > h * 0.62 || w < TREE_WIDE * unit * 1.8) continue;
    if (above <= 1 || tree - (halfAbove(above) + 1) * unit >= boxRight) return { unit, tree, snowman: Math.round(Math.max(12 * unit, Math.min(boxLeft / 2, w * 0.17))), room: true };
  }
  return { unit: 1, tree: 0, snowman: 0, room: false };
}
export const ground = (x: number, unit: number) => Math.round(8 + 2.2 * Math.sin(x / unit / 23 + 1) + 1.4 * Math.sin(x / unit / 9)) * unit;

function sprite(pen: Pen, rows: string[], x: number, y: number, unit: number) {
  rows.forEach((row, j) => [...row].forEach((c, i) => { if (COLORS[c]) { pen.fillStyle = COLORS[c]; pen.fillRect(x + i * unit, y + j * unit, unit, unit); } }));
}
const SNOWMAN = [
  "....llllllllll....", "....lwwwwwwwwl....", "....lwwwwwwwwl....", "....lwwkwwkwwl....", "....lwwkwwkwwl....", "....lwwkwwkwwl....", "....lwwwwwwwwl....",
  "...rrrrrrrrrrrr...", "...RrrrrrrrrrrR...", "..llwwwwwwwrrwll..", "o.lwwwwwwwwrrwwl.o", ".olwwwwwwwwRRwwlo.", "..lwwwwwbwwwwwwl..", "..lwwwwwwwwwwwwl..", "..lwwwwwbwwwwwsl..", "..lswwwwwwwwwssl..", "..llllllllllllll..",
];
const GIFT_BLUE = ["...ww.ww...", "....www....", "bbbbbwbbbbb", "bbbbbwbbbbb", "wwwwwwwwwww", "bbbbbwbbbbb", "BBBBBwBBBBB", "BBBBBwBBBBB"];
const GIFT_RED = [".yy.yy.", "..yyy..", "rrryrrr", "yyyyyyy", "rrryrrr", "RRRyRRR"];
const STAR = ["...y...", "...y...", ".yyyyy.", "..yyy..", ".yy.yy."];

/** Everything that stands still. Returns the bulbs, which blink on top of it. */
export function drawStill(pen: Pen, place: Place): Light[] {
  const { w, h, dark } = place, { unit, tree, snowman, room } = plan(place), lights: Light[] = [];
  const box = (x: number, y: number, a: number, b: number, color: string) => { pen.fillStyle = color; pen.fillRect(Math.round(x), Math.round(y), a, b); };
  const far = (x: number) => Math.round(15 + 4 * Math.sin(x / unit / 31 + 4) + 2 * Math.sin(x / unit / 13)) * unit;
  if (room && dark) {   // the tree lights up the snow around it
    const glow = pen.createRadialGradient(tree, h - 26 * unit, 0, tree, h - 26 * unit, 46 * unit);
    glow.addColorStop(0, "rgba(255,209,102,.15)"); glow.addColorStop(1, "rgba(255,209,102,0)"); pen.fillStyle = glow; pen.fillRect(0, 0, w, h);
  }
  for (let x = 0; x < w; x += unit) {
    box(x, h - far(x), unit, far(x), dark ? "#141f3d" : "#dce8fe"); box(x, h - far(x), unit, unit, dark ? "#33477c" : "#bdd2fa");
  }
  for (let i = 0, x = 9 * unit; x < w; x += (17 + (i * 7) % 12) * unit, i++) {   // small firs on the far hill
    const size = 4 + (i * 5) % 4, base = h - far(x) + unit;
    for (let row = 0; row < size * 2; row++) { const half = Math.floor(row / 2) + (row % 2); box(x - half * unit, base - (size * 2 - row) * unit, (half * 2 + 1) * unit, unit, dark ? "#1d2c55" : "#b3cbf8"); }
  }
  for (let x = 0; x < w; x += unit) {
    const top = h - ground(x, unit);
    box(x, top, unit, ground(x, unit), dark ? "#253764" : "#edf4ff"); box(x, top, unit, unit * 2, dark ? "#dbe7ff" : "#ffffff");
    if ((x / unit) % 2 === 0) box(x, top + 2 * unit, unit, unit, dark ? "#8ba6de" : "#cfe0fd");
    if (!dark) box(x, top - unit, unit, unit, "#a9c4f8");
  }
  if (!room) return lights;

  const foot = h - ground(tree, unit) + unit, at = (cx: number, row: number) => ({ x: tree + cx * unit, y: foot - (TREE_HIGH - row) * unit });
  for (let row = 52; row < TREE_HIGH; row++) { const p = at(-2, row); box(p.x, p.y, 5 * unit, unit, "#7a4a2b"); box(p.x + 3 * unit, p.y, 2 * unit, unit, "#5c351d"); }
  for (const [start, rows, from, to] of [...TIERS].reverse()) {
    for (let r = 0; r < rows; r++) {
      const half = Math.round(from + (to - from) * r / (rows - 1)), row = start + r;
      for (let c = -half; c <= half; c++) {
        const p = at(c, row), edge = Math.abs(c) >= half - 1, snow = (r === rows - 1 && (c + row) % 5 !== 0 && Math.abs(c) > half * 0.45) || (edge && r % 4 === 1 && c < 0);
        const shade = r < 2 && start > 5 ? GREEN.dark : c > half * 0.35 + ((row * 3 + c) % 3) ? GREEN.dark : c < -half * 0.3 - ((row + c * 2) % 3) ? GREEN.light : GREEN.mid;
        box(p.x, p.y, unit, unit, snow ? (dark ? "#e6eeff" : "#c9dcff") : shade);
      }
    }
    // A string of bulbs hangs across each tier.
    const middle = start + Math.round(rows * 0.6), half = Math.round(from + (to - from) * 0.6) - 1;
    const hang = (c: number) => at(c, middle + Math.round(3 * (1 - (c / half) ** 2)));
    for (let c = -half; c <= half; c++) { const p = hang(c); box(p.x, p.y, unit, unit, "#d9a441"); }
    for (let c = -half + 1, n = 0; c < half; c += 5, n++) {
      const p = hang(c); p.y += unit;
      lights.push({ ...p, size: unit, color: BULBS[(n + start) % BULBS.length], phase: (n * 5 + start) % 12 });
    }
  }
  const top = at(-3, 0); sprite(pen, STAR, top.x, top.y, unit);
  const stand = (rows: string[], x: number) => sprite(pen, rows, Math.round(x), h - ground(x + rows[0].length * unit / 2, unit) + unit * 2 - rows.length * unit, unit);
  stand(GIFT_BLUE, tree - 19 * unit); stand(GIFT_RED, tree + 9 * unit);
  stand(SNOWMAN, Math.max(4, snowman - 9 * unit));
  return lights;
}

/** A bulb is bright most of the time and rests now and then, each at its own moment. */
export const isLit = (light: Light, seconds: number) => (Math.floor(seconds * 1.6) + light.phase) % 6 > 1;
export function drawLights(pen: Pen, lights: Light[], seconds: number, dark: boolean) {
  for (const light of lights) {
    const { x, y, size, color } = light, lit = isLit(light, seconds);
    const cross = (reach: number) => { pen.fillRect(x - size * reach, y, size * (reach * 2 + 1), size); pen.fillRect(x, y - size * reach, size, size * (reach * 2 + 1)); };
    pen.fillStyle = color;
    if (lit) { pen.globalAlpha = dark ? 0.28 : 0.2; cross(2); }
    pen.globalAlpha = lit ? 0.95 : 0.4; cross(1); pen.globalAlpha = 1;
    if (lit) { pen.fillStyle = "#ffffff"; pen.fillRect(x, y, size, size); }
  }
}
