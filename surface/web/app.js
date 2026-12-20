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
  if (!KEY) { showEmpty('Open the link from DS Monitor (Settings › iPad Surface › Copy iPad Link) once on this iPad.'); return; }
  if (es) es.close();
  es = new EventSource('events?k=' + encodeURIComponent(KEY));
  es.addEventListener('state', (ev) => {
    lastMsg = Date.now();
    S = JSON.parse(ev.data);
    $('dot').className = 'dot ' + (S.eclectic && !S.eclectic.connected && needsEclectic() ? 'half' : 'ok');
    render();
  });
  es.onmessage = () => { lastMsg = Date.now(); };
  es.onopen = () => { lastMsg = Date.now(); };
  es.onerror = () => { $('dot').className = 'dot'; };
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

function showEmpty(text) {
  $('grid').innerHTML = '';
  builtFor = '';
  const e = $('empty');
  e.textContent = text;
  e.hidden = false;
}

// ── rendering ──────────────────────────────────────────────────────────────────────────────
function render() {
  if (!S) return;
  const E = S.eclectic;
  const ctx = E && E.connected && /eclectic/i.test(S.front.app || '')
    ? [E.editor && {midi: 'MIDI editor', timeline: 'Timeline', score: 'Score', modular: 'Modular'}[E.editor],
       E.notes_selected ? E.notes_selected + ' notes' : E.audio_selected ? E.audio_selected + ' regions' : ''].filter(Boolean).join(' · ')
    : '';
  $('front').textContent = S.front.app + (S.front.title ? ' — ' + S.front.title : '') + (ctx ? '  ·  ' + ctx : '');
  $('pinMark').hidden = !S.pinned;
  if (editing) { $('pageName').textContent = 'Editing ' + (editing.src.name || editing.id); return; }
  $('pageName').textContent = S.page ? S.page.name : 'No page';
  if (!S.page) { showEmpty('No page for ' + (S.front.app || 'this app') + '. Tap Edit to make one.'); return; }
  $('empty').hidden = true;
  const key = JSON.stringify(S.page);
  if (key !== builtFor) { build(S.page.items, S.page.columns, false); builtFor = key; }
  update();
}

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
}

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
  if (it.color) { node.style.setProperty('--c', it.color); node.classList.add('tint'); }
}

function makeItem(it, columns, edit) {
  if (it.kind === 'section') {
    const sec = el('div', 'section', it.label);
    if (it.at) { sec.style.gridColumn = `${it.at[0]} / span ${it.span || columns}`; sec.style.gridRow = String(it.at[1]); }
    return sec;
  }
  if (it.kind === 'block') {
    const tall = {'eclectic.articulations': ' tall', 'eclectic.plugin': ' tall', 'eclectic.cc': ' tall3'}[it.block] || '';
    const b = el('div', 'block' + tall);
    b.dataset.block = it.block;
    if (edit) b.appendChild(el('div', 'muted', 'Eclectic: ' + it.block.split('.')[1]));
    return b;
  }
  const make = {button: mkButton, toggle: mkToggle, multi: mkMulti, fader: mkFader, knob: mkKnob, xy: mkXY, pad: mkPad}[it.kind];
  const node = make ? make(it, edit) : el('div', 'ctl', '?');
  place(node, it, columns);
  return node;
}

function labelled(node, it) {
  node.appendChild(el('div', 'lb', it.label || ''));
  return node;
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
  const n = labelled(el('div', 'ctl'), it);
  if (!edit) press(n, () => act({id: it.id}, n));
  return n;
}

function mkToggle(it, edit) {
  const n = labelled(el('div', 'ctl toggle'), it);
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
  if (it.label) n.appendChild(el('div', 'lb', it.label));
  const row = el('div', 'opts');
  const opts = (it.options || []).map((label, i) => {
    const o = el('div', 'opt', label);
    if (!edit) o.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      local[it.id] = i;
      show(i);
      act({id: it.id, index: i});
    });
    row.appendChild(o);
    return o;
  });
  const show = (idx) => opts.forEach((o, i) => o.classList.toggle('on', i === idx));
  n.appendChild(row);
  if (!edit) views[it.id] = {update: (v) => show(it.bind && v != null ? v : local[it.id])};
  return n;
}

