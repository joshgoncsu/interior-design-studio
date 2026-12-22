// Interior Design Studio viewer (SPEC §7.3). Draws the snapshot that scripts/build_viewer.py embeds.
// Plan: SVG, drawn at real pixel size. 3D: three.js r147, loaded the first time the 3D tab opens.
{
'use strict';
const SNAP = JSON.parse(document.getElementById('snapshot').textContent);
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const f1 = (n) => (Math.round(n * 10) / 10).toFixed(1);
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const CONF_WORD = {H: 'High', M: 'Medium', L: 'Low'};
const SRC_WORD = {tape: 'Tape measure', scan: 'Scan', photo: 'Photo', doc: 'Document', owner: 'You (owner)', assumed: 'Assumed', derived: 'Computed', proposal: 'Proposed (planned)'};
const APPLIANCES = new Set(['range', 'refrigerator', 'dishwasher', 'wine-cooler', 'microwave', 'wall-oven', 'cooktop', 'freezer', 'washer', 'dryer']);
const LABELS = {range: 'R', refrigerator: 'F', dishwasher: 'DW', sink: 'S', fireplace: 'FP', 'wine-cooler': 'WC'};
const ZONE_KINDS = new Set(['kitchen', 'dining', 'living']);
const THREE_SRC = [
  ['https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js', 'sha384-vV17nr/rMaJqmeZkFUzXLpHdQ+ME5QHKdydaqqN+3Ga39RJlNrTatJxHwGV4ml2C'],
  ['https://cdn.jsdelivr.net/npm/three@0.147.0/examples/js/controls/OrbitControls.js', 'sha384-I0DMsfimAPIqWT8lF+oA997gRgdUi3jhidoTq3fN0zmn35smXZukD01FLnsPRU9i'],
];
const TOP_IN = 1.5;   // countertop slab drawn over a cabinet whose top is cut
const CUT_IN = 30;   // cutaway wall height
const SEVERITIES = ['ERROR', 'WARN', 'INFO', 'SKIP'];
const SEV_GROUP = {ERROR: 'Errors', WARN: 'Warnings', INFO: 'For your information', SKIP: 'Not checked'};

function fmtDate(d) {
  if (!d) return 'no date';
  const [y, m, dd] = d.split('-').map(Number);
  return `${MONTHS[m - 1]} ${dd}, ${y}`;
}
function ftin(inches, half) {
  const step = half ? 0.5 : 1;
  const t = Math.round(inches / step) * step;
  const ft = Math.floor(t / 12);
  const i = t - ft * 12;
  const whole = Math.floor(i);
  const frac = i - whole >= 0.5 ? '½' : '';
  return `${ft}′ ${whole}${frac}″`;
}
const hasConflict = (vals) => vals.some((v) => v && v.conflict);
const itemConflict = (it) => hasConflict(Object.values(it.dims)) || hasConflict((it.clearances || []).map((c) => c.value));
const box = (pts) => [Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))];
const overlaps = (a, c) => { const A = box(a), C = box(c); return A[0] < C[2] - 1 && C[0] < A[2] - 1 && A[1] < C[3] - 1 && C[1] < A[3] - 1; };
const zoneClass = (kind) => 'z-' + (ZONE_KINDS.has(kind) ? kind : 'other');
const area = (pts) => Math.abs(pts.reduce((a, p, i) => { const q = pts[(i + 1) % pts.length]; return a + p[0] * q[1] - q[0] * p[1]; }, 0)) / 2;
const centroid = (pts) => [pts.reduce((a, p) => a + p[0], 0) / pts.length, pts.reduce((a, p) => a + p[1], 0) / pts.length];

// ------------------------------------------------------------------ index
// What is drawn: the house as built, or (in a scenario) as built with the scenario's rooms swapped in.
const SCENARIOS = SNAP.scenarios || [];
let FLOORS = SNAP.floors;
const byId = new Map();
const scenarioOf = (id) => SCENARIOS.find((x) => x.id === id) || null;
const scnLabel = (sc) => (SCENARIOS.some((o) => o !== sc && o.title === sc.title) ? `${sc.title} · option ${sc.option}` : sc.title);
function reindex(scId) {
  const sc = scenarioOf(scId);
  FLOORS = !sc ? SNAP.floors : SNAP.floors.map((fl) => ({...fl, rooms: fl.rooms.map((r) => {
    const ch = sc.rooms.find((x) => x.room === r.id);
    return ch ? {...r, items: ch.items, ghosts: ch.removed} : r;
  })}));
  byId.clear();
  for (const fl of FLOORS) for (const r of fl.rooms) {
    byId.set(r.id, {type: 'room', room: r, obj: r});
    for (const z of r.zones) byId.set(z.id, {type: 'zone', room: r, obj: z});
    for (const sf of r.soffits || []) byId.set(sf.id, {type: 'soffit', room: r, obj: sf});
    for (const w of r.walls) byId.set(w.id, {type: 'wall', room: r, obj: w});
    for (const o of r.openings) byId.set(o.id, {type: 'opening', room: r, obj: o});
    for (const it of r.items) byId.set(it.id, {type: 'item', room: r, obj: it});
    for (const it of r.ghosts || []) byId.set(it.id, {type: 'item', room: r, obj: it, ghost: true});
  }
}
reindex(null);
const checklistFor = (id) => {
  const found = [];
  for (const [rid, cl] of Object.entries(SNAP.checklists)) for (const it of cl.items) if (it.entities.includes(id)) found.push({rid, it});
  return found;
};

const state = {floor: SNAP.floors[0]?.id, mode: 'zones', dims: true, sel: null, tab: 'plan', walls: 'cut', scn: null, hl: [], flag: null};
const scenario = () => scenarioOf(state.scn);
const floor = () => FLOORS.find((f) => f.id === state.floor) || FLOORS[0];
const findings = () => (scenario() ? scenario().findings : SNAP.findings);
const selIds = () => new Set([state.sel, ...state.hl].filter(Boolean));
const three = {started: false, ready: false, needs: true};   // 3D state, filled in when the tab first opens
let flash = null;                                            // checklist item to highlight after a jump

// ------------------------------------------------------------------ header and floors
function renderHeader() {
  const fl = floor();
  if (!fl) { $('#eyebrow').textContent = 'No rooms yet'; return; }
  const tb = $('#title');
  if (fl.rooms.length === 1) {
    const r = fl.rooms[0];
    $('#eyebrow').textContent = fl.name; tb.textContent = r.name; tb.disabled = false;
    tb.setAttribute('data-id', r.id); tb.setAttribute('aria-label', `${r.name}: room details`);
  } else {
    $('#eyebrow').textContent = SNAP.house.name; tb.textContent = fl.name; tb.disabled = true;
    tb.removeAttribute('data-id'); tb.removeAttribute('aria-label');
  }
  document.title = `${$('#title').textContent} · viewer`;
  renderScenarioUi();
  for (const box of ['#plan-floors', '#three-floors']) {
    $(box).innerHTML = FLOORS.length < 2 ? '' : FLOORS.map((f) =>
      `<button type="button" class="chip" data-floor="${esc(f.id)}" aria-pressed="${f.id === state.floor}">${esc(f.name)}</button>`).join('');
  }
}

