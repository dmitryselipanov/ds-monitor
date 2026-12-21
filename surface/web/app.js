'use strict';
/* DS Surface: the iPad page. Follows the Mac's front window through Server-Sent Events, sends
   control ids (never actions) back. Edit mode changes the page files on the Mac. */

const KEY = (() => {
  const m = location.hash.match(/k=([\w-]+)/);
  if (m) {
    localStorage.setItem('ds_surface_key', m[1]);
    history.replaceState(null, '', location.pathname);
  }
  return localStorage.getItem('ds_surface_key') || '';
})();

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

let S = null;               // last state from the Mac
let builtFor = '';          // which page structure the grid shows
let editing = null;         // {id, src, sel, isNew}
let meta = null;            // what the editor offers
const local = {};           // per control: toggle on / fader value / multi index
const dragging = new Set(); // controls being moved: bound values don't jump under the finger
const views = {};           // control id → {update(value)} for bound and live values

// ── talking to the Mac ─────────────────────────────────────────────────────────────────────
async function post(path, body) {
  const r = await fetch(path, {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Surface-Key': KEY},
    body: JSON.stringify(body),
  });
  const out = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(out.error || r.statusText);
  return out;
}
async function get(path) {
  const r = await fetch(path + (path.includes('?') ? '&' : '?') + 'k=' + encodeURIComponent(KEY));
  const out = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(out.error || r.statusText);
  return out;
}

function act(body, tile) {   // → a promise of true (done) or false (refused: the toast says why)
  return post('act', body).then(() => {
    if (tile) { tile.classList.add('flash'); setTimeout(() => tile.classList.remove('flash'), 160); }
    return true;
  }).catch((e) => {
    toast(e.message, true);
    if (tile) { tile.classList.add('err'); setTimeout(() => tile.classList.remove('err'), 600); }
    return false;
  });
}

// newest value wins: at most one request in flight per control
const sending = {};
function sendValue(id, body) {   // id: which control's queue; body: what /act gets
  const s = sending[id] || (sending[id] = {busy: false, next: null});
  if (s.busy) { s.next = body; return; }
  s.busy = true;
  post('act', body).catch((e) => toast(e.message, true)).finally(() => {
    s.busy = false;
    if (s.next) { const n = s.next; s.next = null; sendValue(id, n); }
  });
}

let es = null, lastMsg = 0;
function connect() {
  if (!KEY) { showEmpty('Open the link from DS Monitor once on this iPad.', 'DS Monitor › Settings › Copy iPad Link'); return; }
  if (es) es.close();
  es = new EventSource('events?k=' + encodeURIComponent(KEY));
  es.addEventListener('state', (ev) => {
    lastMsg = Date.now();
    S = JSON.parse(ev.data);
    if (needsEclectic() && !(S.eclectic && S.eclectic.connected)) setStatus('half', 'No Eclectic');
    else setStatus('ok', needsEclectic() ? 'Eclectic' : 'Live');
    render();
  });
  es.onmessage = () => { lastMsg = Date.now(); };
  es.onopen = () => { lastMsg = Date.now(); };
  es.onerror = () => setStatus('', 'Offline');
}
// the keepalive comes every 15 s: after 40 s of nothing the connection is dead even if Safari
// hasn't noticed (sleep, Wi-Fi change)
setInterval(() => { if (KEY && Date.now() - lastMsg > 40000) connect(); }, 5000);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && (!es || es.readyState === 2 || Date.now() - lastMsg > 20000)) connect();
});

function needsEclectic() {
  return !!(S && S.page && S.page.items.some((i) => i.kind === 'block' || (i.bind || '').startsWith('eclectic')));
}

let toastTimer = null;
function toast(msg, err) {
  const t = $('toast');
  t.textContent = msg;
  t.className = 'toast' + (err ? ' err' : '');
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, err ? 3500 : 1500);
}

function showEmpty(title, sub) {
  $('grid').innerHTML = '';
  builtFor = '';
  const e = $('empty');
  e.innerHTML = '';
  e.appendChild(el('div', 'big', title));
  if (sub) e.appendChild(el('div', 'caps', sub));
  e.hidden = false;
}

// ── rendering ──────────────────────────────────────────────────────────────────────────────
const EDITOR_NAME = {midi: 'MIDI editor', timeline: 'Timeline', score: 'Score', modular: 'Modular'};

function setStatus(cls, text) {
  $('status').className = 'status caps ' + cls;
  $('statusText').textContent = text;
}

function drawContext() {
  const c = $('ctx');
  c.innerHTML = '';
  if (!S) return;
  const add = (cls, text) => { const s = c.appendChild(el('span', cls, text)); return s; };
  if (S.front.app) add('app', S.front.app);
  const E = S.eclectic;
  const inEclectic = E && E.connected && /eclectic/i.test(S.front.app || '');
  if (inEclectic && E.editor && EDITOR_NAME[E.editor]) { add('sep', '·'); add('', EDITOR_NAME[E.editor]); }
  const selText = inEclectic && (E.notes_selected ? plural(E.notes_selected, 'note') : E.audio_selected ? plural(E.audio_selected, 'region') : '');
  if (selText) add('sel', selText);
  if (S.front.title && !inEclectic) { add('sep', '·'); add('ttl', S.front.title); }
}
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

function render() {
  if (!S) return;
  drawContext();
  $('pinMark').hidden = !S.pinned;
  if (editing) { $('pageName').textContent = 'Editing ' + (editing.src.name || editing.id); return; }
  $('pageName').textContent = S.page ? S.page.name : 'No page';
  if (!S.page) { showEmpty('No page for ' + (S.front.app || 'this app'), 'Tap Edit to make one.'); return; }
  $('empty').hidden = true;
  const key = JSON.stringify(S.page);
  if (key !== builtFor) { build(S.page.items, S.page.columns, false); builtFor = key; }
  update();
}

// default heights of Eclectic blocks, in rows, when a page doesn't say
const BLOCK_ROWS = {'eclectic.track': 1, 'eclectic.transport': 1, 'eclectic.articulations': 4,
  'eclectic.inserts': 1, 'eclectic.plugin': 2, 'eclectic.cc': 3, 'eclectic.groups': 5, 'eclectic.presets': 3, 'eclectic.scoring': 1};

function build(items, columns, edit) {
  const grid = $('grid');
  grid.innerHTML = '';
  for (const k in views) delete views[k];
  grid.style.gridTemplateColumns = `repeat(${columns}, minmax(0, 1fr))`;
  items.forEach((it, i) => {
    const node = makeItem(it, columns, edit);
    if (edit) {
      node.addEventListener('pointerdown', (e) => { e.preventDefault(); openItem(i); });
      if (editing && editing.sel === i) node.classList.add('sel');
    }
    grid.appendChild(node);
  });
  if (edit) {
    const add = el('div', 'ctl add-tile', '+ Add');
    add.addEventListener('pointerdown', (e) => { e.preventDefault(); addItem({label: 'New', action: {type: 'keys', keys: ''}}); });
    grid.appendChild(add);
  }
  requestAnimationFrame(fit);
}

// Row height that makes the page fill the screen: the page's height is linear in the row unit
// (sections and gaps are fixed), so two measurements give the unit that fits.
function fit() {
  const grid = $('grid');
  if (!grid.children.length) return;
  const avail = window.innerHeight - grid.getBoundingClientRect().top - window.scrollY;
  const at = (u) => { grid.style.setProperty('--u', u + 'px'); return grid.scrollHeight; };
  const h1 = at(60), h2 = at(90);
  const a = (h2 - h1) / 30;
  const u = a > 0 ? clamp(60 + (avail - h1) / a, 56, 120) : 76;
  grid.style.setProperty('--u', Math.floor(u) + 'px');
}
let fitTimer = null;
window.addEventListener('resize', () => { clearTimeout(fitTimer); fitTimer = setTimeout(fit, 60); });

function place(node, it, columns) {
  const span = Math.min(it.span || 1, columns), rows = it.rows || 1;
  if (it.at) {
    const col = Math.min(it.at[0], columns - span + 1);
    node.style.gridColumn = `${col} / span ${span}`;
    node.style.gridRow = `${it.at[1]} / span ${rows}`;
  } else {
    if (span > 1) node.style.gridColumn = `span ${span}`;
    if (rows > 1) node.style.gridRow = `span ${rows}`;
  }
  node.style.setProperty('--rows', rows);
  if (it.color) { node.style.setProperty('--c', it.color); node.classList.add('tint'); }
}

function makeItem(it, columns, edit) {
  if (it.kind === 'section') {
    const sec = el('div', 'section caps', it.label);
    if (it.at) { sec.style.gridColumn = `${it.at[0]} / span ${it.span || columns}`; sec.style.gridRow = String(it.at[1]); }
    return sec;
  }
  if (it.kind === 'block') {
    const b = el('div', 'block');
    b.dataset.block = it.block;
    place(b, Object.assign({}, it, {rows: it.rows || BLOCK_ROWS[it.block] || 1, span: it.span || (it.at ? columns : 0)}), columns);
    if (!it.span && !it.at) b.style.gridColumn = '1 / -1';
    if (edit) {
      const tag = el('div', 'block-tag caps');
      tag.append(icon('bolt', 14), el('span', '', 'Eclectic · ' + it.block.split('.')[1]));
      b.appendChild(tag);
    }
    return b;
  }
  const make = {button: mkButton, toggle: mkToggle, multi: mkMulti, menu: mkMenu, fader: mkFader, knob: mkKnob, xy: mkXY, pad: mkPad, snapshots: mkSnapshots}[it.kind];
  const node = make ? make(it, edit) : el('div', 'ctl', '?');
  place(node, it, columns);
  if (node._vertical === 'auto') node.classList.add((it.rows || 1) > 1 && (it.rows || 1) >= (it.span || 1) ? 'v' : 'h');
  return node;
}

// small line icons (no glyph icons)
const ICONS = {
  play: '<path d="M5 3.5v9l8-4.5z" fill="currentColor"/>',
  stop: '<rect x="4" y="4" width="8" height="8" rx="1" fill="currentColor"/>',
  chev: '<path d="M3 9l4-4 4 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
  bolt: '<path d="M8.5 1.5L3.5 9h4l-1 5.5 5-7.5h-4z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>',
  check: '<path d="M3 8.5l3.2 3L13 4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
  export: '<path d="M8 10.5V2.5M5 5.5l3-3 3 3M3 9.5v3.5h10V9.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  clock: '<circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M8 4.5V8l2.4 1.6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  flag: '<path d="M4 14.5V2M4 2.5h7.5l-1.6 2.75 1.6 2.75H4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round"/>',
  redo: '<path d="M13 8a5 5 0 1 1-1.5-3.55M13 2.5v2.5h-2.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
};
function icon(name, size, view = 16) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('width', size); s.setAttribute('height', size);
  s.setAttribute('viewBox', `0 0 ${view} ${view}`);
  s.innerHTML = ICONS[name];
  return s;
}

function press(node, fire) {
  node.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    node.classList.add('down');
    fire(e);
  });
  const up = () => node.classList.remove('down');
  node.addEventListener('pointerup', up);
  node.addEventListener('pointercancel', up);
  node.addEventListener('pointerleave', up);
}