function fmt(v, lo, hi) {
  if (v == null || !isFinite(v)) return '–';
  const span = hi - lo;
  return span >= 20 ? v.toFixed(1) : span >= 2 ? v.toFixed(2) : v.toFixed(3);
}
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function mkFader(it, edit) {
  const vertical = (it.rows || 1) > 1 && (it.rows || 1) >= (it.span || 1);
  const n = el('div', 'ctl fader ' + (vertical ? 'v' : 'h'));
  const track = el('div', 'track'), fill = el('div', 'fill');
  track.appendChild(fill);
  n.appendChild(track);
  labelled(n, it);
  const sub = n.appendChild(el('div', 'sub', '–'));
  const lo = it.min, hi = it.max;
  const show = (v) => {
    if (v == null) { fill.style[vertical ? 'height' : 'width'] = '0'; sub.textContent = '–'; return; }
    const f = (clamp(v, lo, hi) - lo) / (hi - lo) * 100;
    fill.style[vertical ? 'height' : 'width'] = f + '%';
    sub.textContent = fmt(v, lo, hi);
  };
  show(it.default != null ? it.default : null);
  if (edit) return n;
  const emit = it.onValue || ((v) => sendValue(it.id, {id: it.id, value: v}));
  n._show = (v) => { if (!dragging.has(it.id)) show(v); };
  if (!it.onValue) views[it.id] = {update: (v) => { if (!dragging.has(it.id)) show(it.bind ? v : local[it.id]); }};
  const at = (e) => {
    const r = n.getBoundingClientRect();
    const f = vertical ? 1 - (e.clientY - r.top) / r.height : (e.clientX - r.left) / r.width;
    return lo + clamp(f, 0, 1) * (hi - lo);
  };
  let lastTap = 0;
  n.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    n.setPointerCapture(e.pointerId);
    dragging.add(it.id);
    const now = Date.now();
    const v = (now - lastTap < 300 && it.default != null) ? it.default : at(e);
    lastTap = now;
    local[it.id] = v; show(v); emit(v);
  });
  n.addEventListener('pointermove', (e) => {
    if (!dragging.has(it.id)) return;
    const v = at(e);
    local[it.id] = v; show(v); emit(v);
  });
  const end = () => setTimeout(() => dragging.delete(it.id), 400);
  n.addEventListener('pointerup', end);
  n.addEventListener('pointercancel', end);
  return n;
}

function mkKnob(it, edit) {
  const n = el('div', 'ctl knob');
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 40 40');
  const ring = document.createElementNS(NS, 'path');
  const arc = document.createElementNS(NS, 'path');
  const arcPath = (f) => {
    const a0 = Math.PI * 0.75, a1 = a0 + Math.PI * 1.5 * f;
    const p = (a) => [20 + 16 * Math.cos(a), 20 + 16 * Math.sin(a)];
    const [x0, y0] = p(a0), [x1, y1] = p(a1);
    return `M${x0},${y0} A16,16 0 ${a1 - a0 > Math.PI ? 1 : 0} 1 ${x1},${y1}`;
  };
  ring.setAttribute('d', arcPath(1)); ring.setAttribute('stroke', '#2e323a');
  arc.setAttribute('stroke', 'var(--c, #e8a028)');
  for (const p of [ring, arc]) { p.setAttribute('fill', 'none'); p.setAttribute('stroke-width', '4'); p.setAttribute('stroke-linecap', 'round'); svg.appendChild(p); }
  n.appendChild(svg);
  labelled(n, it);
  const sub = n.appendChild(el('div', 'sub', '–'));
  const lo = it.min, hi = it.max;
  const show = (v) => {
    if (v == null) { arc.setAttribute('d', ''); sub.textContent = '–'; return; }
    const f = (clamp(v, lo, hi) - lo) / (hi - lo);
    arc.setAttribute('d', f > 0.001 ? arcPath(f) : '');
    sub.textContent = fmt(v, lo, hi);
  };
  show(it.default != null ? it.default : null);
  if (edit) return n;
  const emit = it.onValue || ((v) => sendValue(it.id, {id: it.id, value: v}));
  n._show = (v) => { if (!dragging.has(it.id)) show(v); };
  if (!it.onValue) views[it.id] = {update: (v) => { if (!dragging.has(it.id)) show(it.bind ? v : local[it.id]); }};
  let y0 = 0, v0 = 0, lastTap = 0;
  n.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    n.setPointerCapture(e.pointerId);
    dragging.add(it.id);
    const now = Date.now();
    if (now - lastTap < 300 && it.default != null) {
      local[it.id] = it.default; show(it.default); emit(it.default);
    }
    lastTap = now;
    y0 = e.clientY;
    const b = it.bind ? S.binds[it.id] : (it.current ? it.current() : null);
    v0 = local[it.id] != null && !it.current ? local[it.id] : (b != null ? b : (it.default != null ? it.default : lo));
  });
  n.addEventListener('pointermove', (e) => {
    if (!dragging.has(it.id)) return;
    const v = clamp(v0 + (y0 - e.clientY) / 220 * (hi - lo), lo, hi);
    if (v === local[it.id]) return;
    local[it.id] = v; show(v); emit(v);
  });
  const end = () => setTimeout(() => dragging.delete(it.id), 400);
  n.addEventListener('pointerup', end);
  n.addEventListener('pointercancel', end);
  return n;
}

