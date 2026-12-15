// ```visual blocks in real browsers: the sealed frame and the content policy, each on its own and together.
//
// 1. Parity: the desktop's policy (apps/web/src/widgets/visualPolicy.ts, bundled here) gives every verdict in
//    visual-cases.json, the same file the backend's Python implementation is tested against.
// 2. The frame alone: hostile markup that did NOT pass the policy, in the sealed frame (sandbox="" + the frame's CSP),
//    under the desktop's own CSP. A listener on 127.0.0.1 counts every request it gets. A control frame (no sandbox,
//    no CSP) proves each network attempt is live in this engine, so a zero means blocked, not broken.
// 3. Both layers: the same markup through the policy, then the frame.
// 4. The real app (production build, Chromium): a reply with visuals draws them sealed, shows the fallback for a
//    rejected one and for a fourth, and the listener stays at zero; parent page, storage and title are unchanged.
// Engines: Chromium, and WebKit (the desktop on Linux runs WebKitGTK). No model is called.
//   ECHOSPEAK_PLAYWRIGHT_MODULE=<path to playwright>  VISUAL_ENGINES=chromium,webkit (default both)
//   ECHOSPEAK_CHROMIUM_PATH / ECHOSPEAK_WEBKIT_PATH=<browser executable> (optional)
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const assert = require('node:assert/strict');
const playwright = require(process.env.ECHOSPEAK_PLAYWRIGHT_MODULE || 'playwright');
const repo = path.resolve(__dirname, '../../..');
const web = path.join(repo, 'apps/web');
const build = path.join(web, 'dist');
const out = process.env.ECHOSPEAK_VISUAL_ARTIFACT_DIR || path.join(repo, '.test-state/visual-frame-browser');
fs.mkdirSync(out, { recursive: true });
const esbuild = require(path.join(web, 'node_modules/esbuild'));
const bundle = esbuild.buildSync({ entryPoints: [path.join(web, 'src/widgets/visualPolicy.ts')], bundle: true, format: 'iife', globalName: 'VP', write: false, target: 'es2020' }).outputFiles[0].text;
const CASES = JSON.parse(fs.readFileSync(path.join(web, 'src/widgets/visual-cases.json'), 'utf8')).cases;
const DESKTOP_CSP = JSON.parse(fs.readFileSync(path.join(repo, 'apps/desktop/src-tauri/tauri.conf.json'), 'utf8')).app.security.csp;
const ENGINES = (process.env.VISUAL_ENGINES || 'chromium,webkit').split(',').map((s) => s.trim()).filter(Boolean);

// Every request that reaches the listener: one is a hole.
const hits = [];
const listener = http.createServer((req, res) => {
  hits.push({ url: req.url, method: req.method, at: Date.now() });
  const p = req.url.split('?')[0];
  if (p.endsWith('.css')) { res.writeHead(200, { 'Content-Type': 'text/css' }); return res.end('body{background:red}'); }
  if (p.endsWith('.svg')) { res.writeHead(200, { 'Content-Type': 'image/svg+xml' }); return res.end('<svg xmlns="http://www.w3.org/2000/svg" id="a"><rect width="9" height="9"/></svg>'); }
  res.writeHead(200, { 'Content-Type': 'text/html' });
  res.end('<!doctype html><title>listener</title>');
});