function mkButton(it, edit) {
  const n = el('div', 'ctl button');
  n.appendChild(el('div', 'lb', it.label || ''));
  if (!edit) press(n, () => act({id: it.id}, n));
  return n;
}

function mkToggle(it, edit) {
  const n = el('div', 'ctl toggle');
  n.append(el('div', 'lb', it.label || ''), el('span', 'led'));
  const show = (on) => n.classList.toggle('on', !!on);
  if (!edit) {
    views[it.id] = {update: (v, sv) => show(it.bind ? v : sv !== undefined ? sv : local[it.id])};
    press(n, () => {
      const cur = it.bind && S.binds[it.id] != null ? S.binds[it.id] : local[it.id];
      local[it.id] = !cur;
      show(local[it.id]);
      act({id: it.id, on: local[it.id]}, n);
    });
  }
  return n;
}

function mkMulti(it, edit) {
  const n = el('div', 'ctl multi');
  if (it.label) n.appendChild(el('div', 'cap-lb caps', it.label));
  const row = el('div', 'opts');
  const opts = (it.options || []).map((label, i) => {
    const o = el('div', 'opt', label);
    if (!edit) press(o, () => { local[it.id] = i; show(i); act({id: it.id, index: i}); });
    row.appendChild(o);
    return o;
  });
  const show = (idx) => opts.forEach((o, i) => o.classList.toggle('on', i === idx));
  n.appendChild(row);
  if (!edit) views[it.id] = {update: (v, sv) => show(it.bind && v != null ? v : sv !== undefined ? sv : local[it.id])};
  return n;
}

// ── values: scales and how they read ──────────────────────────────────────────────────────
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const MINUS = '\u2212';

function fmt(v, lo, hi) {
  if (v == null || !isFinite(v)) return '–';
  const span = hi - lo;
  const s = span >= 20 ? v.toFixed(1) : span >= 2 ? v.toFixed(2) : v.toFixed(3);
  return s.replace('-', MINUS);
}

// how a fader or knob maps its value to travel (0..1) and back, and how the value reads
function scaleOf(it) {
  const lo = it.min, hi = it.max;
  if (it.bind === 'eclectic.volume_db') {
    // a mixer taper: amplitude to the ¼ power, so 0 dB sits about four-fifths up and the
    // bottom 20 dB don't eat half the travel
    const r = (db) => Math.pow(Math.pow(10, (db - hi) / 20), 0.25), r0 = r(lo);
    return {kind: 'db', bipolar: false,
      toP: (v) => clamp((r(clamp(v, lo, hi)) - r0) / (1 - r0), 0, 1),
      fromP: (p) => (p <= 0 ? lo : hi + 80 * Math.log10(r0 + p * (1 - r0))),
      read: (v) => (v == null ? ['–', ''] : [v <= lo + 0.05 ? MINUS + '∞' : (Math.abs(v) < 0.05 ? '0.0' : v.toFixed(1).replace('-', MINUS)), 'dB']),
      marks: [6, 0, -6, -12, -24, -40].filter((d) => d <= hi && d > lo).concat([lo])};
  }
  const lin = {toP: (v) => (clamp(v, lo, hi) - lo) / (hi - lo), fromP: (p) => lo + p * (hi - lo)};
  if (it.bind === 'eclectic.pan') {
    return Object.assign(lin, {kind: 'pan', bipolar: true,
      read: (v) => { if (v == null) return ['–', '']; const x = Math.round(v * 100); return [x === 0 ? 'C' : (x < 0 ? 'L ' : 'R ') + Math.abs(x), '']; }});
  }
  const whole = it.int || (Number.isInteger(lo) && Number.isInteger(hi) && hi - lo >= 20);
  return Object.assign(lin, {kind: 'lin', bipolar: lo < 0 && hi > 0,
    read: (v) => [v == null ? '–' : whole ? String(Math.round(v)).replace('-', MINUS) : fmt(v, lo, hi), '']});
}

function setVal(node, [text, unit]) {
  node.textContent = text;
  if (unit) node.appendChild(el('small', '', unit));
}

// shared drag logic for faders and knobs: relative moves (the value never jumps to the finger),
// double-tap returns to the default, and a light magnet holds the default when passing it
function dragValue(n, it, sc, {axis, length, show, emit, current}) {
  let p0 = 0, c0 = 0, lastTap = 0, on = false;
  const def = it.default != null ? sc.toP(it.default) : null;
  n.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    n.setPointerCapture(e.pointerId);
    on = true;
    dragging.add(it.id);
    n.classList.add('dragging');
    const now = Date.now();
    if (now - lastTap < 300 && it.default != null) {
      local[it.id] = it.default; show(it.default); emit(it.default);
    }
    lastTap = now;
    c0 = axis === 'x' ? e.clientX : e.clientY;
    const v = current();
    p0 = sc.toP(v != null ? v : (it.default != null ? it.default : it.min));
  });
  n.addEventListener('pointermove', (e) => {
    if (!on) return;
    const d = axis === 'x' ? e.clientX - c0 : c0 - e.clientY;
    let p = clamp(p0 + d / length(), 0, 1);
    if (def != null && Math.abs(p - def) < 0.012) p = def;
    let v = p === def ? it.default : sc.fromP(p);
    if (it.int) v = Math.round(v);
    if (v === local[it.id]) return;
    local[it.id] = v; show(v); emit(v);
  });
  const end = () => {
    on = false;
    n.classList.remove('dragging');
    setTimeout(() => dragging.delete(it.id), 400);
  };
  n.addEventListener('pointerup', end);
  n.addEventListener('pointercancel', end);
}

function mkFader(it, edit) {
  const vertical = it.vertical != null ? it.vertical : (it.rows || 1) > 1 && (it.rows || 1) >= (it.span || 1);
  const sc = scaleOf(it);
  const n = el('div', 'ctl fader ' + (vertical ? 'v' : 'h'));
  const fz = el('div', 'fz'), groove = el('div', 'groove'), fill = el('div', 'fill'), thumb = el('div', 'thumb');
  groove.appendChild(fill);
  const val = el('div', 'val');
  const lab = it.badge ? el('div', 'badge caps', it.badge) : el('div', 'cap-lb caps', it.label || '');
  if (vertical) {
    const marks = sc.kind === 'db' ? sc.marks : sc.bipolar ? [it.min, 0, it.max] : [0, .25, .5, .75, 1].map(sc.fromP);
    const ticks = el('div', 'ticks');
    for (const m of marks) {
      const top = (1 - sc.toP(m)) * 100 + '%';
      const zero = (sc.kind === 'db' || sc.bipolar) && m === 0;
      for (const side of ['', ' r']) {
        const t = el('div', 'tick' + side + (zero ? ' zero' : ''));
        t.style.top = top;
        ticks.appendChild(t);
      }
      if (sc.kind === 'db') {
        const lbl = el('div', 'tick-n' + (zero ? ' zero' : ''), m === it.min ? MINUS + '∞' : (m > 0 ? '+' : '') + String(m).replace('-', MINUS));
        lbl.style.top = top;
        ticks.appendChild(lbl);
      }
    }
    fz.append(groove, ticks, thumb);
    n.append(lab, fz, val);
    if (it.foot) n.appendChild(el('div', 'cap-lb caps', it.foot));
  } else {
    fz.append(groove, thumb);
    const head = el('div', 'fhead');
    head.append(lab, val);
    n.append(head, fz);
  }
  let cur = null;
  const show = (v) => {
    cur = v;
    setVal(val, sc.read(v));
    if (v == null) { fill.style.cssText = 'display:none'; thumb.style.display = 'none'; return; }
    thumb.style.display = '';
    const p = sc.toP(v);
    const from = sc.bipolar ? 0.5 : 0, a = Math.min(from, p), b = Math.max(from, p);
    if (vertical) {
      fill.style.cssText = `bottom:${a * 100}%;height:${(b - a) * 100}%`;
      thumb.style.top = `calc(11px + (100% - 22px) * ${1 - p})`;
    } else {
      fill.style.cssText = `left:${a * 100}%;width:${(b - a) * 100}%`;
      thumb.style.left = `calc(11px + (100% - 22px) * ${p})`;
    }
  };
  show(it.default != null ? it.default : null);
  if (edit) return n;
  const emit = it.onValue || ((v) => sendValue(it.id, {id: it.id, value: v}));
  n._show = (v) => { if (!dragging.has(it.id)) show(v); };
  if (!it.onValue) views[it.id] = {update: (v, sv) => { if (!dragging.has(it.id)) show(liveValue(it, v, sv)); }};
  dragValue(n, it, sc, {axis: vertical ? 'y' : 'x', show, emit, current: () => cur,
    length: () => Math.max(60, (vertical ? fz.clientHeight : fz.clientWidth) - 22)});
  return n;
}

const KNOB_A0 = Math.PI * 0.75, KNOB_SWEEP = Math.PI * 1.5;
function arcPath(f0, f1, r) {
  if (f1 - f0 < 0.002) return '';
  const p = (f) => { const a = KNOB_A0 + KNOB_SWEEP * f; return [24 + r * Math.cos(a), 24 + r * Math.sin(a)]; };
  const [x0, y0] = p(f0), [x1, y1] = p(f1);
  return `M${x0.toFixed(2)},${y0.toFixed(2)} A${r},${r} 0 ${(f1 - f0) * KNOB_SWEEP > Math.PI ? 1 : 0} 1 ${x1.toFixed(2)},${y1.toFixed(2)}`;
}

function mkKnob(it, edit) {
  const sc = scaleOf(it);
  const n = el('div', 'ctl knob');
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 48 48');
  const mk = (tag, cls, attrs) => {
    const e = document.createElementNS(NS, tag);
    e.setAttribute('class', cls);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    svg.appendChild(e);
    return e;
  };
  const line = {fill: 'none', 'stroke-width': 3.2, 'stroke-linecap': 'round'};
  mk('path', 'k-track', Object.assign({d: arcPath(0, 1, 21)}, line));
  const arc = mk('path', 'k-arc', line);
  mk('circle', 'k-body', {cx: 24, cy: 24, r: 15.5, 'stroke-width': 1});
  const ptr = mk('line', 'k-ptr', {'stroke-width': 2, 'stroke-linecap': 'round'});
  const kz = el('div', 'kz');
  kz.appendChild(svg);
  const val = el('div', 'val');
  n.append(el('div', 'cap-lb caps', it.label || ''), kz, val);
  let cur = null;
  const show = (v) => {
    cur = v;
    setVal(val, sc.read(v));
    const p = v == null ? 0 : sc.toP(v);
    const from = sc.bipolar ? 0.5 : 0;
    arc.setAttribute('d', v == null ? '' : arcPath(Math.min(from, p), Math.max(from, p), 21));
    const a = KNOB_A0 + KNOB_SWEEP * p;
    ptr.setAttribute('x1', 24 + 6 * Math.cos(a)); ptr.setAttribute('y1', 24 + 6 * Math.sin(a));
    ptr.setAttribute('x2', 24 + 13 * Math.cos(a)); ptr.setAttribute('y2', 24 + 13 * Math.sin(a));
  };
  show(it.default != null ? it.default : null);
  if (edit) return n;
  const emit = it.onValue || ((v) => sendValue(it.id, {id: it.id, value: v}));
  n._show = (v) => { if (!dragging.has(it.id)) show(v); };
  if (!it.onValue) views[it.id] = {update: (v, sv) => { if (!dragging.has(it.id)) show(liveValue(it, v, sv)); }};
  dragValue(n, it, sc, {axis: 'y', show, emit, length: () => 220,
    current: () => (cur != null ? cur : it.current ? it.current() : null)});
  return n;
}