function mkXY(it, edit) {
  const n = el('div', 'ctl xy');
  const ch = el('div', 'cross'), cv = el('div', 'cross'), puck = el('div', 'puck');
  ch.style.cssText = 'left:0;right:0;top:50%;height:1px';
  cv.style.cssText = 'top:0;bottom:0;left:50%;width:1px';
  n.append(ch, cv, puck);
  labelled(n, it);
  const sub = n.appendChild(el('div', 'sub', ''));
  const X = it.x || {min: 0, max: 1}, Y = it.y || {min: 0, max: 1};
  const show = (x, y) => {
    puck.style.left = ((x - X.min) / (X.max - X.min) * 100) + '%';
    puck.style.top = (100 - (y - Y.min) / (Y.max - Y.min) * 100) + '%';
    sub.textContent = fmt(x, X.min, X.max) + ' · ' + fmt(y, Y.min, Y.max);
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
  n.addEventListener('pointerdown', (e) => { e.preventDefault(); n.setPointerCapture(e.pointerId); on = true; go(e); });
  n.addEventListener('pointermove', (e) => { if (on) go(e); });
  n.addEventListener('pointerup', () => { on = false; });
  n.addEventListener('pointercancel', () => { on = false; });
  return n;
}

function mkPad(it, edit) {
  const n = labelled(el('div', 'ctl pad'), it);
  const arrows = el('div', 'arrows');
  for (const d of ['up', 'down', 'left', 'right']) if ((it.dirs || []).includes(d)) arrows.appendChild(el('span', d, d));
  n.appendChild(arrows);
  if (edit) return n;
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
    if ((it.dirs || []).includes(dir)) act({id: it.id, dir}, n);
  });
  n.addEventListener('pointercancel', () => { clearTimeout(timer); n.classList.remove('down'); });
  return n;
}

// ── live values and Eclectic blocks ────────────────────────────────────────────────────────
function update() {
  for (const id in views) views[id].update(S.binds ? S.binds[id] : undefined);
  document.querySelectorAll('.block').forEach((b) => fillBlock(b, b.dataset.block, S.eclectic));
}

function blkBtn(text, cls, on, fire) {
  const b = el('div', 'blk-btn ' + cls + (on ? ' on' : ''), text);
  b.addEventListener('pointerdown', (e) => { e.preventDefault(); fire(); });
  return b;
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
    case 'eclectic.track': return JSON.stringify([E.track, E.mute, E.solo, E.volume_db]);
    case 'eclectic.articulations': return JSON.stringify([t, E.articulations, E.articulation, E.notes_selected]);
    case 'eclectic.inserts': return JSON.stringify([t, E.instrument, E.inserts, E.plugin && E.plugin.handle]);
    case 'eclectic.plugin': return JSON.stringify([t, E.plugin && [E.plugin.handle, E.plugin.params.map((p) => [p.id, p.name])], E.learn, renaming]);
    case 'eclectic.cc': return JSON.stringify([t, E.cc.map((c) => [c.cc, c.name])]);
  }
  return block;
}