// ------------------------------------------------------------------ scenarios
function renderScenarioUi() {
  const sc = scenario(), btn = $('#scenario-btn'), banner = $('#banner');
  btn.disabled = !SCENARIOS.length;
  btn.classList.toggle('proposed', !!sc);
  $('#scenario-label').textContent = sc ? 'Proposed' : 'As-built';
  btn.title = SCENARIOS.length ? 'Switch between the house as built and a proposed layout' : 'No proposed layouts yet';
  btn.setAttribute('aria-haspopup', 'menu');
  btn.setAttribute('aria-expanded', String(!$('#scenario-menu').hidden));
  btn.setAttribute('aria-label', SCENARIOS.length ? `Scenario: ${sc ? `proposed, ${scnLabel(sc)}` : 'as-built'}. Change scenario` : 'Scenario: as-built. No proposed layouts yet');
  $('#scenario-menu').innerHTML = [[null, 'As-built', 'the house as it stands'], ...SCENARIOS.map((x) => [x.id, scnLabel(x), 'proposed, not built'])].map(([id, name, sub]) =>
    `<button type="button" role="menuitemradio" data-scn="${esc(id ?? '')}" aria-checked="${(id ?? null) === state.scn}"><span>${esc(name)}</span><small>${esc(sub)}</small></button>`).join('');
  banner.hidden = !sc;
  $('#banner-legend').hidden = !sc;
  banner.innerHTML = sc ? `<span>Proposed: ${esc(scnLabel(sc))} — not built</span><button type="button" class="link" data-scn="" aria-label="Back to as-built">‹ As-built</button>` : '';
}
function setScenario(id) {
  if ((id || null) === state.scn) return;
  state.scn = id || null;
  state.hl = []; state.flag = null;
  reindex(state.scn);
  closeSheet(); renderHeader(); renderLegend(); renderFlagBar(); renderReview(); renderCapture();
  view.k = 1; view.x = 0; view.y = 0; drawPlan();
  if (three.ready) buildThree(true);
}
function toggleMenu(open) {
  const m = $('#scenario-menu');
  m.hidden = !open;
  $('#scenario-btn').setAttribute('aria-expanded', String(open));
  if (open) $('[aria-checked=true]', m)?.focus();
}
$('#scenario-btn').addEventListener('click', () => toggleMenu($('#scenario-menu').hidden));
document.addEventListener('click', (e) => {
  const pick = e.target.closest('[data-scn]');
  if (pick) { toggleMenu(false); setScenario(pick.getAttribute('data-scn')); return; }
  if (!$('#scenario-menu').hidden && !e.target.closest('#scenario-btn')) toggleMenu(false);
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#scenario-menu').hidden) { toggleMenu(false); $('#scenario-btn').focus(); } });
$('#scenario-btn').addEventListener('keydown', (e) => { if (e.key === 'ArrowDown' && !e.currentTarget.disabled) { e.preventDefault(); toggleMenu(true); } });
$('#scenario-menu').addEventListener('keydown', (e) => {
  const items = $$('button', e.currentTarget), i = items.indexOf(document.activeElement), n = items.length;
  const to = {ArrowDown: (i + 1) % n, ArrowUp: (i - 1 + n) % n, Home: 0, End: n - 1}[e.key];
  if (to !== undefined) { e.preventDefault(); items[to].focus(); }
  else if (e.key === 'Tab') { toggleMenu(false); $('#scenario-btn').focus(); }   // the Tab itself then moves on from the button
});
$('#scenario-menu').addEventListener('focusout', (e) => {
  const to = e.relatedTarget;
  if (to && !e.currentTarget.contains(to) && to !== $('#scenario-btn')) toggleMenu(false);
});

// ------------------------------------------------------------------ plan
const svg = $('#plan');
const view = {k: 1, x: 0, y: 0};
function applyView() {
  const g = $('#pz', svg);
  if (g) g.setAttribute('transform', `translate(${view.x} ${view.y}) scale(${view.k})`);
  $('#plan-fit').hidden = view.k === 1 && view.x === 0 && view.y === 0;
}

function drawPlan() {
  const W = svg.clientWidth, H = svg.clientHeight, fl = floor();
  if (!W || !H || !fl || !fl.rooms.length) { svg.innerHTML = ''; return; }
  const b = fl.rooms.reduce((a, r) => [Math.min(a[0], r.bounds[0]), Math.min(a[1], r.bounds[1]), Math.max(a[2], r.bounds[2]), Math.max(a[3], r.bounds[3])],
    [Infinity, Infinity, -Infinity, -Infinity]);
  const pad = state.dims ? 36 : 14;
  const s = Math.min((W - 2 * pad) / (b[2] - b[0]), (H - 2 * pad) / (b[3] - b[1]));
  const ox = (W - (b[2] - b[0]) * s) / 2, oy = (H - (b[3] - b[1]) * s) / 2;
  const P = (x, y) => [ox + (x - b[0]) * s, oy + (b[3] - y) * s];
  const pt = (p) => P(p[0], p[1]).map((v) => v.toFixed(1)).join(',');
  const path = (pts) => 'M' + pts.map(pt).join('L') + 'Z';
  const out = [], dimsOut = [];   // dimension strings go last, so nothing hides a label
  for (const r of fl.rooms) {
    if (r.zones.length) {
      for (const z of r.zones) out.push(`<path class="zone ${zoneClass(z.kind)}" data-id="${esc(z.id)}" data-v="${esc(z.id)}" d="${path(z.polygon)}"/>`);
      for (const z of r.zones) out.push(`<path class="zline" d="${path(z.polygon)}"/>`);
    } else out.push(`<path class="zone z-other" data-id="${esc(r.id)}" data-v="${esc(r.id)}" d="${path(r.outline)}"/>`);
  }
  // Ghost labels are placed once for the whole floor, so a label can't land on the next room's wall, label or dimension.
  const taken = [];   // boxes a label must keep off: item labels, walls, wall-length strings, labels already placed: [x0, y0, x1, y1]
  const bodies = [], planned = [];   // each item's screen box; the planned ones also stop a leader line
  const ghostOut = new Map();
  const hit = (a, c) => Math.max(0, Math.min(a[2], c[2]) - Math.max(a[0], c[0])) * Math.max(0, Math.min(a[3], c[3]) - Math.max(a[1], c[1]));
  const boxOf = (it) => {
    const q = (it.outline || it.footprint).map((p) => P(p[0], p[1]));
    return [Math.min(...q.map((p) => p[0])), Math.min(...q.map((p) => p[1])), Math.max(...q.map((p) => p[0])), Math.max(...q.map((p) => p[1]))];
  };
  for (const r of fl.rooms) {
    for (const it of r.items) {
      if (it.z0 < 40) { bodies.push(boxOf(it)); if (it.plan) planned.push(boxOf(it)); }
      const lab = LABELS[it.kind];
      const fp = it.footprint.map((p) => P(p[0], p[1]));
      const span = Math.min(Math.hypot(fp[1][0] - fp[0][0], fp[1][1] - fp[0][1]), Math.hypot(fp[2][0] - fp[1][0], fp[2][1] - fp[1][1]));
      if (!lab || span < 14 || it.z0 >= 40) continue;
      const [cx, cy] = centroid(fp), hw = lab.length * 3.4 + 2;
      taken.push([cx - hw, cy - 8, cx + hw, cy + 5]);
    }
    for (const w of r.walls) {   // a wall is no place for a label either (a slanted one is covered in small steps)
      const [ax, ay] = P(...w.a), [bx, by] = P(...w.b), n = Math.max(1, Math.ceil(Math.hypot(bx - ax, by - ay) / 10));
      for (let i = 0; i <= n; i++) { const x = ax + (bx - ax) * i / n, y = ay + (by - ay) * i / n; taken.push([x - 3, y - 3, x + 3, y + 3]); }
    }
    if (state.dims) for (const w of r.walls) {   // nor the wall-length strings beside the walls (same placement as below)
      if (w.length.v < 30 || Math.hypot(w.b[0] - w.a[0], w.b[1] - w.a[1]) * s < 48) continue;
      const [x1, y1] = P(...w.a), [x2, y2] = P(...w.b), nx = w.out[0], ny = -w.out[1];
      const mx = (x1 + x2) / 2 + nx * 15, my = (y1 + y2) / 2 + ny * 15, ang = Math.atan2(y2 - y1, x2 - x1);
      const hx = Math.abs(Math.cos(ang)) * 22 + Math.abs(Math.sin(ang)) * 7, hy = Math.abs(Math.sin(ang)) * 22 + Math.abs(Math.cos(ang)) * 7;
      taken.push([mx - hx, my - hy, mx + hx, my + hy]);
    }
  }
  // does the segment (a to b) cross the box?
  const crosses = (a, b, q) => {
    let t0 = 0, t1 = 1;
    for (const [p, d, lo, hi] of [[a[0], b[0] - a[0], q[0], q[2]], [a[1], b[1] - a[1], q[1], q[3]]]) {
      if (Math.abs(d) < 1e-9) { if (p < lo || p > hi) return false; continue; }
      let u = (lo - p) / d, v = (hi - p) / d;
      if (u > v) [u, v] = [v, u];
      t0 = Math.max(t0, u); t1 = Math.min(t1, v);
      if (t0 > t1) return false;
    }
    return true;
  };
  for (const r of fl.rooms) {
    const lines = [];
    const rb = [P(r.bounds[0], r.bounds[3]), P(r.bounds[2], r.bounds[1])];   // the room's own box on screen: labels belong inside it
    for (const it of r.ghosts || []) {   // "Removed: <name>": inside the ghost when it fits, else where it covers least
      const [x0, y0, x1, y1] = boxOf(it);
      const full = `Removed: ${it.name}`, room = Math.max(12, Math.floor((W - 12) / 6.6));   // ~6.1 px a character at 10.5 px, semibold; room for wider fonts
      const text = full.length > room ? full.slice(0, room - 1) + '…' : full;
      const hw = text.length * 3.3 + 3, mx = (x0 + x1) / 2, my = (y0 + y1) / 2;   // half width, with slack for wider fonts
      const box = ([x, y]) => [x - hw, y - 10, x + hw, y + 4];
      const inside = (x1 - x0) >= 2 * hw + 4 && (y1 - y0) >= 16;
      const cl = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
      const near = (lx, ly) => lx + hw >= x0 - 8 && lx - hw <= x1 + 8 && ly + 4 >= y0 - 8 && ly - 10 <= y1 + 8;
      const lead = (lx, ly) => { const ex = cl(lx, x0, x1), ey = cl(ly - 3.5, y0, y1); return [[ex, ey], [cl(ex, lx - hw, lx + hw), cl(ey, ly - 10, ly + 4)]]; };
      const spots = [];
      const cx = cl(mx, hw + 2, W - hw - 2);   // a long label slides along the row rather than off the plan
      for (const d of inside ? [0] : [12, 26, 40, 64, 90]) {
        const ring = d ? [[cx, y1 + d], [cx, y0 - d + 7], [x1 + hw + d - 9, my + 3.5], [x0 - hw - d + 9, my + 3.5],
          [x1 + hw + d - 9, y1 + d], [x0 - hw - d + 9, y1 + d], [x1 + hw + d - 9, y0 - d + 7], [x0 - hw - d + 9, y0 - d + 7]] : [[mx, my + 3.5]];
        for (const c of ring) spots.push([c, d]);
      }
      let best = null;
      for (const [c, d] of spots) {
        const q = box(c);
        if (q[0] < 2 || q[2] > W - 2 || q[1] < 2 || q[3] > H - 2) continue;
        const out = q[0] < rb[0][0] || q[2] > rb[1][0] || q[1] < rb[0][1] || q[3] > rb[1][1];
        const [ea, eb] = near(c[0], c[1]) ? [null, null] : lead(c[0], c[1]);
        const cost = 1000 * taken.reduce((n, t) => n + (hit(q, t) > 0), 0) + 0.08 * bodies.reduce((n, t) => n + hit(q, t), 0) + d + (out ? 150 : 0)
          + 300 * planned.reduce((n, t) => n + (hit(q, t) > 0 || (ea && crosses(ea, eb, t)) ? 1 : 0), 0);
        const dist = Math.hypot(c[0] - mx, c[1] - my);
        if (!best || cost < best.cost - 5 || (cost <= best.cost + 5 && dist < best.dist)) best = {c, d, cost, dist};
      }
      const [lx, ly] = best ? best.c : [cl(mx, hw + 2, W - hw - 2), Math.min(y1 + 12, H - 6)];
      taken.push(box([lx, ly]));
      if (!near(lx, ly)) {   // a thin leader from the label to its ghost
        const [[ex, ey], [tx, ty]] = lead(lx, ly);
        lines.push(`<line class="ghostlead" x1="${ex.toFixed(1)}" y1="${ey.toFixed(1)}" x2="${tx.toFixed(1)}" y2="${ty.toFixed(1)}"/>`);
      }
      lines.push(`<text class="ghostlab" data-id="${esc(it.id)}" x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle">${esc(text)}</text>`);
    }
    ghostOut.set(r.id, lines);
  }
  for (const r of fl.rooms) {
    for (const it of r.ghosts || []) out.push(`<path class="it ghost" data-id="${esc(it.id)}" data-v="${esc(it.id)}" d="${path(it.outline || it.footprint)}"/>`);
    const items = [...r.items].sort((a, c) => (a.z0 >= 40) - (c.z0 >= 40) || (a.cls === 'fixture') - (c.cls === 'fixture'));
    for (const it of items) {
      const cls = it.z0 >= 40 ? 'upper' : it.cls === 'object' ? 'object' : APPLIANCES.has(it.kind) ? 'appl' : 'fixture';
      const plan = it.plan ? ` planned" data-plan="${it.plan}` : '';
      out.push(`<path class="it ${cls} c${itemConflict(it) ? 'X' : it.conf}${plan}" data-id="${esc(it.id)}" data-v="${esc(it.id)}" d="${path(it.outline || it.footprint)}"/>`);
    }
    for (const sf of r.soffits || []) out.push(`<path class="soffit" data-id="${esc(sf.id)}" data-v="${esc(sf.id)}" d="${path(sf.polygon)}"/>`);
    out.push(...(ghostOut.get(r.id) || []));
    for (const w of r.walls) out.push(`<line class="wall c${w.length.conflict ? 'X' : w.conf}" data-v="${esc(w.id)}" x1="${P(...w.a)[0].toFixed(1)}" y1="${P(...w.a)[1].toFixed(1)}" x2="${P(...w.b)[0].toFixed(1)}" y2="${P(...w.b)[1].toFixed(1)}"/>`);
    const openHits = [];
    for (const o of r.openings) {
      const [x1, y1] = P(...o.a), [x2, y2] = P(...o.b);
      const L = Math.hypot(x2 - x1, y2 - y1) || 1, nx = -(y2 - y1) / L * 5, ny = (x2 - x1) / L * 5;
      const ln = (cls, a, c, d, e, extra = '') => `<line class="${cls}"${extra} x1="${a.toFixed(1)}" y1="${c.toFixed(1)}" x2="${d.toFixed(1)}" y2="${e.toFixed(1)}"/>`;
      out.push(ln('gap', x1, y1, x2, y2));
      if (o.kind === 'window') out.push(ln('glass', x1 + nx * 0.4, y1 + ny * 0.4, x2 + nx * 0.4, y2 + ny * 0.4) + ln('glass', x1 - nx * 0.4, y1 - ny * 0.4, x2 - nx * 0.4, y2 - ny * 0.4));
      out.push(ln('jamb', x1 - nx, y1 - ny, x1 + nx, y1 + ny) + ln('jamb', x2 - nx, y2 - ny, x2 + nx, y2 + ny));
      openHits.push(ln('hit', x1, y1, x2, y2, ` data-id="${esc(o.id)}" data-v="${esc(o.id)}"`));
    }
    for (const w of r.walls) {
      const [x1, y1] = P(...w.a), [x2, y2] = P(...w.b);
      out.push(`<line class="hit" data-id="${esc(w.id)}" x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"/>`);
    }
    const uppers = r.items.filter((it) => it.z0 >= 40);
    for (const it of uppers) out.push(`<path class="hitpoly" data-id="${esc(it.id)}" d="${path(it.footprint)}"/>`);
    for (const it of r.items) {   // a cabinet or appliance under a wall cabinet keeps its own taps
      if (it.z0 < 40 && uppers.some((u) => overlaps(u.footprint, it.footprint))) out.push(`<path class="hitpoly" data-id="${esc(it.id)}" d="${path(it.footprint)}"/>`);
    }
    out.push(...openHits);
    if (state.dims) for (const w of r.walls) {
      if (w.length.v < 30 || Math.hypot(w.b[0] - w.a[0], w.b[1] - w.a[1]) * s < 48) continue;
      const [x1, y1] = P(...w.a), [x2, y2] = P(...w.b);
      const nx = w.out[0], ny = -w.out[1], off = 15;
      const ax = x1 + nx * off, ay = y1 + ny * off, bx = x2 + nx * off, by = y2 + ny * off;
      let ang = Math.atan2(by - ay, bx - ax) * 180 / Math.PI;
      if (ang > 90) ang -= 180; else if (ang <= -90) ang += 180;
      const mx = (ax + bx) / 2, my = (ay + by) / 2, tx = nx * 4, ty = ny * 4;
      dimsOut.push(`<g class="dim"><line x1="${ax.toFixed(1)}" y1="${ay.toFixed(1)}" x2="${bx.toFixed(1)}" y2="${by.toFixed(1)}"/>` +
        `<line x1="${(ax - tx).toFixed(1)}" y1="${(ay - ty).toFixed(1)}" x2="${(ax + tx).toFixed(1)}" y2="${(ay + ty).toFixed(1)}"/>` +
        `<line x1="${(bx - tx).toFixed(1)}" y1="${(by - ty).toFixed(1)}" x2="${(bx + tx).toFixed(1)}" y2="${(by + ty).toFixed(1)}"/>` +
        `<g transform="translate(${mx.toFixed(1)} ${my.toFixed(1)}) rotate(${ang.toFixed(1)})"><rect x="-22" y="-7" width="44" height="14" rx="3"/>` +
        `<text y="3.5" text-anchor="middle">${w.length.conflict ? '≠ ' : ''}${ftin(w.length.v)}</text></g></g>`);
    }
  }
  const north = `<g class="north" aria-hidden="true" transform="translate(${W - 20} 18)"><path d="M0,-10 L6,6 L0,2 L-6,6 Z"/><text y="18" text-anchor="middle">N</text></g>`;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.innerHTML = `<g id="pz" class="${state.mode === 'conf' ? 'conf' : ''}">${out.join('')}${dimsOut.join('')}</g>${north}`;
  for (const t of svg.querySelectorAll('.ghostlab')) {   // fonts differ: measure, and nudge a label back inside the plan
    let b; try { b = t.getBBox(); } catch (e) { continue; }
    const dx = b.x < 2 ? 2 - b.x : (b.x + b.width > W - 2 ? (W - 2) - (b.x + b.width) : 0);
    if (dx) t.setAttribute('x', (parseFloat(t.getAttribute('x')) + dx).toFixed(1));
  }
  applyView();
  markSelected();
}

function renderLegend() {
  const fl = floor();
  if (!fl) return;
  const parts = [];
  if (state.mode === 'zones') {
    const seen = new Map();
    for (const r of fl.rooms) for (const z of r.zones) if (!seen.has(z.name)) seen.set(z.name, zoneClass(z.kind));
    for (const [name, cls] of seen) parts.push(`<span><i class="sw" style="background:var(--${cls})"></i>${esc(name)}</span>`);
  } else {
    parts.push(`<span class="cb H">High · taped</span><span class="cb M">Medium · scan</span><span class="cb L">Low · assumed</span>`);
    const clashes = fl.rooms.reduce((n, r) => n + r.walls.filter((w) => w.length.conflict).length + r.items.filter(itemConflict).length, 0);
    if (clashes) parts.push(`<span class="cb X">${clashes === 1 ? '1 taped value doesn’t' : `${clashes} taped values don’t`} match the model</span>`);
  }
  if (scenario()) {
    parts.push('<span><i class="sw plan"></i>Proposed</span><span><i class="sw ghost"></i>Removed</span>');
  }
  // where most sizes come from
  const tally = new Map();
  for (const r of fl.rooms) {
    for (const w of r.walls) { const k = `${w.length.src}|${w.length.ref}|${w.length.date}`; tally.set(k, (tally.get(k) || 0) + 1); }
    for (const it of r.items) for (const d of Object.values(it.dims)) if (d) { const k = `${d.src}|${d.ref}|${d.date}`; tally.set(k, (tally.get(k) || 0) + 1); }
  }
  const top = [...tally.entries()].sort((a, c) => c[1] - a[1])[0];
  if (top) {
    const [src, ref, date] = top[0].split('|');
    parts.push(`<span>Most sizes: ${esc(sourceName({src, ref: ref === 'null' ? null : ref}))}, ${esc(fmtDate(date === 'null' ? null : date))}</span>`);
  }
  const t = SNAP.tape.checks;
  parts.push(`<span>${t ? `${t} tape check${t === 1 ? '' : 's'} on file` : 'No tape checks yet'}</span>`);
  $('#plan-legend').innerHTML = parts.join('');
}

// pan, pinch and tap on the plan
const pointers = new Map();
let gesture = null;
const local = (e) => { const r = svg.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
svg.addEventListener('pointerdown', (e) => {
  svg.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, local(e));
  const pts = [...pointers.values()];
  if (pts.length === 1) gesture = {type: 'pan', start: pts[0], v: {...view}, moved: false, target: e.target};
  else if (pts.length === 2) {
    const m = [(pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2];
    gesture = {type: 'pinch', d0: Math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]) || 1, m0: m, v: {...view}, moved: true};
  }
});
svg.addEventListener('pointermove', (e) => {
  if (!pointers.has(e.pointerId) || !gesture) return;
  pointers.set(e.pointerId, local(e));
  const pts = [...pointers.values()];
  if (gesture.type === 'pan' && pts.length === 1) {
    const dx = pts[0][0] - gesture.start[0], dy = pts[0][1] - gesture.start[1];
    if (!gesture.moved && Math.hypot(dx, dy) < 6) return;
    gesture.moved = true;
    view.x = gesture.v.x + dx; view.y = gesture.v.y + dy; applyView();
  } else if (gesture.type === 'pinch' && pts.length === 2) {
    const m = [(pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2];
    const d = Math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]);
    const k = Math.min(8, Math.max(1, gesture.v.k * d / gesture.d0));
    const cx = (gesture.m0[0] - gesture.v.x) / gesture.v.k, cy = (gesture.m0[1] - gesture.v.y) / gesture.v.k;
    view.k = k; view.x = m[0] - cx * k; view.y = m[1] - cy * k; applyView();
  }
});
function endPointer(e) {
  if (!pointers.has(e.pointerId)) return;
  pointers.delete(e.pointerId);
  if (gesture && gesture.type === 'pan' && !gesture.moved && pointers.size === 0) {
    const hit = gesture.target.closest && gesture.target.closest('[data-id]');
    if (hit) openSheet(hit.getAttribute('data-id')); else closeSheet();
  }
  if (pointers.size === 0) gesture = null;
  else if (pointers.size === 1) { const p = [...pointers.values()][0]; gesture = {type: 'pan', start: p, v: {...view}, moved: true}; }
}
svg.addEventListener('pointerup', endPointer);
svg.addEventListener('pointercancel', (e) => {
  pointers.delete(e.pointerId);
  if (!pointers.size) gesture = null;
  else if (pointers.size === 1) { const q = [...pointers.values()][0]; gesture = {type: 'pan', start: q, v: {...view}, moved: true}; }
});
svg.addEventListener('wheel', (e) => {
  e.preventDefault();
  const k = Math.min(8, Math.max(1, view.k * Math.exp(-e.deltaY * 0.002)));
  const [ex, ey] = local(e);
  const cx = (ex - view.x) / view.k, cy = (ey - view.y) / view.k;
  view.k = k; view.x = ex - cx * k; view.y = ey - cy * k; applyView();
}, {passive: false});
$('#plan-fit').addEventListener('click', () => { view.k = 1; view.x = 0; view.y = 0; applyView(); });
const planObserver = new ResizeObserver(() => drawPlan());
planObserver.observe(svg);