// value a control shows: the live Eclectic state when it has one, else what the Mac last sent
// (a snapshot recall, another iPad), else what this page last sent
function liveValue(it, v, sv) {
  if (it.bind) return v;
  if (it.cc && S.eclectic && S.eclectic.connected) {
    const c = S.eclectic.cc.find((x) => it.cc.includes(x.cc) && x.value != null);
    if (c) return it.min + c.value * (it.max - it.min);
  }
  return sv !== undefined ? sv : local[it.id];
}

function mkXY(it, edit) {
  const n = el('div', 'ctl xy');
  for (const f of [.25, .5, .75]) {
    const h = el('div', 'grid-l' + (f === .5 ? ' mid' : '')), v = el('div', 'grid-l' + (f === .5 ? ' mid' : ''));
    h.style.cssText = `left:0;right:0;top:${f * 100}%;height:1px`;
    v.style.cssText = `top:0;bottom:0;left:${f * 100}%;width:1px`;
    n.append(h, v);
  }
  const hh = el('div', 'hair'), hv = el('div', 'hair'), puck = el('div', 'puck');
  hh.style.cssText = 'left:0;right:0;height:1px';
  hv.style.cssText = 'top:0;bottom:0;width:1px';
  n.append(hh, hv, puck, el('div', 'cap-lb caps', it.label || ''));
  const X = it.x || {min: 0, max: 1}, Y = it.y || {min: 0, max: 1};
  const axisName = (A, fallback) => (A.cc ? A.cc.map((c) => 'CC' + c).join('+') : fallback);
  const val = n.appendChild(el('div', 'val'));
  const names = n.appendChild(el('div', 'axes caps', axisName(X, 'X') + '  ·  ' + axisName(Y, 'Y')));
  if (it.spring) names.textContent += '  ·  Spring';
  const home = [X.default != null ? X.default : (X.min + X.max) / 2, Y.default != null ? Y.default : (Y.min + Y.max) / 2];
  let cur = home.slice();
  const read = (A, v) => (A.cc ? String(Math.round((v - A.min) / (A.max - A.min) * 127)) : fmt(v, A.min, A.max));
  const show = (x, y) => {
    cur = [x, y];
    const fx = (x - X.min) / (X.max - X.min) * 100, fy = 100 - (y - Y.min) / (Y.max - Y.min) * 100;
    puck.style.left = fx + '%'; puck.style.top = fy + '%';
    hv.style.left = fx + '%'; hh.style.top = fy + '%';
    val.textContent = read(X, x) + '  ' + read(Y, y);
  };
  show(home[0], home[1]);
  if (edit) return n;
  // axis lock: free → left–right only → up–down only (MetaGrid's axis lock)
  let lock = '';
  const lk = el('button', 'xy-lock caps', 'Free');
  lk.addEventListener('pointerdown', (e) => {
    e.preventDefault(); e.stopPropagation();
    lock = {'': 'x', x: 'y', y: ''}[lock];
    lk.textContent = {'': 'Free', x: 'X only', y: 'Y only'}[lock];
    lk.classList.toggle('on', !!lock);
    n.classList.toggle('lock-x', lock === 'x');
    n.classList.toggle('lock-y', lock === 'y');
  });
  n.appendChild(lk);
  // follows the CC lanes it plays (moved by a fader, the keyboard or automation), else the Mac
  const laneValue = (A) => {
    if (!A.cc || !S.eclectic || !S.eclectic.connected) return null;
    const c = S.eclectic.cc.find((x) => A.cc.includes(x.cc) && x.value != null);
    return c ? A.min + c.value * (A.max - A.min) : null;
  };
  views[it.id] = {update: (v, sv) => {
    if (dragging.has(it.id)) return;
    const lx = laneValue(X), ly = laneValue(Y);
    const x = lx != null ? lx : Array.isArray(sv) ? sv[0] : cur[0], y = ly != null ? ly : Array.isArray(sv) ? sv[1] : cur[1];
    if (x !== cur[0] || y !== cur[1]) show(x, y);
  }};
  const at = (e) => {
    const r = n.getBoundingClientRect();
    let x = X.min + clamp((e.clientX - r.left) / r.width, 0, 1) * (X.max - X.min);
    let y = Y.min + clamp(1 - (e.clientY - r.top) / r.height, 0, 1) * (Y.max - Y.min);
    if (lock === 'x') y = cur[1];
    if (lock === 'y') x = cur[0];
    return [x, y];
  };
  let on = false;
  const send = (x, y) => { show(x, y); local[it.id] = [x, y]; sendValue(it.id, {id: it.id, x, y}); };
  const go = (e) => { const [x, y] = at(e); send(x, y); };
  n.addEventListener('pointerdown', (e) => { e.preventDefault(); n.setPointerCapture(e.pointerId); on = true; dragging.add(it.id); n.classList.add('dragging'); go(e); });
  n.addEventListener('pointermove', (e) => { if (on) go(e); });
  const end = () => {
    if (!on) return;
    on = false;
    n.classList.remove('dragging');
    if (it.spring) {
      n.classList.add('springing');
      send(home[0], home[1]);
      setTimeout(() => n.classList.remove('springing'), 260);
    }
    setTimeout(() => dragging.delete(it.id), 400);
  };
  n.addEventListener('pointerup', end);
  n.addEventListener('pointercancel', end);
  return n;
}

// ── gesture pad: taps, double-taps, holds and swipes with one, two or three fingers ──────────
const GESTURE_NAME = {tap: 'Tap', double: 'Double-tap', hold: 'Hold', up: 'Swipe up', down: 'Swipe down', left: 'Swipe left', right: 'Swipe right'};
function gestureName(d) {
  const m = d.match(/^([a-z]+)([23])?$/);
  return (m[2] ? m[2] + ' fingers · ' : '') + (GESTURE_NAME[m[1]] || m[1]);
}

function mkPad(it, edit) {
  const n = el('div', 'ctl pad');
  const dirs = it.dirs || [];
  const has = (d) => dirs.includes(d);
  n.appendChild(el('div', 'lb', it.label || ''));
  const chev = {};
  for (const d of ['up', 'down', 'left', 'right']) {
    if (!has(d)) continue;
    chev[d] = el('span', 'chev ' + d);
    chev[d].appendChild(icon('chev', 14, 14));
    n.appendChild(chev[d]);
  }
  const extra = [has('double') && 'Double', has('hold') && 'Hold',
    dirs.some((d) => d.endsWith('2')) && '2F', dirs.some((d) => d.endsWith('3')) && '3F'].filter(Boolean);
  if (extra.length) n.appendChild(el('span', 'pad-extra caps', extra.join(' · ')));
  const said = n.appendChild(el('span', 'gest caps'));
  if (edit) return n;
  let saidTimer = null;
  const fire = (d) => {
    if (!has(d)) return;
    const base = d.replace(/[23]$/, '');
    if (chev[base]) { chev[base].classList.add('hit'); setTimeout(() => chev[base].classList.remove('hit'), 220); }
    said.textContent = gestureName(d);
    said.classList.add('show');
    clearTimeout(saidTimer);
    saidTimer = setTimeout(() => said.classList.remove('show'), 700);
    act({id: it.id, dir: d}, n);
  };
  const pts = new Map();   // pointer id → {x0, y0, x, y}
  let fingers = 0, done = [], held = false, holdTimer = null, tapTimer = null;
  n.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    try { n.setPointerCapture(e.pointerId); } catch (_) {}
    if (!pts.size) { fingers = 0; done = []; held = false; }
    pts.set(e.pointerId, {x0: e.clientX, y0: e.clientY, x: e.clientX, y: e.clientY});
    fingers = Math.max(fingers, pts.size);
    n.classList.add('down');
    clearTimeout(holdTimer);
    if (pts.size === 1 && has('hold')) holdTimer = setTimeout(() => { held = true; fire('hold'); }, 500);
  });
  n.addEventListener('pointermove', (e) => {
    const p = pts.get(e.pointerId);
    if (!p) return;
    p.x = e.clientX; p.y = e.clientY;
    if (Math.hypot(p.x - p.x0, p.y - p.y0) > 12) clearTimeout(holdTimer);
  });
  const up = (e, cancel) => {
    const p = pts.get(e.pointerId);
    if (!p) return;
    pts.delete(e.pointerId);
    done.push([p.x - p.x0, p.y - p.y0]);
    if (pts.size) return;
    clearTimeout(holdTimer);
    n.classList.remove('down');
    if (held || cancel) return;
    const dx = done.reduce((s, d) => s + d[0], 0) / done.length, dy = done.reduce((s, d) => s + d[1], 0) / done.length;
    const suffix = fingers > 1 ? String(Math.min(fingers, 3)) : '';
    if (Math.max(Math.abs(dx), Math.abs(dy)) > 30) {
      fire((Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up')) + suffix);
    } else if (suffix) {
      fire('tap' + suffix);
    } else if (has('double')) {
      // wait a moment for a second tap before taking this as a single tap
      if (tapTimer) { clearTimeout(tapTimer); tapTimer = null; fire('double'); }
      else tapTimer = setTimeout(() => { tapTimer = null; fire('tap'); }, 260);
    } else {
      fire('tap');
    }
  };
  n.addEventListener('pointerup', (e) => up(e, false));
  n.addEventListener('pointercancel', (e) => up(e, true));
  return n;
}

// ── popover (menus, snapshot slot actions) ──────────────────────────────────────────────────
function popover(anchor, title, choices) {
  closePopover();
  const wrap = el('div', 'pop-wrap');
  const pop = el('div', 'pop');
  if (title) pop.appendChild(el('div', 'pop-title caps', title));
  for (const [label, fn, cls] of choices) {
    const b = el('button', 'pop-item' + (cls ? ' ' + cls : ''));
    b.appendChild(el('span', '', label));
    b.addEventListener('click', (e) => { e.stopPropagation(); closePopover(); fn(); });
    pop.appendChild(b);
  }
  wrap.appendChild(pop);
  wrap.addEventListener('pointerdown', (e) => { if (e.target === wrap) { e.preventDefault(); closePopover(); } });
  document.body.appendChild(wrap);
  const r = anchor.getBoundingClientRect(), pr = pop.getBoundingClientRect();
  const below = r.bottom + 6 + pr.height < innerHeight - 8;
  pop.style.top = (below ? r.bottom + 6 : Math.max(8, r.top - 6 - pr.height)) + 'px';
  pop.style.left = clamp(r.left + r.width / 2 - pr.width / 2, 8, innerWidth - pr.width - 8) + 'px';
  pop.classList.add(below ? 'from-top' : 'from-bottom');
}
function closePopover() {
  document.querySelectorAll('.pop-wrap').forEach((w) => w.remove());
}

// a hold (½ s) beside a tap; returns nothing, calls tap() or hold()
function tapOrHold(node, tap, hold) {
  let timer = null, held = false;
  node.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    node.classList.add('down');
    held = false;
    timer = setTimeout(() => { held = true; node.classList.remove('down'); hold(); }, 500);
  });
  node.addEventListener('pointerup', () => {
    node.classList.remove('down');
    clearTimeout(timer);
    if (!held) tap();
  });
  const cancel = () => { clearTimeout(timer); node.classList.remove('down'); };
  node.addEventListener('pointercancel', cancel);
  node.addEventListener('pointerleave', cancel);
}

