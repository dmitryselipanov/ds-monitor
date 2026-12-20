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

function act(body, tile) {
  post('act', body).then(() => {
    if (tile) { tile.classList.add('flash'); setTimeout(() => tile.classList.remove('flash'), 160); }
  }).catch((e) => {
    toast(e.message, true);
    if (tile) { tile.classList.add('err'); setTimeout(() => tile.classList.remove('err'), 600); }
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
  'eclectic.inserts': 1, 'eclectic.plugin': 2, 'eclectic.cc': 3};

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
  const make = {button: mkButton, toggle: mkToggle, multi: mkMulti, fader: mkFader, knob: mkKnob, xy: mkXY, pad: mkPad}[it.kind];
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
    views[it.id] = {update: (v) => show(it.bind ? v : local[it.id])};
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
  if (!edit) views[it.id] = {update: (v) => show(it.bind && v != null ? v : local[it.id])};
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
  if (!it.onValue) views[it.id] = {update: (v) => { if (!dragging.has(it.id)) show(it.bind ? v : local[it.id]); }};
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
  if (!it.onValue) views[it.id] = {update: (v) => { if (!dragging.has(it.id)) show(it.bind ? v : local[it.id]); }};
  dragValue(n, it, sc, {axis: 'y', show, emit, length: () => 220,
    current: () => (cur != null ? cur : it.current ? it.current() : null)});
  return n;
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
  const val = n.appendChild(el('div', 'val'));
  const X = it.x || {min: 0, max: 1}, Y = it.y || {min: 0, max: 1};
  const show = (x, y) => {
    const fx = (x - X.min) / (X.max - X.min) * 100, fy = 100 - (y - Y.min) / (Y.max - Y.min) * 100;
    puck.style.left = fx + '%'; puck.style.top = fy + '%';
    hv.style.left = fx + '%'; hh.style.top = fy + '%';
    val.textContent = fmt(x, X.min, X.max) + '  ' + fmt(y, Y.min, Y.max);
  };
  show(X.default != null ? X.default : (X.min + X.max) / 2, Y.default != null ? Y.default : (Y.min + Y.max) / 2);
  if (edit) return n;
  const at = (e) => {
    const r = n.getBoundingClientRect();
    return [X.min + clamp((e.clientX - r.left) / r.width, 0, 1) * (X.max - X.min),
            Y.min + clamp(1 - (e.clientY - r.top) / r.height, 0, 1) * (Y.max - Y.min)];
  };
  let on = false;
  const go = (e) => { const [x, y] = at(e); show(x, y); sendValue(it.id, {id: it.id, x, y}); };
  n.addEventListener('pointerdown', (e) => { e.preventDefault(); n.setPointerCapture(e.pointerId); on = true; n.classList.add('dragging'); go(e); });
  n.addEventListener('pointermove', (e) => { if (on) go(e); });
  const end = () => { on = false; n.classList.remove('dragging'); };
  n.addEventListener('pointerup', end);
  n.addEventListener('pointercancel', end);
  return n;
}

function mkPad(it, edit) {
  const n = el('div', 'ctl pad');
  n.appendChild(el('div', 'lb', it.label || ''));
  const chev = {};
  for (const d of ['up', 'down', 'left', 'right']) {
    if (!(it.dirs || []).includes(d)) continue;
    chev[d] = el('span', 'chev ' + d);
    chev[d].appendChild(icon('chev', 14, 14));
    n.appendChild(chev[d]);
  }
  if ((it.dirs || []).includes('hold')) n.appendChild(el('span', 'hold caps', 'Hold'));
  if (edit) return n;
  const hit = (d) => { if (chev[d]) { chev[d].classList.add('hit'); setTimeout(() => chev[d].classList.remove('hit'), 220); } };
  let x0 = 0, y0 = 0, held = false, timer = null;
  n.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    n.setPointerCapture(e.pointerId);
    n.classList.add('down');
    x0 = e.clientX; y0 = e.clientY; held = false;
    clearTimeout(timer);
    if ((it.dirs || []).includes('hold')) timer = setTimeout(() => { held = true; act({id: it.id, dir: 'hold'}, n); }, 500);
  });
  n.addEventListener('pointerup', (e) => {
    clearTimeout(timer);
    n.classList.remove('down');
    if (held) return;
    const dx = e.clientX - x0, dy = e.clientY - y0;
    let dir = 'tap';
    if (Math.max(Math.abs(dx), Math.abs(dy)) > 30) dir = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up');
    if ((it.dirs || []).includes(dir)) { hit(dir); act({id: it.id, dir}, n); }
  });
  n.addEventListener('pointercancel', () => { clearTimeout(timer); n.classList.remove('down'); });
  return n;
}

// ── live values and Eclectic blocks ────────────────────────────────────────────────────────
function update() {
  for (const id in views) views[id].update(S.binds ? S.binds[id] : undefined);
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
      const out = {type: t};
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
    } else if (kind === 'multi') {
      const opts = (it.options || []).map((o, j) => {
        const lb = field(sh, 'Option ' + (j + 1) + ' label', o.label);
        const ac = actionEditor(sh, 'Option ' + (j + 1) + ' action', o.action);
        return () => ({label: lb.value, action: ac()});
      });
      sheetButtons(sh, [
        ['+ Option', () => tryCommit(() => { const o = editing.src.items[i].options; o.push({label: String(o.length + 1), action: {type: 'keys', keys: ''}}); openItem(i); })],
        ['− Last option', () => tryCommit(() => { const o = editing.src.items[i].options; if (o.length > 1) o.pop(); openItem(i); })],
      ]);
      readers.push(() => ({options: opts.map((f) => f())}));
    } else if (kind === 'fader' || kind === 'knob') {
      const row2 = el('div', 'row');
      sh.appendChild(row2);
      const lo = field(row2, 'Min', it.min, {type: 'number'}), hi = field(row2, 'Max', it.max, {type: 'number'}), df = field(row2, 'Double-tap to', it.default != null ? it.default : '', {type: 'number'});
      const v = actionEditor(sh, 'Sends', it.value, {value: true});
      readers.push(() => {
        const o = {min: parseFloat(lo.value), max: parseFloat(hi.value), value: v()};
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
        const v = actionEditor(sh, 'Sends', A.value, {value: true});
        return [ax, () => ({min: parseFloat(lo.value), max: parseFloat(hi.value), value: v()})];
      });
      readers.push(() => Object.fromEntries(axes.map(([ax, f]) => [ax, f()])));
    } else if (kind === 'pad') {
      const dirs = meta.pad_dirs.map((d) => [d, actionEditor(sh, d === 'hold' ? 'Hold (½ s)' : d === 'tap' ? 'Tap' : 'Swipe ' + d, it[d], {optional: true})]);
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