const GROUP_ORDER = ['Legato', 'Long', 'Short', 'Trem & Trill', 'FX'];
const GROUP_COLOR = {'Legato': '#4da3e5', 'Long': '#3fbf7f', 'Short': '#e8a028', 'Trem & Trill': '#b07cf0', 'FX': '#e5484d'};
let renaming = false;

function buildBlock(b, block, E) {
  if (!E || !E.connected) { b.appendChild(el('div', 'muted', 'Eclectic isn’t running')); return; }
  const t = E.track;
  if (block === 'eclectic.transport') {
    const tr = E.transport;
    b.appendChild(el('div', 'pos', tr.position || '–'));
    b.appendChild(blkBtn(tr.playing ? 'Stop' : 'Play', 'play', tr.playing, () => act({block, op: 'play'})));
    const st = el('div', 'chips');
    if (tr.recording) st.appendChild(el('div', 'chip', 'Recording'));
    if (tr.cycle) st.appendChild(el('div', 'chip', 'Cycle'));
    if (tr.tempo) st.appendChild(el('div', 'chip', Math.round(tr.tempo * 100) / 100 + ' bpm'));
    b.appendChild(st);
    return;
  }
  if (!t) { b.appendChild(el('div', 'muted', 'No track selected')); return; }
  if (block === 'eclectic.track') {
    const card = el('div', 'trk');
    if (t.color) card.style.setProperty('--c', t.color);
    card.appendChild(el('div', 'name', t.name));
    const extra = t.count > 1 ? ` · ${t.count} selected` : '';
    card.appendChild(el('div', 'meta', (E.volume_db != null ? E.volume_db.toFixed(1) + ' dB' : '') + extra));
    b.appendChild(card);
    b.appendChild(blkBtn('M', 'mute', E.mute, () => act({block, op: 'mute'})));
    b.appendChild(blkBtn('S', 'solo', E.solo, () => act({block, op: 'solo'})));
  } else if (block === 'eclectic.articulations') {
    if (!E.articulations.length) { b.appendChild(el('div', 'muted', 'No articulations on ' + t.name)); return; }
    if (E.notes_selected) b.appendChild(el('div', 'note-hint', `Applies to ${E.notes_selected} selected note${E.notes_selected > 1 ? 's' : ''}`));
    const wrap = el('div', 'art-groups');
    for (const g of GROUP_ORDER) {
      const items = E.articulations.map((a, i) => [a, i]).filter(([a]) => a.group === g);
      if (!items.length) continue;
      const col = el('div', 'art-group');
      col.style.setProperty('--c', GROUP_COLOR[g]);
      col.appendChild(el('div', 'art-head', g));
      for (const [a, i] of items) col.appendChild(blkBtn(a.name, 'art', i === E.articulation, () => act({block, op: 'set', name: a.name})));
      wrap.appendChild(col);
    }
    b.appendChild(wrap);
  } else if (block === 'eclectic.inserts') {
    const c = el('div', 'chips');
    const chip = (p, cls) => {
      const x = el('button', 'chip ' + cls + (E.plugin && E.plugin.handle === p.handle ? ' on' : ''), p.name);
      x.addEventListener('pointerdown', (e) => { e.preventDefault(); act({block: 'eclectic.plugin', op: 'focus', handle: p.handle}); });
      return x;
    };
    if (E.instrument) c.appendChild(chip(E.instrument, 'inst'));
    E.inserts.forEach((x) => c.appendChild(chip(x, '')));
    if (!E.instrument && !E.inserts.length) c.appendChild(el('div', 'muted', 'No plug-ins'));
    b.appendChild(c);
  } else if (block === 'eclectic.plugin') {
    return buildPlugin(b, E);
  } else if (block === 'eclectic.cc') {
    const row = el('div', 'cc-row');
    const shows = E.cc.map((c) => {
      const id = 'cc:' + c.cc;
      const f = mkFader({id, kind: 'fader', label: c.name, rows: 3, min: 0, max: 127,
        onValue: (v) => sendValue(id, {block, op: 'set', cc: c.cc, value: v / 127})}, false);
      f.appendChild(el('div', 'cc-num', 'CC' + c.cc));
      row.appendChild(f);
      return [c.cc, f];
    });
    b.appendChild(row);
    return (E2) => {
      for (const [cc, f] of shows) {
        const c = E2.cc.find((x) => x.cc === cc);
        if (c && c.value != null) f._show(Math.round(c.value * 127));
      }
    };
  }
}