// ── menu button: up to ten choices behind one tile ──────────────────────────────────────────
function mkMenu(it, edit) {
  const n = el('div', 'ctl menu');
  n.appendChild(el('div', 'lb', it.label || ''));
  const sub = n.appendChild(el('div', 'menu-sub caps', it.mode === 'hold' ? (it.options[0] || '') : plural((it.options || []).length, 'choice')));
  const cv = el('span', 'menu-caret');
  cv.appendChild(icon('chev', 12, 14));
  n.appendChild(cv);
  if (edit) return n;
  const open = () => {
    setTimeout(() => n.classList.remove('down'), 140);
    popover(n, it.label, (it.options || []).map((label, i) => [label, () => choose(i), i === local[it.id] ? 'on' : '']));
  };
  const choose = (i) => {
    local[it.id] = i;
    if (it.mode !== 'hold') sub.textContent = it.options[i];
    act({id: it.id, index: i}, n);
  };
  if (it.mode === 'hold') tapOrHold(n, () => choose(0), open);
  else press(n, open);
  return n;
}

// ── snapshots: A–H slots of the page's values ───────────────────────────────────────────────
function mkSnapshots(it, edit) {
  const n = el('div', 'ctl snaps');
  const head = el('div', 'snap-head');
  head.append(el('span', 'cap-lb caps', it.label || 'Snapshots'), el('span', 'snap-hint caps', 'Hold a slot to save or clear'));
  n.appendChild(head);
  const row = n.appendChild(el('div', 'snap-row'));
  const slots = [];
  for (let i = 0; i < (it.slots || 4); i++) {
    const letter = 'ABCDEFGH'[i];
    const b = el('button', 'snap');
    b.append(el('span', 'l', letter), el('span', 'st caps', 'Empty'));
    row.appendChild(b);
    slots.push(b);
    if (edit) continue;
    const op = (o) => post('act', {id: it.id, slot: i, op: o}).then(() => toast(o === 'save' ? `Kept in ${letter}` : o === 'clear' ? `${letter} cleared` : `${letter} recalled`))
      .catch((e) => toast(e.message, true));
    tapOrHold(b, () => op(b.classList.contains('filled') ? 'recall' : 'save'),
      () => popover(b, 'Slot ' + letter, [[b.classList.contains('filled') ? 'Save over ' + letter : 'Save to ' + letter, () => op('save')]]
        .concat(b.classList.contains('filled') ? [['Clear ' + letter, () => op('clear'), 'danger']] : [])));
  }
  if (!edit) {
    views[it.id] = {update: () => {
      const st = (S.snaps || {})[it.id] || {filled: [], last: null};
      slots.forEach((b, i) => {
        const f = !!st.filled[i], last = st.last === 'ABCDEFGH'[i];
        b.classList.toggle('filled', f);
        b.classList.toggle('last', last);
        b.querySelector('.st').textContent = last ? 'Active' : f ? 'Kept' : 'Empty';
      });
    }};
  }
  return n;
}

// ── live values and Eclectic blocks ────────────────────────────────────────────────────────
function update() {
  loadLibrary();
  for (const id in views) views[id].update(S.binds ? S.binds[id] : undefined, S.values ? S.values[id] : undefined);
  document.querySelectorAll('#grid > .block').forEach((b) => fillBlock(b, b.dataset.block, S.eclectic));
}

function tapEl(tag, cls, fire) {
  const b = el(tag, cls);
  press(b, fire);
  return b;
}
function sq(text, cls, on, fire) {
  const b = tapEl('button', 'sq ' + cls + (on ? ' on' : ''), fire);
  if (typeof text === 'string') b.textContent = text; else b.appendChild(text);
  return b;
}
function emptyNote(b, text) {
  b.appendChild(el('div', 'block-empty caps', text));
}

function fillBlock(b, block, E) {
  const key = blockKey(block, E);
  if (b._key !== key) {
    b._key = key;
    b.innerHTML = '';
    b._update = buildBlock(b, block, E) || (() => {});
  }
  b._update(E);
}

function blockKey(block, E) {
  if (!E || !E.connected) return 'off';
  const t = E.track ? E.track.handle : 0;
  switch (block) {
    case 'eclectic.transport': return JSON.stringify(E.transport);
    case 'eclectic.track': return JSON.stringify([E.track, E.mute, E.solo, E.volume_db, E.instrument && E.instrument.name]);
    case 'eclectic.articulations': return JSON.stringify([t, E.articulations, E.articulation, E.notes_selected]);
    case 'eclectic.inserts': return JSON.stringify([t, E.instrument, E.inserts, E.plugin && E.plugin.handle]);
    case 'eclectic.plugin': return JSON.stringify([t, E.plugin && [E.plugin.handle, E.plugin.name, E.plugin.params.map((p) => [p.id, p.name])], E.learn, renaming]);
    case 'eclectic.cc': return JSON.stringify([t, E.cc.map((c) => [c.cc, c.name])]);
    case 'eclectic.groups': return JSON.stringify([LIB && LIB.rev, t, G.group, G.mode, G.show, G.group === 'recent' && E.recent]);
    case 'eclectic.scoring': return JSON.stringify([S.scoring, S.export, E.saves, S.link && [S.link.last, S.link.busy, S.link.settings]]);
    case 'eclectic.notes': return JSON.stringify([S.link && S.link.ready, S.link && S.link.cue]);
    case 'eclectic.presets': return JSON.stringify([LIB && LIB.rev, t, E.instrument && E.instrument.name, G.tab]);
  }
  return block;
}

const GROUP_ORDER = ['Legato', 'Long', 'Short', 'Trem & Trill', 'FX'];
const GROUP_COLOR = {'Legato': '#5ac8fa', 'Long': '#30d158', 'Short': '#ff9f0a', 'Trem & Trill': '#bf5af2', 'FX': '#ff375f'};
let renaming = false;

function dbText(db) {
  if (db == null) return '';
  return (Math.abs(db) < 0.05 ? '0.0' : db.toFixed(1).replace('-', MINUS)) + ' dB';
}

function buildBlock(b, block, E) {
  if (!E || !E.connected) { emptyNote(b, 'Eclectic isn’t running'); return; }
  const t = E.track;
  if (block === 'eclectic.transport') {
    const tr = E.transport;
    const box = el('div', 'tp');
    const lcd = el('div', 'lcd');
    lcd.appendChild(el('div', 'pos' + (tr.recording ? ' recording' : tr.playing ? ' rolling' : ''), tr.position || '–'));
    const info = el('div', 'info caps');
    if (tr.tempo) info.appendChild(el('span', '', Math.round(tr.tempo * 100) / 100 + ' BPM'));
    info.appendChild(el('span', tr.cycle ? 'on' : '', 'Cycle'));
    if (tr.recording) info.appendChild(el('span', 'on', 'Rec'));
    lcd.appendChild(info);
    box.append(lcd, sq(icon(tr.playing ? 'stop' : 'play', 18), 'play', tr.playing, () => act({block, op: 'play'})));
    b.appendChild(box);
    return;
  }
  if (block === 'eclectic.groups') return buildGroups(b, E);
  if (block === 'eclectic.scoring') return buildScoring(b, E);
  if (block === 'eclectic.notes') return buildNotes(b);
  if (!t) { emptyNote(b, 'No track selected'); return; }
  if (block === 'eclectic.track') {
    const card = el('div', 'trk');
    if (t.color) card.style.setProperty('--c', t.color);
    const who = el('div', 'who');
    who.appendChild(el('div', 'name', t.name));
    const meta = [E.instrument && E.instrument.name, dbText(E.volume_db), t.count > 1 ? t.count + ' selected' : ''].filter(Boolean);
    who.appendChild(el('div', 'meta caps', meta.join('  ·  ')));
    card.append(who,
      sq('M', 'mute', E.mute, () => act({block, op: 'mute'})),
      sq('S', 'solo', E.solo, () => act({block, op: 'solo'})));
    b.appendChild(card);
  } else if (block === 'eclectic.articulations') {
    if (!E.articulations.length) { emptyNote(b, 'No articulations on ' + t.name); return; }
    const wrap = el('div', 'arts-wrap');
    if (E.notes_selected) wrap.appendChild(el('div', 'sel-note caps', `Sets ${plural(E.notes_selected, 'selected note')}`));
    const cols = el('div', 'art-groups');
    for (const g of GROUP_ORDER) {
      const items = E.articulations.map((a, i) => [a, i]).filter(([a]) => a.group === g);
      if (!items.length) continue;
      const col = el('div', 'art-group');
      col.style.setProperty('--c', GROUP_COLOR[g]);
      const head = el('div', 'art-head caps');
      head.append(el('i'), el('span', '', g), el('span', 'n', String(items.length)));
      col.appendChild(head);
      for (const [a, i] of items) {
        const btn = tapEl('button', 'art' + (i === E.articulation ? ' on' : ''), () => act({block, op: 'set', name: a.name}));
        btn.appendChild(el('span', '', a.name));
        col.appendChild(btn);
      }
      cols.appendChild(col);
    }
    wrap.appendChild(cols);
    b.appendChild(wrap);
  } else if (block === 'eclectic.inserts') {
    const rack = el('div', 'rack');
    const slot = (p, k, cls) => {
      const x = tapEl('button', 'slot ' + cls + (E.plugin && E.plugin.handle === p.handle ? ' on' : ''),
        () => act({block: 'eclectic.plugin', op: 'focus', handle: p.handle}));
      x.append(el('span', 'k caps', k), el('span', 'nm', p.name));
      return x;
    };
    if (E.instrument) rack.appendChild(slot(E.instrument, 'Instrument', 'inst'));
    E.inserts.forEach((x, i) => rack.appendChild(slot(x, 'Insert ' + (i + 1), '')));
    if (!E.instrument && !E.inserts.length) { emptyNote(b, 'No plug-ins on ' + t.name); return; }
    b.appendChild(rack);
  } else if (block === 'eclectic.plugin') {
    return buildPlugin(b, E);
  } else if (block === 'eclectic.groups') {
    return buildGroups(b, E);
  } else if (block === 'eclectic.presets') {
    return buildPresets(b, E);
  } else if (block === 'eclectic.cc') {
    const strip = el('div', 'strip cc-strip');
    const shows = E.cc.map((c) => {
      const id = 'cc:' + c.cc;
      const f = mkFader({id, kind: 'fader', badge: 'CC' + c.cc, foot: c.name, vertical: true, int: true, min: 0, max: 127,
        onValue: (v) => sendValue(id, {block, op: 'set', cc: c.cc, value: v / 127})}, false);
      strip.appendChild(f);
      return [c.cc, f];
    });
    b.appendChild(strip);
    return (E2) => {
      for (const [cc, f] of shows) {
        const c = E2.cc.find((x) => x.cc === cc);
        if (c && c.value != null) f._show(Math.round(c.value * 127));
      }
    };
  }
}