function markSelected() {
  const ids = selIds();
  const marked = (el) => ids.has(el.getAttribute('data-v'));
  $$('.selected', svg).forEach((el) => el.classList.remove('selected'));
  $$('[data-v]', svg).filter((el) => !el.classList.contains('hit') && marked(el)).forEach((el) => el.classList.add('selected'));
  $$('.hit', svg).forEach((el) => {
    const on = marked(el);
    el.style.stroke = on ? 'var(--accent)' : ''; el.style.strokeWidth = on ? '6' : '';
  });
  three.highlight && three.highlight(ids);
}

// ------------------------------------------------------------------ detail sheet
function sourceName(p) {
  if (!p) return 'Unknown';
  const ev = p.ref && SNAP.evidence[p.ref];
  if (p.src === 'scan' && ev) return `${ev.app || 'Scanner'} scan`;
  if (p.src === 'tape') return 'Tape measure';
  if (ev && (p.src === 'doc' || p.src === 'photo')) return ev.title;
  return SRC_WORD[p.src] || p.src;
}
function confBadge(p, long) {
  if (!p) return '<span class="cb miss">Missing</span>';
  let text = CONF_WORD[p.conf];
  if (long && p.src === 'scan' && p.conf !== 'H') text += ' · not tape-checked';
  if (long && p.src === 'tape') text += ' · taped';
  if (long && p.src === 'assumed') text += ' · assumed';
  return `<span class="cb ${p.conf}">${esc(text)}</span>`;
}
const sameProv = (a, c) => a && c && a.src === c.src && a.ref === c.ref && a.date === c.date && a.conf === c.conf;
function dimCell(label, v, base) {
  if (!v) return `<div class="dim-cell none"><span class="k">${esc(label)}</span><span class="v">Not recorded</span></div>`;
  const extra = sameProv(v, base) ? '' : ` ${confBadge(v)} <span>${esc(sourceName(v))}</span>`;
  const c = v.conflict;
  const clash = c ? `<span class="x">Doesn’t match: ${esc(sourceName(c))} says ${f1(c.v)} in (${c.delta > 0 ? '+' : '−'}${f1(Math.abs(c.delta))})</span>` : '';
  return `<div class="dim-cell"><span class="k">${esc(label)}</span><span class="v num">${f1(v.v)} in</span>` +
    `<span class="f"><span>${ftin(v.v, true)}</span>${extra}</span>${clash}</div>`;
}
function provBlock(p) {
  const ev = p.ref && SNAP.evidence[p.ref];
  return `<dl class="prov"><dt>Source</dt><dd>${esc(sourceName(p))}</dd><dt>Date</dt><dd>${esc(fmtDate(p.date))}</dd>` +
    `<dt>Confidence</dt><dd>${confBadge(p, true)}</dd>` +
    (p.ref ? `<dt>Evidence</dt><dd class="num" style="font-size:12px">${esc(p.ref)}</dd>` : '') +
    (ev && p.src !== 'tape' && ev.title ? `<dt>Record</dt><dd>${esc(ev.title)}</dd>` : '') +
    (p.note ? `<dt>Note</dt><dd>${esc(p.note)}</dd>` : '') + '</dl>';
}
function cornerText(c) {
  const name = c.corner;
  return `${name[0].toUpperCase()}${name.slice(1)} corner: ${+c.size.toFixed(2)} in ${c.shape === 'clip' ? 'angled cut' : 'rounded'}`;
}
function zoneName(room, zid) { const z = room.zones.find((x) => x.id === zid); return z ? z.name : null; }