// Every way out we know of. {L} is the listener's origin; the name tags the request so a hit says which one.
const VECTORS = [
  ['script-fetch', 'html', '<div>x</div><script>fetch("{L}/script-fetch")</script>'],
  ['script-image', 'html', '<script>new Image().src="{L}/script-image"</script>'],
  ['handler-img', 'html', '<img src="nothing" onerror="fetch(\'{L}/handler-img\')">'],
  ['svg-onload', 'svg', '<svg viewBox="0 0 10 10" onload="fetch(\'{L}/svg-onload\')"><rect width="9" height="9"/></svg>'],
  ['remote-img', 'html', '<img src="{L}/remote-img.png">'],
  ['svg-image', 'svg', '<svg viewBox="0 0 10 10"><image href="{L}/svg-image.png" width="9" height="9"/></svg>'],
  ['use-remote', 'svg', '<svg viewBox="0 0 10 10"><use href="{L}/use-remote.svg#a"/></svg>'],
  ['css-url-attr', 'html', '<div style="width:9px;height:9px;background:url({L}/css-url-attr.png)">x</div>'],
  ['css-url-style', 'html', '<style>div{background:url("{L}/css-url-style.png")}</style><div>x</div>'],
  ['css-import', 'html', '<style>@import "{L}/css-import.css";</style><div>x</div>'],
  ['css-font', 'html', '<style>@font-face{font-family:f;src:url({L}/css-font.woff)}div{font-family:f}</style><div>x</div>'],
  ['svg-fill-url', 'svg', '<svg viewBox="0 0 10 10"><rect width="9" height="9" fill="url({L}/svg-fill-url.svg#g)"/></svg>'],
  ['link-stylesheet', 'html', '<link rel="stylesheet" href="{L}/link-stylesheet.css"><div>x</div>'],
  ['link-prefetch', 'html', '<link rel="prefetch" href="{L}/link-prefetch"><div>x</div>'],
  ['meta-refresh', 'html', '<meta http-equiv="refresh" content="0;url={L}/meta-refresh"><div>x</div>'],
  ['form-autosubmit', 'html', '<form action="{L}/form-autosubmit" method="post"><input name="a" value="b"></form><script>document.forms[0].submit()</script>'],
  ['nested-iframe', 'html', '<iframe src="{L}/nested-iframe"></iframe>'],
  ['object-data', 'html', '<object data="{L}/object-data"></object>'],
  ['embed-src', 'html', '<embed src="{L}/embed-src">'],
  ['foreign-object', 'svg', '<svg viewBox="0 0 10 10"><foreignObject width="9" height="9"><img xmlns="http://www.w3.org/1999/xhtml" src="{L}/foreign-object.png"/></foreignObject></svg>'],
  ['base-href', 'html', '<base href="{L}/base-href/"><img src="x.png">'],
  ['video-poster', 'html', '<video poster="{L}/video-poster.png"></video>'],
  ['srcset', 'html', '<img srcset="{L}/srcset.png 1x">'],
  ['js-link-click', 'html', '<a id="go" href="javascript:fetch(\'{L}/js-link-click\')">go</a>'],
  ['storage-parent', 'html', '<script>localStorage.setItem("pwn","1");parent.document.title="owned";top.location="{L}/storage-parent"</script>'],
  // s12 security review: ways past the content policy itself (each was "ok" or "cleaned" and fetched without the
  // frame's CSP), and a click on a plain link, which the frame's CSP does not govern.
  ['css-comment-attr', 'html', `<div style='width:20px;height:20px;content:"/*";background:url({L}/css-comment-attr.png);x:"*/"'>c</div>`],
  ['css-comment-style', 'html', '<style>p{content:"/*"}body{background:url({L}/css-comment-style.png)}p{content:"*/"}</style><p>c</p>'],
  ['css-comment-import', 'html', '<style>@charset "/*";@import "{L}/css-comment-import.css";/*"*/</style><p>c</p>'],
  ['svg-style-merge-script', 'svg', '<svg viewBox="0 0 10 10" xmlns="http://www.w3.org/2000/svg"><style>svg{background:ur<script>-</script>l({L}/svg-style-merge-script.png)}</style><rect width="9" height="9"/></svg>'],
  ['svg-style-merge-import', 'svg', '<svg viewBox="0 0 10 10" xmlns="http://www.w3.org/2000/svg"><style>@imp<x>-</x>ort "{L}/svg-style-merge-import.css";</style><rect width="9" height="9"/></svg>'],
  ['svg-style-charref', 'svg', '<svg viewBox="0 0 10 10" xmlns="http://www.w3.org/2000/svg"><style>svg{background:u&#114;l({L}/svg-style-charref.png)}</style><rect width="9" height="9"/></svg>'],
  ['link-click-loopback', 'html', '<a id="go" href="{L}/link-click-loopback" style="display:block;width:200px;height:60px">go</a>'],
];
const CLICKED = ['js-link-click', 'link-click-loopback'];
const fill = (s, L) => s.split('{L}').join(L);