function buildPlugin(b, E) {
  const box = el('div', 'plug');
  const head = el('div', 'plug-head');
  const p = E.plugin;
  head.appendChild(el('div', 'plug-name', p ? p.name : 'Plug-in controls'));
  if (p) head.appendChild(el('span', 'caps', E.learn ? 'Learning' : plural(p.params.length, 'control')));
  head.appendChild(el('span', 'grow'));
  const learn = tapEl('button', 'pill-btn learn' + (E.learn ? ' on' : ''), () => act({block: 'eclectic.plugin', op: 'learn', on: !E.learn}));
  learn.append(el('span', 'rdot'), el('span', '', E.learn ? 'Stop learning' : 'Learn'));
  if (p && p.params.length) {
    head.appendChild(tapEl('button', 'pill-btn' + (renaming ? ' on' : ''), () => { renaming = !renaming; update(); }));
    head.lastChild.textContent = renaming ? 'Done' : 'Rename';
  }
  head.appendChild(learn);
  box.appendChild(head);
  b.appendChild(box);
  if (!p || !p.params.length) {
    emptyNote(box, !p
      ? (E.learn ? 'Move a control in a plug-in window of this track' : 'Open a plug-in window, or tap a plug-in, then Learn')
      : (E.learn ? `Move controls in ${p.name}: each one lands here` : `Nothing learned for ${p.name} yet`));
    return;
  }
  const strip = el('div', 'strip');
  const shows = [];
  for (const q of p.params) {
    if (renaming) {
      const x = el('div', 'ctl rename');
      x.append(el('div', 'lb', q.name), el('div', 'caps', 'Tap to rename'));
      x.addEventListener('click', () => {
        const name = prompt(`Name for ${q.name} (empty: remove it)`, q.name);
        if (name === null) return;
        act(name.trim() ? {block: 'eclectic.plugin', op: 'rename', id: q.id, name: name.trim()} : {block: 'eclectic.plugin', op: 'remove', id: q.id});
      });
      strip.appendChild(x);
      continue;
    }
    const id = `plugin:${p.handle}:${q.id}`;
    const k = mkKnob({id, kind: 'knob', label: q.name, min: 0, max: 1,
      current: () => { const cur = S.eclectic.plugin && S.eclectic.plugin.params.find((x) => x.id === q.id); return cur ? cur.value : null; },
      onValue: (v) => sendValue(id, {block: 'eclectic.plugin', op: 'set', id: q.id, value: v})}, false);
    strip.appendChild(k);
    shows.push([q.id, k]);
  }
  box.appendChild(strip);
  return (E2) => {
    if (!E2.plugin) return;
    for (const [pid, k] of shows) {
      const q = E2.plugin.params.find((x) => x.id === pid);
      if (q && q.value != null) k._show(q.value);
    }
  };
}

// ── template pages: track groups, scenes, presets, inserts ─────────────────────────────────
// The template (up to a couple of thousand tracks) isn't in every state message: the state says
// library_rev and the list is fetched once per change.
let LIB = null, libWant = -1, libBusy = false;
const G = Object.assign({group: null, mode: 'select', show: 'all', tab: 'presets'},
  JSON.parse(localStorage.getItem('ds_surface_groups') || '{}'));
const saveG = () => localStorage.setItem('ds_surface_groups', JSON.stringify(G));

function loadLibrary() {
  const E = S && S.eclectic;
  if (!E || !E.connected || libBusy || !S.page) return;
  if (!S.page.items.some((i) => i.block === 'eclectic.groups' || i.block === 'eclectic.presets')) return;
  if (LIB && LIB.rev === E.library_rev) return;
  if (libWant === E.library_rev) return;    // asked already, an error toast was shown
  libBusy = true; libWant = E.library_rev;
  get('library').then((d) => { LIB = d; }).catch((e) => toast(e.message, true))
    .finally(() => { libBusy = false; update(); });
}

function seg(options, value, pick, cls) {
  const box = el('div', 'seg' + (cls ? ' ' + cls : ''));
  for (const [v, label] of options) box.appendChild(tapEl('button', 'opt' + (v === value ? ' on' : ''), () => pick(v)));
  [...box.children].forEach((c, i) => { c.textContent = options[i][1]; });
  return box;
}

function buildGroups(b, E) {
  if (!LIB) { emptyNote(b, 'Reading the template…'); return; }
  if (!LIB.groups.length) { emptyNote(b, 'No tracks in this project'); return; }
  const groups = LIB.groups;
  if (G.group !== 'recent' && !groups.some((g) => String(g.handle) === G.group)) G.group = String(groups[0].handle);
  const cur = E.track ? E.track.handle : 0;
  const box = el('div', 'grp');
  // head: groups as chips, then what a tap does
  const head = el('div', 'grp-head');
  const chips = el('div', 'chips');
  const chip = (id, name, color, n) => {
    const c = tapEl('button', 'chip' + (G.group === id ? ' on' : ''), () => { G.group = id; saveG(); update(); });
    if (color) c.style.setProperty('--c', color);
    c.append(el('i'), el('span', '', name));
    if (n != null) c.appendChild(el('span', 'n', String(n)));
    return c;
  };
  if (E.recent && E.recent.length) chips.appendChild(chip('recent', 'Recent', null, null)).classList.add('recent');
  for (const g of groups) chips.appendChild(chip(String(g.handle), g.name, g.color, g.items.filter((x) => !x.folder).length));
  head.appendChild(chips);
  head.appendChild(seg([['select', 'Select'], ['mix', 'Mix']], G.mode, (v) => { G.mode = v; saveG(); update(); }));
  if (G.mode === 'select') {
    const only = tapEl('button', 'pill-btn' + (G.show === 'only' ? ' on' : ''), () => { G.show = G.show === 'only' ? 'all' : 'only'; saveG(); update(); });
    only.textContent = G.show === 'only' ? 'Show only it' : 'Show all';
    only.title = 'After picking a track: keep the track list filtered to it, or show every track';
    head.appendChild(only);
  }
  if (LIB.tags.length) {
    const sc = tapEl('button', 'pill-btn', () => popover(sc, 'Scenes · show tracks tagged',
      [['All tracks', () => act({block: 'eclectic.groups', op: 'scene', tag: ''})]].concat(
        LIB.tags.map((t) => ['#' + t.tag + '  ·  ' + t.count, () => act({block: 'eclectic.groups', op: 'scene', tag: t.tag})]))));
    sc.textContent = 'Scenes';
    head.appendChild(sc);
  }
  box.appendChild(head);
  // body
  let items;
  if (G.group === 'recent') items = (E.recent || []).map((r) => ({handle: r.handle, name: r.name, color: r.color, depth: 0}));
  else items = groups.find((g) => String(g.handle) === G.group).items;
  const group = groups.find((g) => String(g.handle) === G.group);
  if (!items.length) { emptyNote(box, 'Nothing here yet'); b.appendChild(box); return; }
  if (G.mode === 'select') {
    const grid = el('div', 'tgrid');
    for (const x of items) {
      if (x.folder) { grid.appendChild(el('div', 'sub caps', x.name)).style.setProperty('--d', x.depth); continue; }
      const btn = tapEl('button', 'tb' + (x.handle === cur ? ' on' : ''),
        () => act({block: 'eclectic.groups', op: 'go', handle: x.handle, show: G.show}, btn));
      btn.style.setProperty('--c', x.color || (group && group.color) || 'var(--tx4)');
      btn.appendChild(el('span', 'nm', x.name));
      if (x.tags && x.tags.length) btn.appendChild(el('span', 'tg', x.tags.map((t) => '#' + t).join(' ')));
      grid.appendChild(btn);
    }
    box.appendChild(grid);
    b.appendChild(box);
    return;
  }
  // mix: a fader per track, with mute and solo
  const tracks = items.filter((x) => !x.folder);
  post('act', {block: 'eclectic.groups', op: 'watch', handles: tracks.map((x) => x.handle)}).catch((e) => toast(e.message, true));
  const strip = el('div', 'strip mix-strip');
  const rows = tracks.map((x) => {
    const id = 'vol:' + x.handle;
    const col = el('div', 'mx' + (x.handle === cur ? ' cur' : ''));
    col.style.setProperty('--c', x.color || (group && group.color) || 'var(--tx4)');
    const f = mkFader({id, kind: 'fader', label: '', vertical: true, bind: 'eclectic.volume_db', min: -60, max: 6, default: 0,
      onValue: (v) => sendValue(id, {block: 'eclectic.groups', op: 'vol', handle: x.handle, value: v})}, false);
    const ms = el('div', 'ms');
    const m = sq('M', 'mute', false, () => act({block: 'eclectic.groups', op: 'mute', handle: x.handle}));
    const so = sq('S', 'solo', false, () => act({block: 'eclectic.groups', op: 'solo', handle: x.handle}));
    ms.append(m, so);
    col.append(f, ms, el('div', 'nm', x.name));
    strip.appendChild(col);
    return [x.handle, f, m, so];
  });
  box.appendChild(strip);
  b.appendChild(box);
  return (E2) => {
    const w = E2.watched || {};
    for (const [h, f, m, so] of rows) {
      const v = w[h];
      if (!v) continue;
      if (v.volume_db != null) f._show(v.volume_db);
      m.classList.toggle('on', !!v.mute);
      so.classList.toggle('on', !!v.solo);
    }
  };
}

// the open project → DS Scoring's importer, as a Cubase XML export would (no file, no export)
const HOW = {markers: 'from your cue markers', assumed: 'assumed from the cue list', set: 'set here'};

function markersLine(L) {
  const m = L.last;
  if (L.busy) return ['Placing cue markers…', ''];
  if (!m) return null;
  if (m.error) return [m.error, 'err'];
  const bits = [];
  if (m.placed) bits.push(`${plural(m.placed, 'cue')} placed`);
  if (m.moved) bits.push(`${m.moved} moved`);
  if (!m.placed && !m.moved) bits.push('Cue markers up to date');
  if (m.notes_placed) bits.push(plural(m.notes_placed, 'director note'));
  if (m.notes_removed) bits.push(`${m.notes_removed} resolved note${m.notes_removed === 1 ? '' : 's'} taken off`);
  if (m.no_tc) bits.push(`${m.no_tc} without In TC`);
  return [`${m.at} · ${bits.join(' · ')}`, 'ok'];
}