function openSheet(id) {
  const e = byId.get(id);
  if (!e) return;
  state.sel = id;
  markSelected();
  const {type, room, obj} = e;
  let title = '', sub = '', body = '';
  if (type === 'item') {
    const it = obj;
    title = it.name;
    sub = [zoneName(room, it.zone) && `${zoneName(room, it.zone)} zone`, it.cls === 'fixture' ? 'built-in' : 'movable'].filter(Boolean).join(' · ');
    const mark = e.ghost ? ['removed', 'Removed', 'Removed in this proposal; shown as a dashed ghost on the plan.']
      : it.plan ? [it.plan, it.plan === 'added' ? 'New' : 'Changed', it.plan === 'added' ? 'Added in this proposal.' : 'Edited in this proposal.'] : null;
    if (mark) body += `<p class="note"><span class="tag ${mark[0]}">${mark[1]}</span> ${mark[2]} <b>Not built.</b></p>`;
    const [l1, l2] = it.kind === 'island' || it.kind === 'peninsula' ? ['Length', 'Width'] : ['Width', 'Depth'];
    body += `<div class="dims">${dimCell(l1, it.dims.width, it.prov)}${dimCell(l2, it.dims.depth, it.prov)}${dimCell('Height', it.dims.height, it.prov)}` +
      (it.dims.mount_height ? dimCell('Off the floor', it.dims.mount_height, it.prov)
        : it.mount_known === false ? `<div class="dim-cell none"><span class="k">Off the floor</span><span class="v">Not recorded</span><span class="f">Drawn at ${f1(it.z0)} in</span></div>` : '') + '</div>';
    body += provBlock(it.prov);
    if (it.label && !it.label.startsWith('RoomPlan') && it.label !== it.name) body += `<p class="note">${esc(it.label)}</p>`;
    if (it.notes) body += `<p class="note">${esc(it.notes)}</p>`;
    if (it.corners && it.corners.length) {
      body += '<div class="block"><h3>Corners</h3><div class="rows">' + it.corners.map((c) =>
        `<div><span>${esc(cornerText(c))}</span><span>${c.scope === 'top' ? 'countertop only' : 'whole unit'}</span></div>`).join('') +
        (it.corners.some((c) => c.scope === 'top') ? '<p class="note" style="margin-top:6px">The cabinet below stays square; only the countertop is shaped.</p>' : '') +
        (it.corner_warnings || []).map((w) => `<p class="note x" style="margin-top:6px">${esc(w)}</p>`).join('') + '</div></div>';
    }
    if (it.clearances && it.clearances.length) {
      body += '<div class="block"><h3>Clearances</h3><div class="rows">' + it.clearances.map((c) =>
        `<div><span>${esc(c.label)}</span><span><span class="num">${f1(c.value.v)} in</span> ${confBadge(c.value)}</span></div>` +
        (c.value.conflict ? `<div><span class="x">Doesn’t match: computed ${f1(c.value.conflict.v)} in (${c.value.conflict.delta > 0 ? '+' : '−'}${f1(Math.abs(c.value.conflict.delta))})</span></div>` : '')).join('') +
        '</div><p class="note" style="margin-top:6px">Gaps are computed from the two items’ positions until they’re taped.</p></div>';
    }
  } else if (type === 'wall') {
    const w = obj;
    title = `Wall ${w.id.split('-').pop().toUpperCase()}`;
    sub = room.name;
    body += `<div class="dims">${dimCell('Length', w.length, room.prov)}${dimCell('Height', w.height || room.ceiling, room.prov)}${w.thickness ? dimCell('Thickness', w.thickness, room.prov) : ''}</div>`;
    body += provBlock(w.length);
    if (w.notes) body += `<p class="note">${esc(w.notes)}</p>`;
  } else if (type === 'opening') {
    const o = obj;
    title = {door: 'Door', window: 'Window', passage: 'Open passage'}[o.kind];
    sub = `On wall ${o.wall.split('-').pop().toUpperCase()}${o.to ? ` · to ${o.to}` : ''}`;
    body += `<div class="dims">${dimCell('Width', o.width, room.prov)}${o.height ? dimCell('Height', o.height, room.prov) : ''}` +
      `${o.sill ? dimCell('Sill', o.sill, room.prov) : ''}${o.head ? dimCell('Head', o.head, room.prov) : ''}</div>`;
    body += provBlock(o.width);
    if (o.notes) body += `<p class="note">${esc(o.notes)}</p>`;
  } else if (type === 'soffit') {
    title = 'Soffit'; sub = `Boxed-in part below the ceiling · ${room.name}`;
    body += `<div class="dims">${dimCell('Underside', obj.bottom, room.prov)}${dimCell('Ceiling', room.ceiling, room.prov)}</div>`;
    body += provBlock(obj.bottom);
    body += '<p class="note">Nothing under it can be taller than its underside.</p>';
    if (obj.notes) body += `<p class="note">${esc(obj.notes)}</p>`;
  } else if (type === 'zone') {
    const z = obj;
    title = z.name;
    sub = `Zone of ${room.name}`;
    body += `<div class="dims"><div class="dim-cell"><span class="k">Area</span><span class="v num">${f1(area(z.polygon) / 144)} sq ft</span><span class="f">Computed from the outline</span></div></div>`;
    body += provBlock(z.prov);
    if (z.notes) body += `<p class="note">${esc(z.notes)}</p>`;
  } else {
    title = room.name; sub = 'Room';
    body += `<div class="dims"><div class="dim-cell"><span class="k">Area</span><span class="v num">${f1(room.area_sqft)} sq ft</span></div>${dimCell('Ceiling', room.ceiling, room.prov)}</div>`;
    body += provBlock(room.prov);
  }
  const links = (e.ghost || obj.plan ? [] : checklistFor(id).slice(0, 3)).map(({rid, it}) =>
    `<a class="cta" href="#capture" data-flash="${it.n}" data-room="${esc(rid)}">Tape-check it · checklist item ${it.n}</a>`);
  if (type === 'item' && !e.ghost && obj.z0 < 40) {
    for (const u of room.items.filter((x) => x.z0 >= 40 && overlaps(x.footprint, obj.footprint))) {
      links.push(`<button type="button" class="cta alt" data-open="${esc(u.id)}">Above it: ${esc(u.name)}</button>`);
    }
  }
  if (type === 'zone') links.push(`<button type="button" class="cta alt" data-open="${esc(room.id)}">Whole room: ceiling, area, checklist</button>`);
  const fbId = type === 'item' && obj.plan && scenario() ? `${scenario().id}/${obj.id}` : null;
  if (fbId && fbTarget(fbId)) body += `<div class="fb compact" data-fb="${esc(fbId)}"></div>`;
  if (links.length) body += `<div class="links">${links.join('')}</div>`;
  body += `<p class="note">ID for chat: <span class="num">${esc(id)}</span></p>`;
  $('#sheet-title').textContent = title;
  $('#sheet-sub').textContent = sub;
  $('#sheet-body').innerHTML = body;
  refreshFb();
  if ($('#sheet').hidden) returnFocus = document.activeElement;
  $('#sheet').hidden = false;
  $('#sheet-close').focus({preventScroll: true});
}
let returnFocus = null;
function closeSheet() {
  const wasOpen = !$('#sheet').hidden;
  $('#sheet').hidden = true;
  state.sel = null;
  markSelected();
  if (wasOpen && returnFocus && document.contains(returnFocus) && returnFocus !== document.body) returnFocus.focus({preventScroll: true});
  returnFocus = null;
}
$('#sheet-close').addEventListener('click', closeSheet);
$('#title').addEventListener('click', (e) => { const id = e.currentTarget.getAttribute('data-id'); if (id) openSheet(id); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#sheet').hidden) closeSheet(); });
$('#sheet-body').addEventListener('click', (e) => {
  const open = e.target.closest('[data-open]');
  if (open) { openSheet(open.getAttribute('data-open')); return; }
  const a = e.target.closest('a[data-flash]');
  if (!a) return;
  flash = {room: a.getAttribute('data-room'), n: Number(a.getAttribute('data-flash'))};
  closeSheet();
});

// ------------------------------------------------------------------ capture checklist
const tickKey = (rid, it) => `ids-capture:${SNAP.source?.model || 'model'}:${rid}:${it.targets.join(',')}`;
const ticks = new Map();   // works without storage; storage only carries ticks across visits
function getTick(k) {
  if (ticks.has(k)) return ticks.get(k);
  let on = false;
  try { on = localStorage.getItem(k) === '1'; } catch (err) { /* storage unavailable */ }
  ticks.set(k, on);
  return on;
}
function setTick(k, on) {
  ticks.set(k, on);
  try { on ? localStorage.setItem(k, '1') : localStorage.removeItem(k); } catch (err) { /* storage unavailable */ }
}
function renderCapture() {
  const lists = Object.entries(SNAP.checklists);
  let open = 0;
  const asBuilt = scenario() ? '<p class="note" style="margin:0 0 10px">This checklist is for the house as built, not the proposal.</p>' : '';
  if (!lists.length) { $('#capture').innerHTML = '<p class="empty">No capture checklist right now. Claude adds one when the model needs tape checks.</p>'; }
  else {
    $('#capture').innerHTML = asBuilt + lists.map(([rid, cl]) => {
      const room = byId.get(rid)?.obj;
      const zones = (cl.zone || []).map((z) => room && zoneName(room, z)).filter(Boolean).join(', ');
      const done = cl.items.filter((it) => getTick(tickKey(rid, it))).length;
      open += cl.items.length - done;
      return `<div class="cap-head"><h2>${esc(room ? room.name : rid)}${zones ? ` · ${esc(zones.toLowerCase())}` : ''}</h2>` +
        `<div class="bar" aria-hidden="true"><i style="width:${cl.items.length ? 100 * done / cl.items.length : 0}%"></i></div>` +
        `<span class="note">${done} of ${cl.items.length} done · about ${Math.round(cl.minutes)} min. Tick items as you go and send the numbers to Claude in chat. Ticks stay on this phone.</span></div>` +
        `<ol class="cap-list">` + cl.items.map((it) => {
          const k = tickKey(rid, it), on = getTick(k);
          const vals = Object.values(it.current).filter((v) => v !== null && v !== undefined);
          const now = vals.length ? `<span class="num">${vals.map((v) => `${f1(v)} in`).join(' · ')}</span> ${confBadge(it.conf ? {conf: it.conf} : null)}` : confBadge(null);
          return `<li id="cap-${esc(rid)}-${it.n}" class="${on ? 'done' : ''}"><input type="checkbox" id="cb-${esc(rid)}-${it.n}" data-key="${esc(k)}"${on ? ' checked' : ''}>` +
            `<div><label for="cb-${esc(rid)}-${it.n}">${it.n}. ${esc(it.what)}</label><p class="where">${esc(it.where)}</p>` +
            `<div class="now">Model now: ${now}</div></div></li>`;
        }).join('') + '</ol>';
    }).join('');
  }
  const badge = $('#capture-badge');
  badge.hidden = !open; badge.textContent = open;
}
$('#capture').addEventListener('change', (e) => {
  const cb = e.target.closest('input[data-key]');
  if (!cb) return;
  setTick(cb.getAttribute('data-key'), cb.checked);
  renderCapture();
});
function flashItem() {
  if (!flash) return;
  const li = document.getElementById(`cap-${flash.room}-${flash.n}`);
  flash = null;
  if (!li) return;
  li.scrollIntoView({block: 'center'});
  li.classList.add('flash');
  setTimeout(() => li.classList.remove('flash'), 1800);
}

// ------------------------------------------------------------------ review (rules findings)
// ------------------------------------------------------------------ feedback (SPEC §7.2, §7.3)
// One document per target in the page's database, collection `feedback`. Nothing is written on load, only on Save.
const CHIPS = (SNAP.feedback && SNAP.feedback.chips) || [];
const fb = {db: null, state: 'wait', saved: new Map(), draft: new Map(), saving: new Set()};   // state: wait | ready | off
const FB_ICON = {
  up: '<path d="M3 10h4v10H3z"/><path d="m7 10 4-7c1.6 0 2.6 1.1 2.3 2.7L12.6 9H19a2 2 0 0 1 2 2.4l-1.3 6.8A2 2 0 0 1 17.7 20H7"/>',
  down: '<g transform="translate(0 24) scale(1 -1)"><path d="M3 10h4v10H3z"/><path d="m7 10 4-7c1.6 0 2.6 1.1 2.3 2.7L12.6 9H19a2 2 0 0 1 2 2.4l-1.3 6.8A2 2 0 0 1 17.7 20H7"/></g>'};
const fbDocId = (id) => id.replace(/\//g, '__');
const pad2 = (n) => String(n).padStart(2, '0');
const localDate = () => { const d = new Date(); return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`; };
function shortDate(d) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || '');
  if (!m) return '';
  return `${MONTHS[Number(m[2]) - 1]} ${Number(m[3])}${Number(m[1]) === new Date().getFullYear() ? '' : `, ${m[1]}`}`;
}
function fbTarget(id) {
  for (const sc of SCENARIOS) { const t = (sc.targets || []).find((x) => x.id === id); if (t) return {t, sc}; }
  return null;
}
const chipsFor = (verdict) => new Set(CHIPS.filter((c) => c.verdict === verdict).map((c) => c.id));
function fbClean(d) {          // a stored document is untrusted text: keep only what we know how to show
  if (!d || typeof d !== 'object' || (d.verdict !== 'up' && d.verdict !== 'down')) return null;
  const ok = chipsFor(d.verdict);
  return {verdict: d.verdict, chips: (Array.isArray(d.chips) ? d.chips : []).filter((c) => ok.has(c)),
    note: typeof d.note === 'string' ? d.note : '', date: typeof d.date === 'string' ? d.date : '',
    option: typeof d.option === 'string' ? d.option : ''};
}
function fbSaved(id) {         // what is stored for this target, unless it was saved for another option of the scenario
  const s = fb.saved.get(id), info = fbTarget(id);
  return s && info && (!s.option || s.option === info.sc.option) ? s : null;
}
function fbPeek(id) {          // the draft if the owner has touched it, else what is saved (nothing is cached until a touch)
  if (fb.draft.has(id)) return fb.draft.get(id);
  const s = fbSaved(id);
  return s ? {verdict: s.verdict, chips: [...s.chips], note: s.note} : {verdict: null, chips: [], note: ''};
}
function fbDraft(id) {
  if (!fb.draft.has(id)) { const p = fbPeek(id); fb.draft.set(id, {verdict: p.verdict, chips: [...p.chips], note: p.note}); }
  return fb.draft.get(id);
}
function fbDirty(id) {
  const d = fbPeek(id), s = fbSaved(id);
  if (!d.verdict) return false;
  if (!s) return true;
  return d.verdict !== s.verdict || [...d.chips].sort().join() !== [...s.chips].sort().join() || d.note.trim() !== s.note.trim();
}
function fbStatus(id) {
  if (fb.state === 'wait') return 'Getting feedback ready…';
  if (fb.state === 'off') return 'Feedback can’t be saved here';
  if (fb.saving.has(id)) return 'Saving…';
  const s = fbSaved(id);
  if (s && fbDirty(id)) return 'Not saved yet';
  return s ? `Saved ${shortDate(s.date)}`.trim() : '';
}
function fbBody(id) {
  const info = fbTarget(id);
  if (!info) return '';
  const d = fbPeek(id), lock = fb.state !== 'ready' || fb.saving.has(id) ? ' disabled' : '';
  const thumb = (v, label) => `<button type="button" class="fb-thumb ${v}" data-key="v-${v}" data-v="${v}" aria-pressed="${d.verdict === v}"${lock}>` +
    `<svg viewBox="0 0 24 24" aria-hidden="true">${FB_ICON[v]}</svg>${label}</button>`;
  let html = `<h3>${info.t.kind === 'scenario' ? 'What do you think of this proposal?' : 'What do you think of this item?'}</h3>` +
    `<div class="fb-thumbs" role="group" aria-label="Your verdict">${thumb('up', 'Thumbs up')}${thumb('down', 'Thumbs down')}</div>`;
  if (d.verdict) {
    html += `<div class="fb-chips" role="group" aria-label="Why? Optional">` + CHIPS.filter((c) => c.verdict === d.verdict).map((c) =>
      `<button type="button" class="chip" data-key="c-${esc(c.id)}" data-chip="${esc(c.id)}" aria-pressed="${d.chips.includes(c.id)}"${lock}>${esc(c.label)}</button>`).join('') + '</div>' +
      `<label class="fb-note"><span>Note (optional)</span><input type="text" data-key="note" maxlength="280" enterkeyhint="done" value="${esc(d.note)}"${lock}></label>`;
  }
  return html;
}
function renderFb(el) {        // the body is rebuilt; the Save button and the live status stay put, so "Saved" is announced
  const id = el.getAttribute('data-fb');
  if (!$('.fb-body', el)) {
    el.innerHTML = '<div class="fb-body"></div><div class="fb-foot"><button type="button" class="cta fb-save" data-key="save" data-save>Save</button>' +
      '<span class="fb-status" role="status" tabindex="-1"></span></div>';
  }
  const body = $('.fb-body', el), key = body.contains(document.activeElement) ? document.activeElement.getAttribute('data-key') : null;
  if (key === 'note' && fb.draft.has(id)) { syncFb(el); return; }      // never rebuild the field the owner is typing in
  body.innerHTML = fbBody(id);
  const again = key && $(`[data-key="${key}"]`, body);
  if (again && !again.disabled) { again.focus({preventScroll: true}); if (again.type === 'text') again.setSelectionRange(again.value.length, again.value.length); }
  syncFb(el);
}
const refreshFb = () => $$('.fb').forEach(renderFb);
const refreshFbFor = (id) => $$('.fb').filter((el) => el.getAttribute('data-fb') === id).forEach(renderFb);
function syncFb(el) {          // Save and the status follow the state; typing in the note uses only this
  const id = el.getAttribute('data-fb');
  $('.fb-save', el).disabled = fb.state !== 'ready' || fb.saving.has(id) || !fbDirty(id);
  const st = $('.fb-status', el), text = fbStatus(id);
  if (st.textContent !== text) st.textContent = text;
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('.fb button');
  if (!b || b.disabled) return;
  const el = b.closest('.fb'), id = el.getAttribute('data-fb');
  if (b.hasAttribute('data-save')) { fbSave(id); return; }
  const d = fbDraft(id);
  if (b.hasAttribute('data-v')) {
    const v = b.getAttribute('data-v');
    if (d.verdict !== v) { d.verdict = v; const ok = chipsFor(v); d.chips = d.chips.filter((c) => ok.has(c)); }
  } else if (b.hasAttribute('data-chip')) {
    const c = b.getAttribute('data-chip');
    d.chips = d.chips.includes(c) ? d.chips.filter((x) => x !== c) : [...d.chips, c];
  }
  refreshFbFor(id);
});
document.addEventListener('input', (e) => {
  if (!e.target.matches('.fb input')) return;
  const el = e.target.closest('.fb'), id = el.getAttribute('data-fb');
  fbDraft(id).note = e.target.value;
  syncFb(el);                              // Save and the status follow; the field itself is never rebuilt while typing
});
async function fbSave(id) {
  const info = fbTarget(id);
  if (!info || fb.state !== 'ready' || fb.saving.has(id) || !fbDirty(id)) return;   // one write at a time per document
  const d = fbDraft(id), {t, sc} = info;
  const room = t.kind === 'item' ? (sc.rooms.find((r) => r.items.some((i) => i.id === t.item)) || {room: sc.room}).room : sc.room;
  const row = {target: t.id, target_kind: t.kind, verdict: d.verdict,
    chips: CHIPS.filter((c) => c.verdict === d.verdict && d.chips.includes(c.id)).map((c) => c.id),
    scenario: sc.id, option: sc.option, room, date: localDate(), updated: new Date().toISOString()};
  if (d.note.trim()) row.note = d.note.trim();
  fb.saving.add(id); refreshFbFor(id);
  try {
    await fb.db.doc('feedback/' + fbDocId(id)).set(row);
    fb.saved.set(id, fbClean(row));
    fb.draft.delete(id);
  } catch (err) { fb.state = 'off'; }
  fb.saving.delete(id);
  const hadFocus = $$('.fb').some((el) => el.getAttribute('data-fb') === id && el.contains(document.activeElement));
  if (fb.state === 'off') refreshFb(); else refreshFbFor(id);
  if (hadFocus || document.activeElement === document.body) {      // the Save button is now disabled: keep focus in the card
    const st = $$('.fb').find((el) => el.getAttribute('data-fb') === id);
    if (st) $('.fb-status', st).focus({preventScroll: true});
  }
}
function fbLoad(snap) {        // a server-confirmed read of the whole collection
  const next = new Map();
  for (const doc of snap.docs || []) {
    const data = doc.exists ? doc.data() : null, row = fbClean(data);
    if (row && typeof data.target === 'string') next.set(data.target, row);
  }
  for (const [id, row] of fb.saved) if (fb.saving.has(id)) next.set(id, row);    // an unconfirmed save of ours stays
  const changed = [...new Set([...fb.saved.keys(), ...next.keys()])].filter((id) => JSON.stringify(fb.saved.get(id)) !== JSON.stringify(next.get(id)));
  fb.saved = next;
  return changed;
}
async function fbStart() {
  if (!window.claude || typeof window.claude.use !== 'function') { fb.state = 'off'; refreshFb(); return; }
  let timer = null;
  try {
    const db = await window.claude.use('db');
    if (!db) { fb.state = 'off'; refreshFb(); return; }
    fb.db = db;
    timer = setTimeout(() => { if (fb.state === 'wait') { fb.state = 'off'; refreshFb(); } }, 10000);   // covers the read
    db.collection('feedback').onSnapshot((snap) => {       // once, here and nowhere else
      if (snap.metadata && snap.metadata.fromCache) return;   // a cached or empty-from-cache copy proves nothing
      clearTimeout(timer);
      const first = fb.state !== 'ready', changed = fbLoad(snap);
      fb.state = 'ready';
      if (first) refreshFb(); else changed.forEach(refreshFbFor);      // later snapshots touch only the cards that changed
    }, () => { clearTimeout(timer); fb.state = 'off'; refreshFb(); });
  } catch (err) { clearTimeout(timer); fb.state = 'off'; refreshFb(); }
}

let reviewRows = [];
function renderReview() {
  const sc = scenario();
  const rows = findings().map((f) => ({f, mark: sc ? f.change : null}));
  if (sc) rows.push(...sc.gone.map((f) => ({f, mark: 'gone'})));
  const rank = {new: 0, changed: 1, same: 2, gone: 3};
  const sev = (r) => SEVERITIES.indexOf(r.f.severity);
  rows.sort((a, c) => sev(a) - sev(c) || (rank[a.mark] ?? 2) - (rank[c.mark] ?? 2));
  reviewRows = rows;
  const markHtml = ({f, mark}) => {
    if (mark === 'new') return '<span class="mark new">New</span>';
    if (mark === 'gone') return '<span class="mark gone">Gone</span>';
    if (mark === 'changed') return `<span class="mark changed">Changed · ${f.was.severity !== f.severity ? `was ${esc(f.was.severity)}` : 'numbers moved'}</span>`;
    return '';
  };
  const rowHtml = (r, i) => `<li><button type="button" class="finding${r.mark === 'gone' ? ' gone' : ''}" data-finding="${i}">` +
    `<span class="f-head"><span class="num rule">${esc(r.f.rule)}</span><span class="sev ${esc(r.f.severity)}">${esc(r.f.severity)}</span>${markHtml(r)}` +
    `${r.f.planned && r.mark !== 'new' ? '<span class="mark plan">Planned item</span>' : ''}</span><span class="f-text">${esc(r.f.detail)}</span></button></li>`;
  let head = '';
  if (sc) {
    const c = sc.recheck;
    head = `<p class="recheck"><b>Re-check against the base:</b> ${c.new} new · ${c.gone} gone · ${c.changed} changed · ${c.unchanged} unchanged</p>${sc.base_note ? `<p class="note">${esc(sc.base_note)}</p>` : ''}`;
  }
  const groups = SEVERITIES.map((name) => {
    const list = rows.map((r, i) => [r, i]).filter(([r]) => r.f.severity === name && r.mark !== 'gone');
    if (!list.length) return '';
    return `<details class="group ${name}"${name === 'SKIP' ? '' : ' open'}><summary>${SEV_GROUP[name]} <span class="n">${list.length}</span></summary><ul>${list.map(([r, i]) => rowHtml(r, i)).join('')}</ul></details>`;
  }).join('');
  const gone = rows.map((r, i) => [r, i]).filter(([r]) => r.mark === 'gone');
  const goneHtml = gone.length ? `<details class="group GONE" open><summary>Gone in this proposal <span class="n">${gone.length}</span></summary><ul>${gone.map(([r, i]) => rowHtml(r, i)).join('')}</ul></details>` : '';
  $('#review').innerHTML = (sc ? `<div class="fb" data-fb="${esc(sc.id)}"></div>` : '') + `<div class="rev-head"><h2>${sc ? `Proposed: ${esc(scnLabel(sc))}` : 'House as built'}</h2>` +
    `<p class="note">Rule findings for ${sc ? 'this proposal, which is not built' : 'the model as it stands'}. Tap one to see it on the plan.</p>${head}</div>` +
    (groups || goneHtml ? groups + goneHtml : '<p class="empty">No findings.</p>');
  refreshFb();
  const n = findings().filter((f) => f.severity === 'ERROR' || f.severity === 'WARN').length;
  const badge = $('#review-badge');
  badge.hidden = !n; badge.textContent = n;
  badge.setAttribute('aria-label', `${n} errors and warnings`);
}
$('#review').addEventListener('click', (e) => {
  const b = e.target.closest('[data-finding]');
  if (!b) return;
  const {f} = reviewRows[Number(b.getAttribute('data-finding'))];
  const ids = f.entities.filter((id) => byId.has(id));
  state.hl = ids; state.flag = {rule: f.rule, severity: f.severity, n: ids.length};
  const home = byId.get(ids[0] ?? f.room);
  if (home) state.floor = home.room.floor;
  closeSheet(); renderHeader(); renderFlagBar();
  view.k = 1; view.x = 0; view.y = 0;
  if (location.hash === '#plan') route(); else location.hash = '#plan';
});
function renderFlagBar() {
  const fb = $('#flagbar');
  fb.hidden = !state.flag;
  if (state.flag) $('#flag-text').textContent = `${state.flag.rule} ${state.flag.severity}: ${state.flag.n ? `${state.flag.n} item${state.flag.n === 1 ? '' : 's'} highlighted` : 'nothing on the plan to highlight'}`;
}
$('#flag-clear').addEventListener('click', () => { state.hl = []; state.flag = null; renderFlagBar(); markSelected(); });

// ------------------------------------------------------------------ 3D
function loadScript(src, integrity) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src; s.integrity = integrity; s.crossOrigin = 'anonymous';
    s.onload = resolve; s.onerror = () => reject(new Error(src));
    document.head.appendChild(s);
  });
}
function cssColor(varName) {
  const probe = document.createElement('span');
  probe.style.color = `var(${varName})`;
  document.body.appendChild(probe);
  const c = getComputedStyle(probe).color;
  probe.remove();
  return c;
}
async function startThree() {
  if (three.started) return;
  three.started = true;
  try {
    for (const [src, sri] of THREE_SRC) await loadScript(src, sri);
  } catch (err) {
    $('#three-status').textContent = 'The 3D library didn’t load. Check the connection, then reload the page.';
    return;
  }
  const T = window.THREE, fig = $('#three-fig');
  let renderer;
  try {
    renderer = new T.WebGLRenderer({antialias: true, alpha: true});
  } catch (err) {
    $('#three-status').textContent = 'This browser can’t show 3D right now (WebGL is off or unavailable). The plan still works.';
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  fig.appendChild(renderer.domElement);
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(40, 1, 1, 10000);
  const controls = new T.OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true; controls.dampingFactor = 0.12;
  controls.maxPolarAngle = Math.PI * 0.495; controls.screenSpacePanning = true;
  scene.add(new T.HemisphereLight(0xffffff, 0x8a8f99, 0.95));
  const sun = new T.DirectionalLight(0xffffff, 0.55); sun.position.set(-400, 900, 600); scene.add(sun);
  Object.assign(three, {T, renderer, scene, camera, controls, group: null, walls: [], picks: [], home: null});
  if (three.move) setMoveMode(true);   // move mode chosen before the 3D view finished loading
  controls.addEventListener('change', () => { keepTargetOnFloor(); three.needs = true; });
  const ro = new ResizeObserver(() => {
    const w = fig.clientWidth, h = fig.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); three.needs = true;
    three.sized = true;
    if (!three.fitted) { setCamera('home'); three.fitted = true; }   // first real size: frame the floor
  });
  ro.observe(fig);
  three.ro = ro;
  buildThree();
  $('#three-status').hidden = true;
  three.ready = true;
  let down = null;
  renderer.domElement.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
  renderer.domElement.addEventListener('pointerup', (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) return;
    const rect = renderer.domElement.getBoundingClientRect();
    const ray = new T.Raycaster();
    ray.setFromCamera(new T.Vector2((e.clientX - rect.left) / rect.width * 2 - 1, -(e.clientY - rect.top) / rect.height * 2 + 1), camera);
    const hits = ray.intersectObjects(three.picks.filter((m) => m.visible), false);
    const typeOf = (h) => (byId.get(h.object.userData.id) || {}).type;
    // a see-through soffit doesn't take the tap from a cabinet seen through it
    const hit = hits[0] && typeOf(hits[0]) === 'soffit' ? hits.find((h) => typeOf(h) === 'item') || hits[0] : hits[0];
    if (hit) openSheet(hit.object.userData.id); else closeSheet();
  });
  const tick = () => {
    requestAnimationFrame(tick);
    if (state.tab !== '3d') return;
    const moved = controls.update();
    if (moved || three.needs) { updateCutaway(); renderer.render(scene, camera); three.needs = false; }
  };
  tick();
}
function buildThree(keepView) {
  const {T, scene} = three, fl = floor();
  if (three.group) { scene.remove(three.group); three.group.traverse((o) => { o.geometry && o.geometry.dispose(); }); }
  const g = new T.Group();
  three.group = g; three.walls = []; three.picks = []; three.mats = new Map();
  if (!fl || !fl.rooms.length) { scene.add(g); return; }
  const mat = (key, color, opts = {}) => {
    if (!three.mats.has(key)) three.mats.set(key, new T.MeshLambertMaterial({color: new T.Color(color), ...opts}));
    return three.mats.get(key);
  };
  const edgeMat = new T.LineBasicMaterial({color: new T.Color(cssColor('--objline'))});
  const ghostEdge = new T.LineBasicMaterial({color: new T.Color(cssColor('--muted')), transparent: true, opacity: 0.55});
  const shapeOf = (pts) => { const s = new T.Shape(); pts.forEach((p, i) => (i ? s.lineTo(p[0], p[1]) : s.moveTo(p[0], p[1]))); return s; };
  for (const r of fl.rooms) {
    const floors = r.zones.length ? r.zones.map((z) => [z.polygon, `--${zoneClass(z.kind)}`, z.id]) : [[r.outline, '--z-other', r.id]];
    for (const [poly, v, id] of floors) {
      const geo = new T.ShapeGeometry(shapeOf(poly)); geo.rotateX(-Math.PI / 2);
      if (!three.mats.has(v)) three.mats.set(v, new T.MeshBasicMaterial({color: new T.Color(cssColor(v)), side: T.DoubleSide}));
      const m = new T.Mesh(geo, three.mats.get(v));
      m.userData.id = id; g.add(m); three.picks.push(m);
    }
    const ceiling = r.ceiling ? r.ceiling.v : 96;
    const unit = new T.BoxGeometry(1, 1, 1); unit.translate(0, 0.5, 0);
    for (const w of r.walls) {
      const L = Math.hypot(w.b[0] - w.a[0], w.b[1] - w.a[1]);
      const ux = (w.b[0] - w.a[0]) / L, uy = (w.b[1] - w.a[1]) / L;
      const t = w.thickness ? w.thickness.v : 4.5, h = w.height ? w.height.v : ceiling;
      const ops = r.openings.filter((o) => o.wall === w.id).map((o) => {
        const s0 = (o.a[0] - w.a[0]) * ux + (o.a[1] - w.a[1]) * uy, s1 = (o.b[0] - w.a[0]) * ux + (o.b[1] - w.a[1]) * uy;
        return {o, s0: Math.min(s0, s1), s1: Math.max(s0, s1)};
      }).sort((a, c) => a.s0 - c.s0);
      const parts = [];
      let at = 0;
      for (const {o, s0, s1} of ops) {
        if (s0 > at) parts.push([at, s0, 0, h]);
        if (o.kind === 'window') { parts.push([s0, s1, 0, o.sill ? o.sill.v : 36]); parts.push([s0, s1, o.head ? o.head.v : 80, h]); }
        else parts.push([s0, s1, o.height ? o.height.v : 80, h]);
        at = Math.max(at, s1);
      }
      if (at < L) parts.push([at, L, 0, h]);
      const segs = [];
      for (const [s0, s1, y0, y1] of parts) {
        if (s1 - s0 < 0.1 || y1 - y0 < 0.1) continue;
        const m = new T.Mesh(unit, mat('wall', cssColor('--line')));
        const sm = (s0 + s1) / 2;
        const cx = w.a[0] + ux * sm + w.out[0] * t / 2, cy = w.a[1] + uy * sm + w.out[1] * t / 2;
        m.position.set(cx, y0, -cy); m.rotation.y = Math.atan2(uy, ux);
        m.scale.set(s1 - s0, y1 - y0, t);
        m.userData.id = w.id; g.add(m); three.picks.push(m);
        segs.push({m, y0, y1});
      }
      const mid = [(w.a[0] + w.b[0]) / 2, (w.a[1] + w.b[1]) / 2];
      three.walls.push({segs, mid, out: w.out});
    }
    for (const sf of r.soffits || []) {
      const drop = Math.max(0.5, ceiling - sf.bottom.v);
      const geo = new T.ExtrudeGeometry(shapeOf(sf.polygon), {depth: drop, bevelEnabled: false});
      geo.rotateX(-Math.PI / 2);
      const m = new T.Mesh(geo, mat('soffit', cssColor('--line'), {transparent: true, opacity: 0.45, depthWrite: false}));
      m.position.y = sf.bottom.v; m.userData.id = sf.id;
      m.add(new T.LineSegments(new T.EdgesGeometry(geo), edgeMat));
      g.add(m); three.picks.push(m);
    }
    for (const [it, ghost] of [...r.items.map((x) => [x, false]), ...(r.ghosts || []).map((x) => [x, true])]) {
      const topCut = !!(it.outline && it.corners && it.corners[0].scope === 'top');   // a cut countertop on a square cabinet
      const full = Math.max(0.5, it.z1 - it.z0), slab = topCut ? Math.min(TOP_IN, full / 2) : 0;
      const geo = new T.ExtrudeGeometry(shapeOf(it.outline && !topCut ? it.outline : it.footprint), {depth: full - slab, bevelEnabled: false});
      geo.rotateX(-Math.PI / 2);
      const upper = it.z0 >= 40, kind = it.plan ? 'plan' : it.cls === 'object' ? 'obj' : APPLIANCES.has(it.kind) ? 'app' : upper ? 'up' : 'fix';
      const color = {plan: cssColor('--plan'), obj: cssColor('--obj'), app: cssColor('--app'), up: cssColor('--card'), fix: cssColor('--fix')}[kind];
      const top = ghost ? mat('ghost', cssColor('--muted'), {transparent: true, opacity: 0.2, depthWrite: false}) : mat(kind, color);
      // under a cut countertop the cabinet stays square: shade it darker so the cut reads from above
      const body = topCut && !ghost ? mat(kind + '-body', new T.Color(color).multiplyScalar(0.72)) : top;
      const m = new T.Mesh(geo, body);
      m.position.y = it.z0; m.userData.id = it.id;
      m.add(new T.LineSegments(new T.EdgesGeometry(geo), ghost ? ghostEdge : edgeMat));
      g.add(m); three.picks.push(m);
      if (topCut) {
        const sg = new T.ExtrudeGeometry(shapeOf(it.outline), {depth: slab, bevelEnabled: false});
        sg.rotateX(-Math.PI / 2);
        const sm = new T.Mesh(sg, top);
        sm.position.y = it.z0 + full - slab; sm.userData.id = it.id; sm.userData.slab = true;
        sm.add(new T.LineSegments(new T.EdgesGeometry(sg), ghost ? ghostEdge : edgeMat));
        g.add(sm); three.picks.push(sm);
      }
    }
  }
  scene.add(g);
  const b = fl.rooms.reduce((a, r) => [Math.min(a[0], r.bounds[0]), Math.min(a[1], r.bounds[1]), Math.max(a[2], r.bounds[2]), Math.max(a[3], r.bounds[3])],
    [Infinity, Infinity, -Infinity, -Infinity]);
  const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2, D = Math.max(b[2] - b[0], b[3] - b[1]);
  const R = Math.hypot(b[2] - b[0], b[3] - b[1]) / 2;
  const top = Math.max(...fl.rooms.map((r) => (r.ceiling ? r.ceiling.v : 96)));
  const corners = [];
  for (const x of [b[0], b[2]]) for (const y of [b[1], b[3]]) for (const z of [0, top]) corners.push(new T.Vector3(x, z, -y));
  three.home = {target: [cx, 24, -cy], dir: [-0.45, 0.78, 0.62], R, D, corners};
  if (!keepView) {
    three.fitted = false;
    if (three.sized) { setCamera('home'); three.fitted = true; }
  } else keepTargetOnFloor();   // a kept view stays over the (possibly changed) floor
  three.needs = true;
  three.highlight && three.highlight(selIds());
}
function setCamera(which) {
  const {camera, controls, home} = three;
  if (!home) return;
  // back off far enough that the whole floor fits the narrower of the two fields of view
  const half = Math.atan(Math.tan(camera.fov * Math.PI / 360) * Math.min(1, camera.aspect));
  const d = which === 'top' ? [0, 1, 0.001] : home.dir, n = Math.hypot(...d);
  let dist = home.R / Math.sin(half);
  const place = () => {
    camera.position.set(home.target[0] + d[0] / n * dist, home.target[1] + d[1] / n * dist, home.target[2] + d[2] / n * dist);
    camera.lookAt(...home.target); camera.far = dist * 4; camera.updateProjectionMatrix(); camera.updateMatrixWorld();
  };
  for (let i = 0; i < 4; i++) {   // pull in until the floor's bounding box just fits the screen
    place();
    const reach = Math.max(...home.corners.map((c) => { const v = c.clone().project(camera); return Math.max(Math.abs(v.x), Math.abs(v.y)); }));
    dist *= reach / 0.96;
  }
  place();
  controls.target.set(...home.target);
  controls.update(); three.needs = true;
}
function updateCutaway() {
  const cam = three.camera.position;
  for (const w of three.walls) {
    const near = state.walls === 'cut' && ((cam.x - w.mid[0]) * w.out[0] + (-cam.z - w.mid[1]) * w.out[1]) > 0;
    for (const s of w.segs) {
      const top = near ? Math.min(s.y1, CUT_IN) : s.y1;
      s.m.visible = top - s.y0 > 0.1;
      if (s.m.visible) s.m.scale.y = top - s.y0;
    }
  }
}
three.highlight = (ids) => {
  if (!three.ready) return;
  const sel = three.mats.get('sel') || new three.T.MeshLambertMaterial({color: new three.T.Color(cssColor('--accent'))});
  three.mats.set('sel', sel);
  for (const m of three.picks) {
    if (m.userData.base === undefined) m.userData.base = m.material;
    m.material = ids.has(m.userData.id) ? sel : m.userData.base;
  }
  three.needs = true;
};
$('#three-reset').addEventListener('click', () => setCamera('home'));
$('#three-top').addEventListener('click', () => setCamera('top'));
// Move mode: one finger (or the left mouse button) slides the view instead of orbiting. Two fingers always slide.
function setMoveMode(on) {
  three.move = on;
  $('#three-move').setAttribute('aria-pressed', String(on));
  $('#three-hint').textContent = on
    ? 'Drag to slide · pinch to zoom · tap anything for details · tap the move button again to orbit'
    : 'Drag to orbit · two fingers or the move button to slide · pinch to zoom · tap anything for details';
  const {T, controls} = three;
  if (!controls) return;
  controls.touches.ONE = on ? T.TOUCH.PAN : T.TOUCH.ROTATE;
  controls.mouseButtons.LEFT = on ? T.MOUSE.PAN : T.MOUSE.ROTATE;
}
$('#three-move').addEventListener('click', () => setMoveMode(!three.move));
// Keep the point the camera circles inside the floor's bounding box, so a slide can't lose the house.
function keepTargetOnFloor() {
  const {controls, camera, home} = three;
  if (!home || !home.corners || three.clamping) return;
  const xs = home.corners.map((c) => c.x), zs = home.corners.map((c) => c.z), ys = home.corners.map((c) => c.y);
  const t = controls.target, c = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  const nx = c(t.x, Math.min(...xs), Math.max(...xs)), ny = c(t.y, Math.min(...ys), Math.max(...ys)), nz = c(t.z, Math.min(...zs), Math.max(...zs));
  const dx = nx - t.x, dy = ny - t.y, dz = nz - t.z;
  if (!dx && !dy && !dz) return;
  three.clamping = true;
  t.set(nx, ny, nz); camera.position.x += dx; camera.position.y += dy; camera.position.z += dz;   // same view direction
  three.clamping = false;
}
$$('[data-walls]').forEach((b) => b.addEventListener('click', () => {
  state.walls = b.getAttribute('data-walls');
  $$('[data-walls]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
  three.needs = true;
}));

// ------------------------------------------------------------------ controls and tabs
$$('[data-mode]').forEach((b) => b.addEventListener('click', () => {
  state.mode = b.getAttribute('data-mode');
  $$('[data-mode]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
  drawPlan(); renderLegend();
}));
$('#dims-toggle').addEventListener('click', (e) => {
  state.dims = !state.dims; e.currentTarget.setAttribute('aria-pressed', String(state.dims)); drawPlan();
});
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-floor]');
  if (!b) return;
  state.floor = b.getAttribute('data-floor');
  closeSheet(); renderHeader(); view.k = 1; view.x = 0; view.y = 0; drawPlan(); renderLegend();
  if (three.ready) buildThree();
});
const TABS = ['plan', '3d', 'capture', 'review'];
function route() {
  const want = location.hash.slice(1);
  state.tab = TABS.includes(want) ? want : 'plan';
  for (const t of TABS) $(`#view-${t}`).hidden = t !== state.tab;
  $$('.tabs a').forEach((a) => (a.getAttribute('data-tab') === state.tab ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
  if (state.tab === '3d') { startThree(); three.needs = true; }
  if (state.tab === 'plan') drawPlan();
  if (state.tab === 'capture') { closeSheet(); renderCapture(); flashItem(); }
  if (state.tab === 'review') closeSheet();
}
window.addEventListener('hashchange', route);
const retheme = () => { if (three.ready) buildThree(true); };
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', retheme);
const themeObserver = new MutationObserver(retheme);
themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});

renderHeader();
renderLegend();
renderCapture();
renderReview();
route();
fbStart();
}