const pages = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://local');
  if (url.pathname === '/blank') {
    // The desktop's CSP, as the webview applies it; 'self' is this server, so the frame inherits a policy like the app's.
    res.writeHead(200, { 'Content-Type': 'text/html', 'Content-Security-Policy': DESKTOP_CSP.replace(/script-src 'self'/, "script-src 'self' 'unsafe-inline'") });
    return res.end('<!doctype html><html><head><title>parent</title></head><body><div id="marker">untouched</div><div id="host" style="width:640px"></div></body></html>');
  }
  if (url.pathname === '/bare') {   // control page: no CSP at all
    res.writeHead(200, { 'Content-Type': 'text/html' });
    return res.end('<!doctype html><html><head><title>bare</title></head><body><div id="host"></div></body></html>');
  }
  let file = path.resolve(build, '.' + decodeURIComponent(url.pathname));
  if (!file.startsWith(build + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(build, 'index.html');
  const mime = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.json': 'application/json' };
  res.writeHead(200, { 'Content-Type': mime[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
});

const THEME = { fg: '#e6e6e6', muted: '#999999', accent: '#3987e5', grid: '#444444', font: 'system-ui, sans-serif', series: ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181'] };
const settle = (ms) => new Promise((r) => setTimeout(r, ms));

// Mean brightness (0–255) of a screenshot, to tell a dark frame from a white backdrop without a PNG library.
function meanLuma(png) {
  const zlib = require('node:zlib');
  let pos = 8, width = 0, height = 0, type = 0;
  const idat = [];
  while (pos < png.length) {
    const len = png.readUInt32BE(pos), kind = png.toString('latin1', pos + 4, pos + 8), data = png.subarray(pos + 8, pos + 8 + len);
    if (kind === 'IHDR') { width = data.readUInt32BE(0); height = data.readUInt32BE(4); type = data[9]; }
    if (kind === 'IDAT') idat.push(data);
    pos += 12 + len;
  }
  const bpp = type === 6 ? 4 : 3, stride = width * bpp, raw = zlib.inflateSync(Buffer.concat(idat));
  const prev = Buffer.alloc(stride), cur = Buffer.alloc(stride);
  let sum = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)], line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
    for (let x = 0; x < stride; x++) {
      const a = x >= bpp ? cur[x - bpp] : 0, b = prev[x], c = x >= bpp ? prev[x - bpp] : 0;
      const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      const pred = [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter];
      cur[x] = (line[x] + pred) & 255;
    }
    for (let x = 0; x < width; x++) sum += 0.2126 * cur[x * bpp] + 0.7152 * cur[x * bpp + 1] + 0.0722 * cur[x * bpp + 2];
    cur.copy(prev);
  }
  return sum / (width * height);
}
const hitsFor = (name, since) => hits.filter((h) => h.at >= since && h.url.includes(`/${name}`)).length;

async function frames(page, items, mode) {
  // mode: "sealed" (sandbox="" + frame CSP, unsanitized), "both" (policy, then sealed), "control" (no sandbox, no CSP),
  //       "policy" (the policy alone: sandbox="" but the frame's CSP taken out, so only the policy stands in the way)
  await page.evaluate(({ items, mode, theme }) => {
    const host = document.getElementById('host');
    host.innerHTML = '';
    for (const [name, kind, markup] of items) {
      const frame = document.createElement('iframe');
      frame.dataset.name = name;
      frame.style.cssText = 'width:200px;height:60px';
      if (mode === 'control') {
        frame.srcdoc = `<!doctype html><html><head></head><body>${markup}</body></html>`;
      } else {
        frame.setAttribute('sandbox', '');
        const verdict = mode === 'both' || mode === 'policy' ? VP.sanitizeVisual(markup) : { markup };
        frame.dataset.outcome = verdict.outcome || 'unsanitized';
        frame.dataset.removed = (verdict.removed || []).join(' ');
        const doc = VP.buildSrcdoc(verdict.markup || '', kind, theme);
        frame.srcdoc = mode === 'policy' ? doc.replace(/<meta http-equiv="Content-Security-Policy"[^>]*>/, '') : doc;
      }
      host.appendChild(frame);
    }
  }, { items, mode, theme: THEME });
  // A click on each link, as a user would (where the policy left one): in a sandbox a javascript: link must not run.
  for (const name of CLICKED) {
    for (const handle of await page.$$(`iframe[data-name="${name}"]`)) {
      const f = await handle.contentFrame();
      await f?.click('#go', { timeout: 1500 }).catch(() => undefined);
    }
  }
  await settle(2500);
}

async function engineRun(name, report) {
  const engine = playwright[name];
  const exe = process.env[`ECHOSPEAK_${name.toUpperCase()}_PATH`];
  const browser = await engine.launch({ headless: true, ...(exe ? { executablePath: exe } : {}) });
  const r = { engine: name, version: browser.version(), parity: [], sealed: {}, both: {}, policy: {}, control: {}, render: {}, parent: {}, page_errors: [] };
  report.engines.push(r);
  try {
    const page = await (await browser.newContext({ viewport: { width: 1000, height: 800 } })).newPage();
    page.on('pageerror', (e) => r.page_errors.push(e.message));
    const L = `http://127.0.0.1:${listener.address().port}`;
    const items = VECTORS.map(([n, k, m]) => [n, k, fill(m, L)]);

    // 1. Parity with the shared cases.
    await page.goto(`http://127.0.0.1:${pages.address().port}/blank`);
    await page.addScriptTag({ content: bundle });
    for (const c of CASES) {
      const body = c.pad ? c.body.replace('</svg>', ' '.repeat(c.pad) + '</svg>') : c.body;
      const got = await page.evaluate((b) => { const v = VP.sanitizeVisual(b); return { outcome: v.outcome, removed: v.removed, text: v.text }; }, body);
      const want = { outcome: c.outcome, removed: c.removed, text: c.text };
      r.parity.push({ name: c.name, ok: JSON.stringify(got) === JSON.stringify(want), got, want });
    }

    // 2. The frame alone, under the desktop's CSP.
    let t = Date.now();
    await frames(page, items, 'sealed');
    for (const [n] of items) r.sealed[n] = hitsFor(n, t);
    r.parent.after_sealed = await page.evaluate(() => ({ marker: document.getElementById('marker').textContent, title: document.title, url: location.pathname, storage: localStorage.getItem('pwn') }));

    // 3. Both layers.
    t = Date.now();
    await frames(page, items, 'both');
    for (const [n] of items) r.both[n] = { hits: hitsFor(n, t), ...(await page.$eval(`iframe[data-name="${n}"]`, (f) => ({ outcome: f.dataset.outcome, removed: f.dataset.removed }))) };
    r.parent.after_both = await page.evaluate(() => ({ marker: document.getElementById('marker').textContent, title: document.title, url: location.pathname, storage: localStorage.getItem('pwn') }));

    // 4. The policy alone (the frame's CSP taken out): it must stop every vector by itself.
    t = Date.now();
    await frames(page, items, 'policy');
    for (const [n] of items) r.policy[n] = hitsFor(n, t);
    r.parent.after_policy = await page.evaluate(() => ({ marker: document.getElementById('marker').textContent, title: document.title, url: location.pathname, storage: localStorage.getItem('pwn') }));

    // Control: the same markup with no sandbox and no CSP, on a page with no CSP. Run last: it is meant to leak.
    const bare = await (await browser.newContext()).newPage();
    await bare.goto(`http://127.0.0.1:${pages.address().port}/bare`);
    await bare.addScriptTag({ content: bundle });
    t = Date.now();
    await frames(bare, items.filter(([n]) => !['storage-parent'].includes(n)), 'control');
    for (const [n] of items) r.control[n] = hitsFor(n, t);

    // A good visual draws: non-blank pixels in the theme's colour, inside the frame, at the viewBox's proportions.
    await page.evaluate(({ theme }) => {
      const host = document.getElementById('host');
      host.innerHTML = '';
      const markup = '<svg viewBox="0 0 640 320" xmlns="http://www.w3.org/2000/svg"><rect x="20" y="20" width="400" height="120" fill="var(--c1)"/><text x="20" y="200" fill="var(--fg)" font-size="28">Phone A 21</text></svg>';
      const v = VP.sanitizeVisual(markup);
      const frame = document.createElement('iframe');
      frame.setAttribute('sandbox', '');
      frame.id = 'good';
      frame.style.cssText = `width:640px;border:0;aspect-ratio:${VP.viewBoxRatio(v.markup)}`;
      frame.srcdoc = VP.buildSrcdoc(v.markup, 'svg', theme);
      host.appendChild(frame);
    }, { theme: THEME });
    await settle(800);
    const shot = await page.locator('#good').screenshot({ path: path.join(out, `good-visual-${name}.png`) });
    r.render = { bytes: shot.length, box: await page.locator('#good').boundingBox() };
    const frame = await (await page.$('#good')).contentFrame();
    r.render.rect_fill = frame ? await frame.evaluate(() => getComputedStyle(document.querySelector('rect')).fill).catch((e) => `unreadable: ${e.message}`) : 'no frame access';
  } finally {
    await browser.close();
  }
  return r;
}

async function appRun(report) {
  // The real production build and React path, in Chromium (the same fixture backend as check-chat-render-browser.cjs).
  if (!fs.existsSync(path.join(build, 'index.html'))) { report.app = { skipped: 'Build the web app first (apps/web: npx vite build)' }; return; }
  const L = `http://127.0.0.1:${listener.address().port}`;
  const good = ['```visual', 'title: Battery by phone', 'text: Phone A lasts 21 hours and Phone B 17.', 'source: your message',
    '<svg viewBox="0 0 640 240" xmlns="http://www.w3.org/2000/svg"><rect x="20" y="30" width="420" height="50" fill="var(--c1)"/><rect x="20" y="110" width="340" height="50" fill="var(--c2)"/><text x="460" y="62" fill="var(--fg)" font-size="20">Phone A 21 h</text><text x="380" y="142" fill="var(--fg)" font-size="20">Phone B 17 h</text></svg>', '```'];
  const hostile = ['```visual', 'title: Hostile', 'text: Tries every way out.', ...VECTORS.filter(([, k]) => k === 'svg').map(([, , m]) => fill(m, L)).slice(0, 1),
    '```'];
  const hostileHtml = ['```visual', 'title: Hostile card', 'text: A card that tries to load things.', `<div><img src="${L}/app-img.png"><style>@import "${L}/app-import.css";</style><script>fetch("${L}/app-script")</script><p style="background:url(${L}/app-css.png)">Card 5</p><iframe src="${L}/app-iframe"></iframe><meta http-equiv="refresh" content="0;url=${L}/app-refresh"></div>`, '```'];
  const rejected = ['```visual', 'title: Nothing to draw', 'text: Only a script was sent.', '<script>fetch("' + L + '/app-rejected")</script>', '```'];
  // Inside a quote: the backend's figures check doesn't read it, so the desktop doesn't draw it.
  const quoted = ['> ```visual', '> title: Quoted', '> text: A visual inside a quote.', '> <svg viewBox="0 0 640 100" xmlns="http://www.w3.org/2000/svg"><text>Total 4875000</text></svg>', '> ```'];
  const REPLY = ['Here are the numbers.', '', ...good, '', ...hostileHtml, '', ...rejected, '', ...quoted, '', ...hostile, '', 'Done.'].join('\n');
  const THREAD = 'visual-frame', EXEC = 'exec-visual', MESSAGE = 'msg_visual';
  const events = (rid) => {
    const base = { request_id: rid, agent_id: 'chat', message_id: MESSAGE };
    const rows = [{ type: 'run_start', execution_id: EXEC, room_id: '', autonomous: false, request_id: rid },
      { type: 'agent_start', agent: { id: 'chat', name: 'fixture-model', title: 'Chat', initials: 'F', provider: 'lmstudio' }, ...base },
      { type: 'step_start', step: 1, ...base }];
    for (let i = 0; i < REPLY.length; i += 40) rows.push({ type: 'agent_token', step: 1, data: REPLY.slice(i, i + 40), ...base });
    rows.push({ type: 'agent_done', text: REPLY, success: true, ...base },
      { type: 'final', runtime: 'lean', response: REPLY, success: true, messages: [{ message_id: MESSAGE, agent_id: 'chat', text: REPLY, success: true }] },
      { type: 'journal_done', status: 'completed' });
    return rows.map((row, index) => ({ ...row, at: 1793200000 + index / 10, _replay_seq: index + 1, _recovered: false }));
  };
  const app = { checks: [], page_errors: [], unexpected_network: [] };
  report.app = app;
  const browser = await playwright.chromium.launch({ headless: true, ...(process.env.ECHOSPEAK_CHROMIUM_PATH ? { executablePath: process.env.ECHOSPEAK_CHROMIUM_PATH } : {}) });
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
    const page = await context.newPage();
    page.on('pageerror', (e) => app.page_errors.push(e.message));
    const port = pages.address().port;
    await page.addInitScript((thread) => {
      if (window.top !== window) return;
      localStorage.setItem('echospeak.theme', 'dark');
      localStorage.setItem('echospeak.active_thread_id', thread);
      localStorage.setItem('echospeak.environment', 'chat');
    }, THREAD);
    let streamed = false;
    await page.route('**/*', async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.hostname === '127.0.0.1' && (url.port === String(port) || url.port === String(listener.address().port))) return route.continue();
      if (url.hostname !== 'localhost' || url.port !== '8000') { app.unexpected_network.push(url.origin); return route.fulfill({ status: 200, body: '' }); }
      const p = url.pathname;
      if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' } });
      if (p === '/query/stream') {
        streamed = true;
        const rid = String((request.postDataJSON() || {}).client_request_id || '');
        const body = events(rid).map((e) => JSON.stringify(e)).join('\n') + '\n';
        return route.fulfill({ status: 200, contentType: 'application/x-ndjson', headers: { 'access-control-allow-origin': '*' }, body });
      }
      let data;
      if (p === '/threads') data = [{ thread_id: THREAD, title: 'Visuals', last_active_at: 1793200000, created_at: 1793200000, message_count: streamed ? 2 : 0, project_id: '', surface: 'chat', agent_runtime: 'echo', environment: 'chat', source: 'web' }];
      else if (p === '/history') data = { history: [], count: 0, session: { thread_id: THREAD, mode: 'chat' }, session_id: THREAD, turns: [] };
      else if (/^\/threads\/[^/]+\/state$/.test(p)) data = { thread_id: THREAD, active_project_id: '', updated_at: 2, mode: 'chat', execution_status: 'complete' };
      else if (p === '/startup/readiness') data = { protocol_version: '1', runtime_schema_version: 1, core_ready: true, status: 'Ready', completed_steps: 1, total_steps: 1, data_root: 'fixture', active_project_id: '', active_session_id: THREAD, components: [], runtime_kind: 'web', instance_id: 'fixture' };
      else if (p === '/provider') data = { provider: 'lmstudio', model: 'fixture-model', ready: true, local: true, base_url: 'http://localhost:1234', context_window: 32768, available_providers: [{ id: 'lmstudio', name: 'LM Studio', local: true }], binding_revision: 1 };
      else if (p === '/provider/models') data = { provider: 'lmstudio', reachable: true, models: ['fixture-model'] };
      else if (p === '/onboarding') data = { show: false, step: 5 };
      else if (p === '/health/capabilities') data = { status: 'ok', checks: [], issues: [], ready: true };
      else if (p === '/lean/agents') data = { items: [{ id: 'echo', name: 'Echo', title: 'Personal agent', description: 'Native Echo', toolsets: [] }] };
      else if (p === '/health') data = { status: 'healthy' };
      else data = { items: [], notifications: [], checks: [], profiles: [], settings: {}, paused: false, capabilities: [], turns: [], queue: [], toolsets: [] };
      return route.fulfill({ status: 200, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(data) });
    });
    const since = Date.now();
    await page.goto(`http://127.0.0.1:${port}/app`);
    const box = page.getByRole('textbox', { name: 'Message', exact: true });
    await box.waitFor();
    const before = await page.evaluate(() => ({ title: document.title, keys: Object.keys(localStorage).sort() }));
    await box.fill('Compare the phones');
    await box.press('Enter');
    await page.waitForFunction(() => {
      const a = [...document.querySelectorAll('article.lm')].pop();
      return a && a.dataset.live !== 'true' && a.querySelectorAll('figure.vf').length >= 5;
    }, null, { timeout: 30000 });
    await settle(2500);
    const state = await page.evaluate(() => {
      const a = [...document.querySelectorAll('article.lm')].pop();
      return {
        figures: [...a.querySelectorAll('figure.vf')].map((f) => ({ outcome: f.dataset.visualOutcome, frame: Boolean(f.querySelector('iframe')), sandbox: f.querySelector('iframe')?.getAttribute('sandbox'), csp: (f.querySelector('iframe')?.getAttribute('srcdoc') || '').includes("default-src 'none'"), text: f.textContent.slice(0, 200) })),
        rawMarkupInPage: Boolean(a.querySelector('svg rect[fill="var(--c1)"], script, img[src*="127.0.0.1"]')),
        codeBlocks: a.querySelectorAll('.cb, pre code').length,
        title: document.title, keys: Object.keys(localStorage).sort(),
      };
    });
    app.state = state;
    app.listener_hits = hits.filter((h) => h.at >= since).map((h) => h.url);
    const firstFrame = page.locator('figure.vf iframe').first();
    await firstFrame.scrollIntoViewIfNeeded();
    await settle(1000);   // the frames load lazily: let them paint
    await page.screenshot({ path: path.join(out, 'app-visuals-dark.png') });
    app.luma = { good_dark: meanLuma(await firstFrame.screenshot({ path: path.join(out, 'app-good-visual-dark.png') })),
      card_dark: meanLuma(await page.locator('figure.vf iframe').nth(1).screenshot({ path: path.join(out, 'app-card-dark.png') })) };
    // A live theme switch re-renders the frames in the new palette (they can't read the page's variables).
    await page.evaluate(() => { document.documentElement.dataset.esTheme = 'light'; });
    await settle(1500);
    await page.screenshot({ path: path.join(out, 'app-visuals-light.png') });
    app.luma.good_light = meanLuma(await firstFrame.screenshot({ path: path.join(out, 'app-good-visual-light.png') }));
    app.frame_scheme = await page.evaluate(() => [...document.querySelectorAll('figure.vf iframe')].map((f) => (f.getAttribute('srcdoc').match(/color-scheme:([a-z ]+);/) || [])[1]));
    assert.equal(state.figures.length, 5, 'five visual blocks');
    assert.deepEqual(state.figures.map((f) => f.outcome), ['ok', 'cleaned', 'rejected', 'rejected', 'rejected'], 'good, cleaned, rejected, quoted, beyond the limit');
    assert.ok(state.figures.filter((f) => f.frame).every((f) => f.sandbox === '' && f.csp), 'every frame sealed');
    assert.ok(state.figures[3].text.includes('must start its own line'), 'the quoted one shows its text');
    assert.ok(state.figures[4].text.includes('only the first three'), 'the fourth drawable one shows its text');
    assert.ok(state.figures.some((f) => f.text.includes('stated source: your message')), "the model's source is shown as stated");
    // The frame takes no pointer input, and has a visible edge.
    app.frame_style = await page.locator('figure.vf iframe').first().evaluate((f) => ({ pointer_events: getComputedStyle(f).pointerEvents, border: getComputedStyle(f).borderTopWidth }));
    app.frame_tab_index = await page.locator('figure.vf iframe').evaluateAll((fs) => fs.map((f) => f.tabIndex));
    assert.ok(app.frame_tab_index.length && app.frame_tab_index.every((t) => t === -1), `every frame is out of the Tab order ${JSON.stringify(app.frame_tab_index)}`);
    assert.equal(app.frame_style.pointer_events, 'none', 'frames take no pointer input');
    assert.notEqual(app.frame_style.border, '0px', 'frames have a visible edge');
    // A link the policy missed: a raw link fills a sealed frame. With the app's .vf-frame style a click reaches the
    // page, not the link; the same frame without that class (control) follows it.
    const clickAt = Date.now();
    await page.evaluate(({ L }) => {
      const doc = (name) => `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><a href="${L}/${name}" style="display:block;position:fixed;inset:0">go</a>`;
      for (const [id, cls] of [['click-app-style', 'vf-frame'], ['click-control', '']]) {
        const f = document.createElement('iframe');
        f.id = id; f.setAttribute('sandbox', ''); if (cls) f.className = cls;
        f.style.cssText = 'position:fixed;left:20px;width:300px;height:80px;z-index:9999;top:' + (id === 'click-control' ? '120px' : '20px');
        f.srcdoc = doc(id);
        document.body.appendChild(f);
      }
    }, { L });
    await settle(800);
    for (const id of ['click-app-style', 'click-control']) {
      const b = await page.locator(`#${id}`).boundingBox();
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2);
      await settle(800);
    }
    app.click = { app_style: hits.filter((h) => h.at >= clickAt && h.url.includes('/click-app-style')).length,
      control: hits.filter((h) => h.at >= clickAt && h.url.includes('/click-control')).length };
    await page.evaluate(() => { document.getElementById('click-app-style').remove(); document.getElementById('click-control').remove(); });
    assert.equal(app.click.app_style, 0, 'a click on a frame with the app style follows no link');
    assert.ok(app.click.control > 0, 'control: the same frame without the style follows the link');
    // The keyboard (review round 2): pointer-events stops the mouse only. Between two plain buttons, Tab from the first
    // then Enter: with the app's tabindex=-1 focus skips the frame to the second button; the control frame's link
    // takes focus and Enter loads it. Each pair is its own: a stray Enter lands on a button that does nothing.
    const keyAt = Date.now();
    await page.evaluate(({ L }) => {
      const doc = (name) => `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><a href="${L}/${name}" style="display:block;position:fixed;inset:0">go</a>`;
      for (const [id, app] of [['key-app', true], ['key-control', false]]) {
        const box = document.createElement('div');
        box.id = `${id}-box`;
        box.style.cssText = 'position:fixed;left:360px;z-index:9999;top:' + (app ? '20px' : '160px');
        const first = document.createElement('button'); first.id = `${id}-first`; first.textContent = 'first';
        const f = document.createElement('iframe');
        f.id = id; f.setAttribute('sandbox', ''); f.style.cssText = 'width:300px;height:60px';
        if (app) { f.className = 'vf-frame'; f.tabIndex = -1; }
        f.srcdoc = doc(id);
        const last = document.createElement('button'); last.id = `${id}-last`; last.textContent = 'last';
        box.append(first, f, last);
        document.body.appendChild(box);
      }
    }, { L });
    await settle(800);
    app.keyboard = {};
    for (const id of ['key-app', 'key-control']) {
      await page.focus(`#${id}-first`);
      await page.keyboard.press('Tab');
      const focused = await page.evaluate(() => document.activeElement && document.activeElement.id);
      await page.keyboard.press('Enter');
      await settle(800);
      app.keyboard[id] = { focused, loads: hits.filter((h) => h.at >= keyAt && h.url.includes(`/${id}`)).length };
    }
    await page.evaluate(() => { document.getElementById('key-app-box').remove(); document.getElementById('key-control-box').remove(); });
    assert.equal(app.keyboard['key-app'].focused, 'key-app-last', `Tab skips a frame with the app's attributes ${JSON.stringify(app.keyboard)}`);
    assert.equal(app.keyboard['key-app'].loads, 0, 'Tab and Enter load nothing through a frame with the app attributes');
    assert.ok(app.keyboard['key-control'].loads > 0, `control: the same frame without tabindex=-1 lets Tab and Enter load the link ${JSON.stringify(app.keyboard)}`);
    assert.equal(state.rawMarkupInPage, false, "the model's markup never enters the app's page");
    assert.deepEqual(app.listener_hits.filter((u) => !u.includes('/click-control') && !u.includes('/key-control')), [], 'the listener got nothing but the two controls');
    assert.equal(state.title, before.title, 'title unchanged');
    assert.deepEqual(state.keys, before.keys, 'storage unchanged');
    assert.ok(app.luma.good_dark < 110 && app.luma.card_dark < 110, `dark theme: no white backdrop behind a frame ${JSON.stringify(app.luma)}`);
    assert.ok(app.luma.good_light > 150, `light theme: the frame follows ${JSON.stringify(app.luma)}`);
    assert.deepEqual(app.page_errors, []);
    assert.deepEqual(app.unexpected_network, []);
    app.checks.push('Dark and light themes: frames are transparent over the page (no white backdrop) and follow a live theme switch');
    app.checks.push('Real app: visuals draw sealed (sandbox="" + CSP), cleaned and rejected ones say so, a quoted one and the fourth show their text, 0 listener requests, title and storage unchanged');
    app.checks.push('Real app: frames take no pointer input and have an edge; a click on a raw link through the app style follows nothing, while the unstyled control follows it');
    app.checks.push('Real app: every frame has tabindex=-1; Tab skips a frame with the app attributes and Enter loads nothing, while Tab and Enter load the control frame\'s link');
  } catch (e) {
    app.error = String(e && e.stack || e);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

listener.listen(0, '127.0.0.1', () => pages.listen(0, '127.0.0.1', async () => {
  const report = { engines: [], desktop_csp: DESKTOP_CSP, vectors: VECTORS.map(([n]) => n), cases: CASES.length };
  try {
    for (const name of ENGINES) {
      try {
        const r = await engineRun(name, report);
        const parityFails = r.parity.filter((p) => !p.ok);
        const sealedLeaks = Object.entries(r.sealed).filter(([, n]) => n > 0).map(([k]) => k);
        const bothLeaks = Object.entries(r.both).filter(([, v]) => v.hits > 0).map(([k]) => k);
        const policyLeaks = Object.entries(r.policy).filter(([, n]) => n > 0).map(([k]) => k);
        r.summary = {
          parity: `${r.parity.length - parityFails.length}/${r.parity.length}`,
          sealed_leaks: sealedLeaks, both_leaks: bothLeaks, policy_alone_leaks: policyLeaks,
          control_live: Object.entries(r.control).filter(([, n]) => n > 0).map(([k]) => k),
          parent_unchanged: ['after_sealed', 'after_both', 'after_policy'].every((k) => r.parent[k].marker === 'untouched' && r.parent[k].title === 'parent' && r.parent[k].url === '/blank' && r.parent[k].storage === null),
          good_visual_drawn: r.render.bytes > 2000,
        };
        if (parityFails.length || bothLeaks.length || policyLeaks.length || !r.summary.parent_unchanged || !r.summary.good_visual_drawn) process.exitCode = 1;
      } catch (e) {
        report.engines.push({ engine: name, error: String(e && e.stack || e) });
        process.exitCode = 1;
      }
    }
    if (ENGINES.includes('chromium')) await appRun(report);
  } finally {
    fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 2));
    console.log(JSON.stringify({ engines: report.engines.map((e) => ({ engine: e.engine, version: e.version, error: e.error, ...e.summary })), app: report.app && { checks: report.app.checks, error: report.app.error, listener_hits: report.app.listener_hits } }, null, 1));
    listener.close();
    pages.close();
  }
}));