function buildScoring(b, E) {
  const sc = S.scoring || {}, last = sc.last, L = S.link;
  // saved in Eclectic since the last send: worth sending again
  const stale = sc.sent_saves != null && E.saves > sc.sent_saves;
  const box = el('div', 'scoring');
  const who = el('div', 'who');
  const k = who.appendChild(el('div', 'k caps', 'DS Scoring'));
  if (stale) k.appendChild(el('span', 'stale', 'Saved since last send'));
  let line, cls = '';
  if (sc.busy) line = 'Reading the project…';
  else if (!last) line = 'Cues, instruments and playing time, straight from this project';
  else if (last.error) { line = last.error; cls = 'err'; }
  else {
    line = `Sent ${last.at} · ${plural(last.cues, 'cue')} · ${plural(last.tracks, 'track')}` +
      (last.matched ? ' · open the Import badge in DS Scoring' : ' · DS Scoring asks which project');
    cls = 'ok';
  }
  // the newer of the two results shows; the marker one wins while it's running
  const ml = L && L.ready ? markersLine(L) : null;
  if (ml && (L.busy || !last || (L.last && L.last.at >= (last.at || '')))) [line, cls] = ml;
  const X = S.export || {};
  if (X.busy) { line = `Exporting ${X.name} · ${Math.round((X.progress || 0) * 100)}%`; cls = ''; }
  else if (X.last && X.last.at >= ([last && last.at, L && L.last && L.last.at].filter(Boolean).sort().pop() || '')) {
    [line, cls] = X.last.error ? [X.last.error, 'err'] : [`${X.last.at} · Exported ${X.last.name}`, 'ok'];
  }
  who.appendChild(el('div', 'line ' + cls, line));
  if (L && L.ready) {
    const st = L.settings || {};
    const where = tapEl('button', 'where', () => scoringSettings(L));
    where.title = 'Where the project starts, and which episode it is';
    where.appendChild(el('span', 'mono', st.start_tc ? 'Starts ' + st.start_tc : 'Start timecode: on first run'));
    if (st.start_tc) where.appendChild(el('span', 'how', st.start_how === 'bar' ? `cue at bar ${st.cue_bar || 1}` : (HOW[st.start_how] || '')));
    if (st.episode != null) where.appendChild(el('span', 'mono', 'EP' + String(st.episode).padStart(2, '0')));
    who.appendChild(where);
    if (L.last && L.last.episodes) {
      const eps = el('div', 'eps');
      for (const n of L.last.episodes) {
        const x = tapEl('button', 'chip', () => act({block: 'eclectic.scoring', op: 'settings', episode: n})
          .then((ok) => ok && act({block: 'eclectic.scoring', op: 'markers'})));
        x.textContent = 'EP' + String(n).padStart(2, '0');
        eps.appendChild(x);
      }
      who.appendChild(eps);
    }
  }
  box.appendChild(who);
  if (L && L.ready) {
    const mk = tapEl('button', 'send' + (L.busy ? ' busy' : ''), () => { if (!L.busy) act({block: 'eclectic.scoring', op: 'markers'}, mk); });
    mk.title = 'Cue markers from DS Scoring In/Out timecodes, and open director notes as markers';
    mk.append(icon('flag', 15), el('span', '', L.busy ? 'Placing' : 'Cue markers'));
    box.appendChild(mk);
  }
  const xb = tapEl('button', 'send' + (X.busy ? ' busy' : ''), () => { if (!X.busy) act({block: 'eclectic.scoring', op: 'export'}, xb); });
  xb.title = "Exports the cue under the playhead (a cue project: its cue) with Eclectic's export settings, named after its cue marker";
  xb.append(icon('export', 15), el('span', '', X.busy ? 'Exporting' : 'Export cue'));
  box.appendChild(xb);
  const tcb = tapEl('button', 'send', () => act({block: 'eclectic.scoring', op: 'timecode'}, tcb));
  tcb.title = "Opens Eclectic's Set Project Timecode at Playhead: type the burn-in of the frame you're on";
  tcb.append(icon('clock', 15), el('span', '', 'Set timecode'));
  box.appendChild(tcb);
  const go = tapEl('button', 'send' + (sc.busy ? ' busy' : '') + (stale ? ' due' : ''), () => { if (!sc.busy) act({block: 'eclectic.scoring', op: 'send'}, go); });
  go.append(icon('bolt', 15), el('span', '', sc.busy ? 'Sending' : 'Send to DS Scoring'));
  box.appendChild(go);
  b.appendChild(box);
}

function scoringSettings(L) {
  const st = L.settings || {};
  const sh = openSheet('Cue markers');
  const tc = field(sh, 'Project starts at', st.start_how === 'set' ? st.start_tc : '', {placeholder: st.start_tc || '01:00:00:00',
    hint: 'The picture timecode at the start of this Eclectic project. Empty: a cue project puts its cue at the bar below; otherwise worked out from cue markers already here, else the hour of the first cue.'});
  tc.inputMode = 'numeric';
  tc.addEventListener('input', () => {
    const d = tc.value.replace(/\D/g, '').slice(0, 8);
    tc.value = d.length > 2 ? d.match(/.{1,2}/g).join(':') : d;
  });
  const bar = field(sh, 'Cue starts at bar', String(st.cue_bar || 1), {type: 'number',
    hint: 'Projects named after one cue: its In timecode (the file start) lands on this bar.'});
  bar.inputMode = 'numeric';
  const ep = field(sh, 'Episode', st.episode == null ? '' : String(st.episode), {type: 'number',
    hint: 'Only for series. Empty: from an EPxx folder in the project path.'});
  sheetButtons(sh, [
    ['Cancel', closeSheet],
    ['Save', async () => {
      if (await act({block: 'eclectic.scoring', op: 'settings', start_tc: tc.value.trim(), cue_bar: bar.value.trim(), episode: ep.value.trim()})) closeSheet();
    }, 'primary'],
  ]);
}

const KIND = {director: ['Director', 'dir'], orch: ['Orchestration', 'orch'], mix: ['Mix', 'mix'], rec: ['Recording', 'rec'], note: ['Note', '']};

function agoText(iso) {
  if (!iso) return '';
  const d = (Date.now() - Date.parse(iso)) / 1000;
  if (!(d >= 0)) return '';
  if (d < 3600) return Math.max(1, Math.floor(d / 60)) + 'm';
  if (d < 86400) return Math.floor(d / 3600) + 'h';
  if (d < 86400 * 30) return Math.floor(d / 86400) + 'd';
  return new Date(iso).toLocaleDateString([], {day: 'numeric', month: 'short'});
}

function tsText(s) {
  const m = Math.floor(s / 60), x = Math.floor(s % 60);
  return `${m}:${String(x).padStart(2, '0')}`;
}

function buildNotes(b) {
  const L = S.link;
  if (!L || !L.ready) { emptyNote(b, 'Notes from DS Scoring need DS Monitor’s DS_MONITOR_SECRET'); return; }
  const c = L.cue || {};
  const box = el('div', 'nts');
  const head = el('div', 'nts-head');
  head.appendChild(el('span', 'k caps', 'Notes'));
  head.appendChild(el('span', 'cue mono', c.cue ? (c.title || c.cue) : '—'));
  if (c.at) head.appendChild(el('span', 'at caps', 'Read ' + c.at));
  if (c.cue) {
    const r = tapEl('button', 'pill-btn', () => act({block: 'eclectic.scoring', op: 'notes'}));
    r.title = 'Read the notes again';
    r.appendChild(icon('redo', 14));
    head.appendChild(r);
  }
  box.appendChild(head);
  const list = el('div', 'nts-list');
  box.appendChild(list);
  b.appendChild(box);
  if (!c.cue) { emptyNote(list, 'Move the playhead into a cue to see its notes'); return; }
  if (c.loading) { emptyNote(list, 'Reading notes…'); return; }
  if (c.error) { list.appendChild(el('div', 'nts-err', c.error)); return; }
  const notes = (c.notes || []).slice().sort((a, b2) => (a.done - b2.done) || String(b2.at).localeCompare(String(a.at)));
  if (!notes.length) { emptyNote(list, 'No notes on this cue'); return; }
  const open = notes.filter((n) => !n.done).length;
  head.insertBefore(el('span', 'count caps', `${open} open`), head.children[2] || null);
  for (const n of notes) {
    const [label, cls] = KIND[n.kind] || [n.kind, ''];
    const row = el('div', 'nt ' + cls + (n.done ? ' done' : ''));
    const meta = el('div', 'meta');
    if (n.task) {
      const bx = meta.appendChild(el('span', 'box' + (n.done ? ' on' : '')));
      if (n.done) bx.appendChild(icon('check', 10));
    }
    meta.appendChild(el('span', 'kind caps', label));
    if (n.by) meta.appendChild(el('span', 'by', n.by));
    if (n.secs != null) meta.appendChild(el('span', 'ts mono', tsText(n.secs)));
    meta.appendChild(el('span', 'ago mono', agoText(n.at)));
    row.appendChild(meta);
    row.appendChild(el('div', 'txt', n.text + (n.image ? ' · picture in DS Scoring' : '')));
    list.appendChild(row);
  }
}

function buildPresets(b, E) {
  if (!LIB) { emptyNote(b, 'Reading presets and effects…'); return; }
  const t = E.track;
  const box = el('div', 'prs');
  const head = el('div', 'grp-head');
  head.appendChild(seg([['presets', 'Instrument presets'], ['inserts', 'Add insert']], G.tab, (v) => { G.tab = v; saveG(); update(); }));
  head.appendChild(el('span', 'on-trk caps', 'on ' + t.name));
  const find = el('input', 'find');
  find.type = 'search'; find.placeholder = 'Find'; find.autocomplete = 'off';
  head.appendChild(find);
  const reload = tapEl('button', 'pill-btn', () => act({block: 'eclectic.presets', op: 'reload'}));
  reload.textContent = 'Reload'; reload.title = 'Read presets and installed effects again';
  head.appendChild(reload);
  box.appendChild(head);
  const grid = el('div', 'pgrid');
  const btns = [];
  const button = (name, cls, fire) => {
    const x = tapEl('button', 'pb ' + cls, () => fire(x));
    x.appendChild(el('span', '', name));
    x.dataset.n = name.toLowerCase();
    btns.push(x);
    return x;
  };
  if (G.tab === 'presets') {
    if (!LIB.presets.length) emptyNote(box, 'No instrument presets saved yet');
    for (const p of LIB.presets) {
      if (p.folder) { grid.appendChild(el('div', 'sub caps', p.name)); continue; }
      grid.appendChild(button(p.name, '', (x) => popover(x, `Load on ${t.name}?`, [
        [`Replace ${E.instrument ? E.instrument.name : 'the instrument'} with \u201c${p.name}\u201d. Can\u2019t be undone`,
          () => act({block: 'eclectic.presets', op: 'preset', name: p.name}, x), 'danger'],
        ['Cancel', () => {}]])));
    }
  } else {
    if (!LIB.effects.length) emptyNote(box, 'No effects found');
    const usual = new Set(LIB.usual_effects);
    if (usual.size) grid.appendChild(el('div', 'sub caps', 'Usual'));
    const ins = (name) => button(name, '', (x) => act({block: 'eclectic.presets', op: 'insert', name}, x));
    LIB.usual_effects.forEach((n) => grid.appendChild(ins(n)));
    if (usual.size) grid.appendChild(el('div', 'sub caps', 'All effects'));
    LIB.effects.filter((n) => !usual.has(n)).forEach((n) => grid.appendChild(ins(n)));
  }
  box.appendChild(grid);
  find.addEventListener('input', () => {
    const words = find.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const x of btns) x.hidden = !words.every((w) => x.dataset.n.includes(w));
    grid.querySelectorAll('.sub').forEach((s) => { s.hidden = words.length > 0; });
  });
  b.appendChild(box);
}