function buildPlugin(b, E) {
  const head = el('div', 'plug-head');
  const p = E.plugin;
  head.appendChild(el('div', 'plug-name', p ? p.name : 'Plug-in controls'));
  head.appendChild(blkBtn(E.learn ? 'Learning…' : 'Learn', 'learn', E.learn, () => act({block: 'eclectic.plugin', op: 'learn', on: !E.learn})));
  if (p && p.params.length) head.appendChild(blkBtn(renaming ? 'Done' : 'Names', '', renaming, () => { renaming = !renaming; update(); }));
  b.appendChild(head);
  if (!p) {
    b.appendChild(el('div', 'muted', E.learn
      ? 'Move a control in a plug-in window of the selected track: it appears here.'
      : 'Open a plug-in window or tap a plug-in above. Learn, then move its controls, to put them here.'));
    return;
  }
  if (!p.params.length) {
    b.appendChild(el('div', 'muted', E.learn ? `Move controls in ${p.name}: each one appears here.` : `Nothing learned for ${p.name} yet: tap Learn, then move its controls.`));
    return;
  }
  const row = el('div', 'plug-row');
  const shows = [];
  for (const q of p.params) {
    if (renaming) {
      const x = el('div', 'ctl');
      x.appendChild(el('div', 'lb', q.name));
      x.appendChild(el('div', 'sub', 'tap to rename'));
      x.addEventListener('click', () => {
        const name = prompt(`Name for ${q.name} (empty: remove it)`, q.name);
        if (name === null) return;
        act(name.trim() ? {block: 'eclectic.plugin', op: 'rename', id: q.id, name: name.trim()} : {block: 'eclectic.plugin', op: 'remove', id: q.id});
      });
      row.appendChild(x);
      continue;
    }
    const id = `plugin:${p.handle}:${q.id}`;
    const k = mkKnob({id, kind: 'knob', label: q.name, min: 0, max: 1,
      current: () => { const cur = S.eclectic.plugin && S.eclectic.plugin.params.find((x) => x.id === q.id); return cur ? cur.value : null; },
      onValue: (v) => sendValue(id, {block: 'eclectic.plugin', op: 'set', id: q.id, value: v})}, false);
    row.appendChild(k);
    shows.push([q.id, k]);
  }
  b.appendChild(row);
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
  const add = (label, id, on) => {
    const b = el('button', 'pg' + (on ? ' on' : ''), label);
    b.addEventListener('click', () => { post('pin', {page: id}).catch((e) => toast(e.message, true)); closeSheet(); });
    sh.appendChild(b);
  };
  add('Follow the front window', null, !S.pinned);
  S.pages.forEach((p) => add(p.name, p.id, S.pinned === p.id));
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
function field(sh, label, value, opts = {}) {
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
    if ('block' in it) return {kind: 'block', block: it.block, span: it.span};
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
    readers.push(() => ({section: lab.value}));
  } else if (kind === 'block') {
    const blk = field(sh, 'Eclectic block', it.block, {choices: meta.blocks, hint: 'Live content for the selected Eclectic track.'});
    readers.push(() => ({block: blk.value}));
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
    ['◀ Earlier', () => tryCommit(() => { if (i > 0) { const a = editing.src.items; [a[i - 1], a[i]] = [a[i], a[i - 1]]; openItem(i - 1); } })],
    ['Later ▶', () => tryCommit(() => { const a = editing.src.items; if (i < a.length - 1) { [a[i + 1], a[i]] = [a[i], a[i + 1]]; openItem(i + 1); } })],
    ['Duplicate', () => tryCommit(() => { editing.src.items.splice(i + 1, 0, clone(editing.src.items[i])); openItem(i + 1); })],
    ['Delete', () => { editing.src.items.splice(i, 1); openPage(); }, 'danger'],
  ]);
  sh.appendChild(err);
}

connect();