// ── page picker ────────────────────────────────────────────────────────────────────────────
$('pageBtn').addEventListener('click', () => {
  if (!S || editing) return;
  const sh = openSheet('Pages');
  sh.classList.add('picker');
  const add = (label, id, on, note) => {
    const b = el('button', 'pg' + (on ? ' on' : ''));
    b.appendChild(el('span', '', label));
    if (note) b.appendChild(el('span', 'caps', note));
    b.addEventListener('click', () => { post('pin', {page: id}).catch((e) => toast(e.message, true)); closeSheet(); });
    sh.appendChild(b);
  };
  add('Follow the front window', null, !S.pinned, S.pinned ? '' : 'On');
  sh.appendChild(el('h4', '', 'Pin a page'));
  S.pages.forEach((p) => add(p.name, p.id, S.pinned === p.id, S.page && S.page.id === p.id ? 'Showing' : ''));
  sheetButtons(sh, [['Close', closeSheet]]);
});

// ── editor ─────────────────────────────────────────────────────────────────────────────────
const clone = (o) => JSON.parse(JSON.stringify(o));

function openSheet(title) {
  const sh = $('sheet');
  sh.innerHTML = '';
  sh.className = 'sheet';
  sh.hidden = false;
  sh.appendChild(el('h3', '', title));
  return sh;
}
function closeSheet() { $('sheet').hidden = true; }
function sheetButtons(sh, list) {
  const row = el('div', 'btns');
  for (const [label, fn, cls] of list) {
    const b = el('button', cls || '', label);
    b.addEventListener('click', fn);
    row.appendChild(b);
  }
  sh.appendChild(row);
  return row;
}
function field(parent, label, value, opts = {}) {
  const sh = parent.appendChild(el('div', 'fld'));
  sh.appendChild(el('label', '', label));
  let inp;
  if (opts.choices) {
    inp = el('select');
    for (const c of opts.choices) {
      const o = el('option', '', c === '' ? '—' : c);
      o.value = c;
      inp.appendChild(o);
    }
    inp.value = value == null ? '' : value;
  } else if (opts.area) {
    inp = el('textarea');
    inp.value = value == null ? '' : value;
  } else {
    inp = el('input');
    inp.type = opts.type || 'text';
    inp.value = value == null ? '' : value;
    if (opts.placeholder) inp.placeholder = opts.placeholder;
  }
  sh.appendChild(inp);
  if (opts.hint) sh.appendChild(el('div', 'hint', opts.hint));
  return inp;
}

$('editBtn').addEventListener('click', async () => {
  if (editing) return stopEditing();
  try {
    meta = await get('meta');
    let id = S && S.page ? S.page.id : null, src = null, isNew = false;
    if (id) src = await get('source?id=' + encodeURIComponent(id));
    if (!src) {
      const app = (S && S.front.app) || 'App';
      id = app.replace(/[^A-Za-z0-9 _-]/g, '').trim() || 'page';
      src = {name: app, match: {app}, columns: 6, items: []};
      isNew = true;
    }
    editing = {id, src: clone(src), sel: null, isNew};
    document.body.classList.add('editing');
    $('editBtn').textContent = 'Done';
    $('editBtn').classList.add('on');
    drawEdit();
    openPage();
  } catch (e) { toast(e.message, true); }
});

function stopEditing() {
  editing = null;
  document.body.classList.remove('editing');
  $('editBtn').textContent = 'Edit';
  $('editBtn').classList.remove('on');
  closeSheet();
  builtFor = '';
  render();
}

function normalized(src) {
  return (src.items || []).map((it, i) => {
    if ('section' in it) return {kind: 'section', label: it.section, at: it.at, span: it.span};
    if ('block' in it) return {kind: 'block', block: it.block, span: it.span, rows: it.rows, at: it.at};
    const n = Object.assign({}, it, {kind: it.type || 'button', id: 'edit:' + i});
    if (it.options) n.options = it.options.map((o) => o.label);
    n.dirs = (meta ? meta.pad_dirs : []).filter((d) => d in it);
    return n;
  });
}

function drawEdit() {
  $('empty').hidden = true;
  $('pageName').textContent = 'Editing ' + (editing.src.name || editing.id);
  build(normalized(editing.src), editing.src.columns || 6, true);
}

function openPage() {
  editing.sel = null;
  drawEdit();
  const src = editing.src;
  const sh = openSheet('Page');
  const fileIn = field(sh, 'File name', editing.id, {hint: editing.isNew ? 'Saved in your pages folder on the Mac.' : 'Saving with a new name makes a copy.'});
  const nameIn = field(sh, 'Name', src.name);
  const appIn = field(sh, 'Shows when this app is in front', src.match.app, {hint: 'App name or bundle id; * for every app.'});
  const useFront = el('button', 'small', 'Use ' + ((S && S.front.app) || 'front app'));
  useFront.addEventListener('click', () => { appIn.value = (S && S.front.app) || appIn.value; });
  sh.appendChild(useFront);
  const titleIn = field(sh, '…and the window title contains (optional pattern)', src.match.title || '', {hint: 'e.g. Pro-Q for a plug-in window. Pages with a title win over the app’s plain page.'});
  const edIn = field(sh, '…in this Eclectic editor (optional)', src.match.editor || '', {choices: ['', 'timeline', 'midi', 'score', 'modular']});
  const selIn = field(sh, '…while this is selected in Eclectic (optional)', src.match.selection || '', {choices: ['', 'notes', 'audio']});
  const colsIn = field(sh, 'Columns', src.columns || 6, {type: 'number'});
  const showIn = field(sh, 'Shows', src.manual ? 'only when picked' : 'automatically', {choices: ['automatically', 'only when picked'], hint: 'Only when picked: a second page for the same app, chosen from the page list.'});
  const apply = () => {
    editing.id = fileIn.value.trim();
    src.name = nameIn.value.trim() || editing.id;
    src.match = {app: appIn.value.trim() || '*'};
    if (titleIn.value.trim()) src.match.title = titleIn.value.trim();
    if (edIn.value) src.match.editor = edIn.value;
    if (selIn.value) src.match.selection = selIn.value;
    src.columns = Math.max(1, Math.min(16, parseInt(colsIn.value, 10) || 6));
    if (showIn.value === 'only when picked') src.manual = true; else delete src.manual;
    drawEdit();
  };
  for (const i of [fileIn, nameIn, appIn, titleIn, edIn, selIn, colsIn, showIn]) i.addEventListener('change', apply);
  sh.appendChild(el('h4', '', 'Add'));
  sheetButtons(sh, [
    ['Button', () => addItem({label: 'New', action: {type: 'keys', keys: ''}})],
    ['Toggle', () => addItem({type: 'toggle', label: 'Toggle', on: {type: 'keys', keys: ''}, off: {type: 'keys', keys: ''}})],
    ['Menu', () => addItem({type: 'menu', label: 'Menu', options: [{label: '1', action: {type: 'keys', keys: ''}}, {label: '2', action: {type: 'keys', keys: ''}}]})],
    ['Snapshots', () => addItem({type: 'snapshots', label: 'Snapshots', slots: 4, span: 2})],
    ['Multi', () => addItem({type: 'multi', label: 'Choose', options: [{label: '1', action: {type: 'keys', keys: ''}}, {label: '2', action: {type: 'keys', keys: ''}}], span: 2})],
    ['Fader', () => addItem({type: 'fader', label: 'Fader', min: 0, max: 1, rows: 3, value: {type: 'applescript', script: '-- $value'}})],
    ['Knob', () => addItem({type: 'knob', label: 'Knob', min: 0, max: 1, value: {type: 'applescript', script: '-- $value'}})],
    ['XY', () => addItem({type: 'xy', label: 'XY', span: 2, rows: 2, x: {min: 0, max: 1, value: {type: 'applescript', script: '-- $value'}}, y: {min: 0, max: 1, value: {type: 'applescript', script: '-- $value'}}})],
    ['Pad', () => addItem({type: 'pad', label: 'Pad', span: 2, rows: 2, tap: {type: 'keys', keys: ''}})],
    ['Section', () => addItem({section: 'Section'})],
    ['Eclectic block', () => addItem({block: 'eclectic.track'})],
  ]);
  const err = el('div', 'err');
  sheetButtons(sh, [['Save', save, 'primary'], ['Cancel', stopEditing]]);
  sh.appendChild(err);
  editing.err = err;
}

function addItem(item) {
  editing.src.items.push(item);
  openItem(editing.src.items.length - 1);
}

async function save() {
  try {
    await post('save', {id: editing.id, page: editing.src});
    toast('Saved');
    stopEditing();
  } catch (e) {
    if (editing && editing.err) editing.err.textContent = e.message;
    toast(e.message, true);
  }
}

// one action, edited in place: returns a function that reads it back (or null for none)
function actionEditor(sh, title, action, opts = {}) {
  const box = el('div', 'act');
  box.appendChild(el('label', '', title));
  sh.appendChild(box);
  const types = opts.value ? meta.value_actions : Object.keys(meta.actions);
  const typeSel = el('select');
  for (const t of (opts.optional ? [''] : []).concat(types)) {
    const o = el('option', '', t || 'none');
    o.value = t;
    typeSel.appendChild(o);
  }
  typeSel.value = action ? action.type : '';
  box.appendChild(typeSel);
  const body = el('div');
  box.appendChild(body);
  let read = () => null;
  const HINTS = {
    keys: 'e.g. cmd+shift+s, f5, return', km: 'Keyboard Maestro macro name or UUID',
    shortcut: 'Apple Shortcuts name', menu: 'Menu path: File › Save As…', open: 'File, folder, app or URL',
    dsmonitor: 'A DS Monitor action name', eclectic_command: 'Exact command palette name, e.g. Play / Stop',
    eclectic: 'Eclectic API function, e.g. set_track_volume', applescript: 'AppleScript',
  };
  const draw = () => {
    body.innerHTML = '';
    const t = typeSel.value;
    const a = action && action.type === t ? action : {type: t};
    if (!t) { read = () => null; return; }
    const ins = {};
    for (const f of meta.actions[t]) {
      let v = a[f];
      if (f === 'path') v = (v || []).join(' › ');
      if (f === 'steps') v = JSON.stringify(v || [], null, 1);
      ins[f] = field(body, f, v, {area: f === 'script' || f === 'steps', type: f === 'seconds' ? 'number' : 'text', hint: f === 'steps' ? 'A JSON list of actions' : HINTS[t]});
    }
    if (t === 'eclectic') ins.args = field(body, 'args (JSON)', JSON.stringify(a.args || {}), {area: true, hint: opts.value ? '"$value" is the control’s number, "$track" the selected track.' : '"$track" is the selected track.'});
    if (t === 'applescript' && opts.value) body.appendChild(el('div', 'hint', '$value is replaced by the number.'));
    if (t === 'eclectic_command') commandFinder(body, ins.name);
    read = () => {
      const out = Object.assign({}, action && action.type === t ? action : {}, {type: t});   // keeps fields the sheet doesn't show (e.g. a menu's app)
      for (const f of meta.actions[t]) {
        const raw = ins[f].value;
        if (f === 'path') out.path = raw.split(/\s*[›>]\s*/).filter(Boolean);
        else if (f === 'steps') out.steps = JSON.parse(raw || '[]');
        else if (f === 'seconds') out.seconds = parseFloat(raw) || 0;
        else out[f] = raw;
      }
      if (ins.args) out.args = JSON.parse(ins.args.value || '{}');
      return out;
    };
  };
  typeSel.addEventListener('change', draw);
  draw();
  return () => read();
}

// MIDI controllers an axis plays into Eclectic: "1, 11" → [1, 11]; empty → none
function ccField(sh, cur) {
  const inp = field(sh, 'Or send MIDI CC (Eclectic)', (cur || []).join(', '), {placeholder: 'e.g. 1, 11', hint: 'Plays into the selected Eclectic track and records with it; several numbers move together. Range 0–127 unless Min/Max say otherwise.'});
  return () => {
    const nums = inp.value.split(/[\s,]+/).filter(Boolean).map((x) => parseInt(x, 10)).filter((x) => x >= 0 && x <= 127);
    return nums.length ? nums.slice(0, 16) : null;
  };
}

// search Eclectic's command palette and fill in the exact name
function commandFinder(box, input) {
  const btn = el('button', 'small', 'Find in Eclectic…');
  const list = el('div', 'chips');
  list.style.marginTop = '6px';
  btn.addEventListener('click', async () => {
    list.innerHTML = '';
    try {
      const r = await get('commands?q=' + encodeURIComponent(input.value));
      if (!r.names.length) list.appendChild(el('div', 'muted', 'No command has all these words'));
      for (const n of r.names.slice(0, 60)) {
        const c = el('button', 'chip', n);
        c.addEventListener('click', () => { input.value = n; list.innerHTML = ''; });
        list.appendChild(c);
      }
    } catch (e) { list.appendChild(el('div', 'muted', e.message)); }
  });
  box.append(btn, list);
}

function openItem(i) {
  editing.sel = i;
  drawEdit();
  const it = editing.src.items[i];
  const sh = openSheet('Edit');
  const readers = [];
  const kind = 'section' in it ? 'section' : 'block' in it ? 'block' : (it.type || 'button');
  if (kind === 'section') {
    const lab = field(sh, 'Heading', it.section);
    readers.push(() => Object.assign({section: lab.value}, it.at ? {at: it.at} : {}, it.at && it.span ? {span: it.span} : {}));
  } else if (kind === 'block') {
    const blk = field(sh, 'Eclectic block', it.block, {choices: meta.blocks, hint: 'Live content for the selected Eclectic track.'});
    const row = el('div', 'row');
    sh.appendChild(row);
    const span = field(row, 'Width', it.span || '', {type: 'number', placeholder: 'full'});
    const rows = field(row, 'Height', it.rows || '', {type: 'number', placeholder: 'auto'});
    readers.push(() => {
      const o = {block: blk.value};
      const s = parseInt(span.value, 10), r = parseInt(rows.value, 10);
      if (s > 0) o.span = s;
      if (r > 0) o.rows = r;
      if (it.at) o.at = it.at;
      return o;
    });
  } else {
    const typeSel = field(sh, 'Control', kind, {choices: meta.controls});
    typeSel.addEventListener('change', () => {
      const t = typeSel.value;
      const base = {label: it.label, color: it.color, span: it.span, rows: it.rows};
      const blank = {type: 'keys', keys: ''}, val = {type: 'applescript', script: '-- $value'};
      const fresh = {button: {action: it.action || blank}, toggle: {on: blank, off: blank},
        multi: {options: [{label: '1', action: blank}, {label: '2', action: blank}]},
        menu: {options: [{label: '1', action: blank}, {label: '2', action: blank}]}, snapshots: {slots: 4},
        fader: {min: 0, max: 1, value: val}, knob: {min: 0, max: 1, value: val},
        xy: {x: {min: 0, max: 1, value: val}, y: {min: 0, max: 1, value: val}}, pad: {tap: blank}}[t];
      const next = Object.assign({}, base, fresh);
      if (t !== 'button') next.type = t;
      for (const k of Object.keys(next)) if (next[k] == null) delete next[k];
      editing.src.items[i] = next;
      openItem(i);
    });
    const lab = field(sh, 'Label', it.label);
    const row = el('div', 'row');
    sh.appendChild(row);
    const span = field(row, 'Width', it.span || 1, {type: 'number'});
    const rows = field(row, 'Height', it.rows || 1, {type: 'number'});
    const col = field(sh, 'Colour', it.color || '', {placeholder: '#e8a028 (empty = none)'});
    let bind = null;
    if (['toggle', 'multi', 'fader', 'knob'].includes(kind)) {
      bind = field(sh, 'Shows live state', it.bind || '', {choices: [''].concat(meta.binds)});
    }
    readers.push(() => {
      const o = {};
      if (kind !== 'button') o.type = kind;
      o.label = lab.value;
      const s = parseInt(span.value, 10), r = parseInt(rows.value, 10);
      if (s > 1) o.span = s;
      if (r > 1) o.rows = r;
      if (col.value.trim()) o.color = col.value.trim();
      if (bind && bind.value) o.bind = bind.value;
      if (it.at) o.at = it.at;
      return o;
    });
    if (kind === 'button') {
      const r = actionEditor(sh, 'Action', it.action);
      readers.push(() => ({action: r()}));
    } else if (kind === 'toggle') {
      const on = actionEditor(sh, 'When switched on', it.on), off = actionEditor(sh, 'When switched off', it.off);
      readers.push(() => ({on: on(), off: off()}));
    } else if (kind === 'snapshots') {
      const slots = field(sh, 'Slots', it.slots || 4, {type: 'number', hint: 'A to H (2–8). A slot keeps every fader, knob, XY, toggle and multi on this page, and the Eclectic CC lanes when the page shows them.'});
      readers.push(() => ({slots: clamp(parseInt(slots.value, 10) || 4, 2, 8)}));
    } else if (kind === 'multi' || kind === 'menu') {
      if (kind === 'menu') {
        const mode = field(sh, 'Opens', it.mode === 'hold' ? 'on hold' : 'on tap', {choices: ['on tap', 'on hold'],
          hint: 'On hold: a tap runs the first option, holding opens the menu.'});
        readers.push(() => (mode.value === 'on hold' ? {mode: 'hold'} : {}));
      }
      const opts = (it.options || []).map((o, j) => {
        const lb = field(sh, 'Option ' + (j + 1) + ' label', o.label);
        const ac = actionEditor(sh, 'Option ' + (j + 1) + ' action', o.action);
        return () => ({label: lb.value, action: ac()});
      });
      sheetButtons(sh, [
        ['+ Option', () => tryCommit(() => { const o = editing.src.items[i].options; if (kind === 'menu' && o.length >= 10) return; o.push({label: String(o.length + 1), action: {type: 'keys', keys: ''}}); openItem(i); })],
        ['− Last option', () => tryCommit(() => { const o = editing.src.items[i].options; if (o.length > 1) o.pop(); openItem(i); })],
      ]);
      readers.push(() => ({options: opts.map((f) => f())}));
    } else if (kind === 'fader' || kind === 'knob') {
      const row2 = el('div', 'row');
      sh.appendChild(row2);
      const lo = field(row2, 'Min', it.min, {type: 'number'}), hi = field(row2, 'Max', it.max, {type: 'number'}), df = field(row2, 'Double-tap to', it.default != null ? it.default : '', {type: 'number'});
      const cc = ccField(sh, it.cc);
      const v = actionEditor(sh, 'Sends (when no CC above)', it.value, {value: true, optional: true});
      readers.push(() => {
        const o = {min: parseFloat(lo.value), max: parseFloat(hi.value)};
        const c = cc();
        if (c) o.cc = c; else o.value = v();
        if (df.value !== '') o.default = parseFloat(df.value);
        return o;
      });
    } else if (kind === 'xy') {
      const axes = ['x', 'y'].map((ax) => {
        const A = it[ax] || {min: 0, max: 1};
        sh.appendChild(el('h4', '', ax === 'x' ? 'Left – right' : 'Down – up'));
        const row2 = el('div', 'row');
        sh.appendChild(row2);
        const lo = field(row2, 'Min', A.min, {type: 'number'}), hi = field(row2, 'Max', A.max, {type: 'number'});
        const cc = ccField(sh, A.cc);
        const v = actionEditor(sh, 'Sends (when no CC above)', A.value, {value: true, optional: true});
        return [ax, () => {
          const o = {min: parseFloat(lo.value), max: parseFloat(hi.value)};
          const c = cc();
          if (c) o.cc = c; else o.value = v();
          return o;
        }];
      });
      const spring = field(sh, 'When let go', it.spring ? 'spring back to the middle' : 'stay', {choices: ['stay', 'spring back to the middle']});
      readers.push(() => Object.assign(Object.fromEntries(axes.map(([ax, f]) => [ax, f()])), spring.value === 'stay' ? {} : {spring: true}));
    } else if (kind === 'pad') {
      const dirs = meta.pad_dirs.map((d) => {
        if (d === 'tap2') sh.appendChild(el('h4', '', 'Two fingers'));
        if (d === 'tap3') sh.appendChild(el('h4', '', 'Three fingers'));
        return [d, actionEditor(sh, gestureName(d).replace(/^\d fingers · /, ''), it[d], {optional: true})];
      });
      readers.push(() => {
        const o = {};
        for (const [d, f] of dirs) { const a = f(); if (a) o[d] = a; }
        return o;
      });
    }
  }
  const err = el('div', 'err');
  const commit = () => {
    const next = {};
    for (const r of readers) Object.assign(next, r());
    editing.src.items[i] = next;
  };
  const tryCommit = (then) => {
    try { commit(); } catch (e) { err.textContent = 'Not valid JSON: ' + e.message; return; }
    then();
  };
  sheetButtons(sh, [
    ['Done', () => tryCommit(openPage), 'primary'],
    ['Earlier', () => tryCommit(() => { if (i > 0) { const a = editing.src.items; [a[i - 1], a[i]] = [a[i], a[i - 1]]; openItem(i - 1); } })],
    ['Later', () => tryCommit(() => { const a = editing.src.items; if (i < a.length - 1) { [a[i + 1], a[i]] = [a[i], a[i + 1]]; openItem(i + 1); } })],
    ['Duplicate', () => tryCommit(() => { editing.src.items.splice(i + 1, 0, clone(editing.src.items[i])); openItem(i + 1); })],
    ['Delete', () => { editing.src.items.splice(i, 1); openPage(); }, 'danger'],
  ]);
  sh.appendChild(err);
}

connect();
