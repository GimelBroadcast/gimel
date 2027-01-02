'use strict';
/* GIMEL web panel. No libraries: a handful of functions and the DOM.
   Any text that comes from outside (song titles, paths) goes in through
   textContent, never as HTML. */

// ---------------------------------------------------------------- language
/* The texts are in English and are the key of their translation (gimel/language.py):
   T() gives the one in the program's language, F() also fills in the %s and %d, and N_() only
   marks those of the constants, which are translated when drawn. In the HTML, whatever has
   data-t is translated on load. */

let TEXTS = {}, LANGUAGE = 'is';
const T = s => TEXTS[s] || s;
const N_ = s => s;
function F(s, ...values) {
  let i = 0;
  return T(s).replace(/%[sdg]/g, () => values[i++]);
}
async function loadTexts() {
  try {
    const r = await (await fetch('/api/texts')).json();
    TEXTS = r.texts || {};
    LANGUAGE = r.language || 'is';
  } catch (e) { /* no table: in English */ }
  document.documentElement.lang = LANGUAGE;
  for (const el of document.querySelectorAll('[data-t]')) el.textContent = T(el.textContent.trim());
}

const NAMES = {song: N_('Song'), jingle: N_('Jingle'), time_signal: N_('Signal'), event: N_('Event'),
                 spot: N_('Spot'), filler: N_('Filler'), ad_jingle: N_('Jingle'),
                 silence: N_('Silence'), cue: N_('CUE'), network: N_('Network'),
                 program: N_('Programme')};
const $ = (s, r) => (r || document).querySelector(s);
const pad = n => String(n).padStart(2, '0');

function h(tag, attrs, ...hijos) {
  const e = document.createElement(tag);
  let value;
  for (const k in (attrs || {})) {
    const v = attrs[k];
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'value') value = v;
    else if (k === 'checked') e.checked = true;
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const x of hijos.flat(Infinity)) {
    if (x === null || x === undefined || x === false) continue;
    e.append(x.nodeType ? x : document.createTextNode(String(x)));
  }
  if (value !== undefined) e.value = value;      // after the children: a <select> needs its <option>s
  return e;
}

// ---------------------------------------------------------------- server

async function api(path, body) {
  const op = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Gimel': '1'},
    body: JSON.stringify(body)};
  let r = await fetch(path, op);
  if (r.status === 401) {
    await requestKey();
    r = await fetch(path, op);
  }
  if (!r.ok && r.status !== 400) throw new Error((await r.text()) || ('HTTP ' + r.status));
  return r.json();
}

let askingKey = null;
function requestKey() {
  if (askingKey) return askingKey;
  askingKey = new Promise(resolver => {
    const user = h('input', {type: 'text', placeholder: T('User (empty if there is only a password)'), autocomplete: 'username',
      style: 'margin-bottom:10px'});
    const field = h('input', {type: 'password', placeholder: T('Password')});
    const error = h('span', {class: 'summary bad'});
    const login = async () => {
      const r = await fetch('/api/login', {method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Gimel': '1'},
        body: JSON.stringify({user: user.value.trim(), key: field.value})});
      if (r.ok) { veil.remove(); askingKey = null; resolver(); return; }
      let text = '';
      try { text = (await r.json()).message; } catch (e) { /* not JSON */ }
      error.textContent = text || T('Wrong password');
      field.select();
    };
    field.addEventListener('keydown', e => { if (e.key === 'Enter') login(); });
    const veil = h('div', {class: 'veil'}, h('div', {class: 'main_window', style: 'width:360px'},
      h('header', null, 'GIMEL'),
      h('div', {class: 'body', style: 'min-height:0;padding:16px'}, user, field, error),
      h('footer', null, h('button', {class: 'button green', onclick: login}, T('Log in')))));
    document.body.append(veil);
    field.focus();
  });
  return askingKey;
}

function warn(text, ms) {
  if (!text) return;
  const a = h('div', {class: 'notice-floating'}, text);
  document.body.append(a);
  setTimeout(() => a.remove(), ms || 5000);
}

// ---------------------------------------------------------------- times

let TZ = 0;            // seconds to add to UTC to get the station's time
let OFFSET = 0;       // ms between the station's clock and this browser's
const now = () => (Date.now() + OFFSET) / 1000;
const DAYS_LONG = [N_('Sunday'), N_('Monday'), N_('Tuesday'), N_('Wednesday'), N_('Thursday'), N_('Friday'),
                     N_('Saturday')];
const MONTHS = [N_('January'), N_('February'), N_('March'), N_('April'), N_('May'), N_('June'), N_('July'),
               N_('August'), N_('September'), N_('October'), N_('November'), N_('December')];

function hour(t) {
  const d = new Date((t + TZ) * 1000);
  return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds());
}
function date(t) {
  const d = new Date((t + TZ) * 1000);
  return T('%(day)s, %(month)s %(n)d').replace('%(day)s', T(DAYS_LONG[d.getUTCDay()]))
    .replace('%(n)d', d.getUTCDate()).replace('%(month)s', T(MONTHS[d.getUTCMonth()]));
}
function mmss(s) {
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60);
  return m >= 60 ? Math.floor(m / 60) + ':' + pad(m % 60) + ':' + pad(s % 60) : m + ':' + pad(s % 60);
}
function duration(s) {
  if (!s) return '';
  return s < 10 ? s.toFixed(1).replace('.', T('.')) + ' s' : mmss(s);
}
function length(s) {
  const hours = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return hours ? F('%d h %d min', hours, m) : F('%d min', m);
}

const STATES_ICECAST = {on_air: N_('streaming'), connecting: N_('connecting…'), error: N_('no connection'),
                         stopped: N_('stopped')};
function textIcecast(streams, lengthText) {
  return streams.map(f => {
    let t = f.name + ': ' + T(STATES_ICECAST[f.state] || f.state);
    if (f.state === 'on_air') t += ' (' + mmss(f.seconds) + ')';
    else if (f.detail) t += ' — ' + f.detail;
    if (lengthText) {
      t += '   ·   ' + f.target;
      if (f.lost) t += '   ·   ' + F('%d blocks lost to network congestion', f.lost);
    }
    return t;
  }).join(lengthText ? '\n' : '   |   ');
}

// ---------------------------------------------------------------- broadcast

let E = null;          // latest state received
let signatureRundown = '';

async function refresh() {
  try {
    const e = await api('/api/state');
    TZ = e.tz || 0;
    OFFSET = e.clock * 1000 - Date.now();
    E = e;
    if (e.language && e.language !== LANGUAGE && !dirty()) { location.reload(); return; }   // the language has been changed
    paintState();
  } catch (err) {
    $('#air').textContent = T('NO CONNECTION');
    $('#air').className = 'air';
  }
}

function paintState() {
  const e = E;
  $('#station').textContent = e.station || '';
  document.title = (e.station || 'GIMEL') + (e.on_air ? ' · ' + T('on air') : '');
  const air = $('#air');
  air.textContent = e.on_air ? T('ON AIR') : T('OFF AIR');
  air.className = 'air' + (e.on_air ? ' on' : '');
  const b = $('#b-go_live');
  b.textContent = e.on_air ? '■ ' + T('Stop') : '▶ ' + T('Go on air');
  b.className = 'button ' + (e.on_air ? 'red' : 'green');
  $('#b-skip').disabled = !e.on_air;
  $('#b-skip').textContent = e.mode && e.mode !== 'auto' ? '▶ ' + T('Next') : '» ' + T('Skip song');
  $('#b-skip').className = 'button' + (e.waiting ? ' green' : '');
  const hold = $('#b-hold');
  hold.hidden = !(e.on_air && e.mode === 'assist' && !e.waiting);
  hold.textContent = e.stop_after ? T('It will stop after this one') : T('Stop after this one');
  hold.className = 'button' + (e.stop_after ? ' green' : '');
  $('#b-redo').disabled = !e.on_air;
  $('#b-intro').disabled = !e.on_air;
  const alarms = [];
  if ((e.aux || []).some(x => x.emergency)) alarms.push(T('EMERGENCY LIST ON AIR: the main broadcast is silent.'));
  (e.alerts || []).forEach(x => alarms.push(x.text));
  if (e.backup && e.backup.takeover) alarms.push(T('THIS IS THE BACKUP AND IT IS ON AIR'));
  $('#alarm').hidden = !alarms.length;
  $('#alarm').textContent = alarms.join('   ·   ');
  $('#s-aux').textContent = (e.aux || []).map(x => x.name + ': ' + x.title + (x.left_ ? '  -' + mmss(x.left_) : '')).join('   ·   ');
  const res = $('#backup-state');
  if (res) res.textContent = e.backup && e.backup.active ? T('Now: ') + e.backup.text : '';
  const net = $('#network-state');
  if (net) {
    const one = (x, name, good) => x ? [T(name) + (x.connected ? good : x.error || T('connecting…'))] : [];
    net.textContent = [...one(e.network.server, N_('CUE Server: '), F('connected, %d local stations', ((e.network.server || {}).stations || []).length)),
                       ...one(e.network.direct, N_('Direct link to Nexus: '), T('open'))].join('\n');
  }
  const err = $('#error');
  err.hidden = !e.error;
  err.textContent = e.error || '';

  const a = e.current;
  $('#s-kind').textContent = a ? T(NAMES[a.kind] || a.kind) : '—';
  $('#s-kind').className = 'chip t-' + (a ? a.kind : 'silence');
  $('#s-title').textContent = a ? a.title : (e.on_air ? '…' : T('Off air'));
  $('#s-artist').textContent = a ? (a.artist || '') : (e.on_air ? '' : T('The schedule below is what would air if you started now'));
  $('#s-over').textContent = e.waiting ? T('WAITING: press Next for the next song') : e.jingle ? '♪ ' + T('on top: ') + e.jingle.title : '';

  $('#a-slot').textContent = e.slot ? T('Programming: ') + e.slot : '';
  const ice = textIcecast(e.icecast || [], false);
  $('#output').textContent = T('Output: ') + (e.output || []).filter(Boolean).map(T).join(' · ').replace('Windows ', '') +
    (ice ? '   ·   Icecast → ' + ice : '');
  const iceState = $('#ice-state');
  if (iceState) iceState.textContent = textIcecast(e.icecast || [], true) || T('The streams connect when you go on air.');
  $('#analysis').textContent = e.analyzing ? F('Analysing the library: %d left', e.analyzing) : '';
  const lim = $('#lim');
  lim.textContent = e.limiting ? T('LIMITER ACTIVE') : T('limiter');
  lim.className = 'lim' + (e.limiting ? ' on' : '');
  const db = v => Math.max(0, Math.min(100, (20 * Math.log10(Math.max(v, 1e-5)) + 48) / 48 * 100));
  $('#vu-l').style.width = db((e.vu || [0, 0])[0]) + '%';
  $('#vu-r').style.width = db((e.vu || [0, 0])[1]) + '%';

  const av = $('#notices');
  av.replaceChildren(...(e.notices || []).slice(-6).reverse().map(x => h('li', null, hour(x.t) + '  ' + x.text)));
  if (e.output_notice) av.prepend(h('li', null, e.output_notice));

  $('#s-pending').textContent = (e.requests || []).length ? T('Waiting for a place: ') + e.requests.join(', ') : '';
  const rows = e.rundown || [];
  const signature = JSON.stringify(rows.map(f => [Math.round(f.t), f.kind, f.title, f.state, f.remark, Math.round(f.dur)]));
  if (signature !== signatureRundown) {
    signatureRundown = signature;
    $('#rundown').replaceChildren(...rows.map(f => h('tr', {class: f.state === 'air' ? 'air' : (f.state === 'end' ? 'end' : '')},
      h('td', {class: 'hour mono'}, hour(f.t)),
      h('td', null, h('span', {class: 'chip t-' + f.kind}, T(NAMES[f.kind] || f.kind))),
      h('td', null, f.title, f.artist ? h('span', {class: 'sub'}, '  —  ' + f.artist) : null),
      h('td', {class: 'dur mono'}, duration(f.dur)),
      h('td', {class: 'remark'}, f.remark || ''),
      h('td', {style: 'white-space:nowrap'}, f.edit ? [['▲', {action: 'move', step: -1}], ['▼', {action: 'move', step: 1}], ['✕', {action: 'remove'}]].map(([x, o]) =>
        h('button', {class: 'button small', onclick: () => editRundown({...o, path: f.path})}, x)) : null))));
    $('#rundown-vacia').hidden = rows.length > 0;
  }
  $('#p-title').textContent = (e.on_air ? T('This hour\'s schedule') : T('Planned rotation (off air)')) +
    (e.h0 ? '  ·  ' + hour(e.h0).slice(0, 5) + ' – ' + hour(e.h0 + 3600).slice(0, 5) : '');
  tic();
}

function tic() {
  const t = now();
  $('#clock').textContent = hour(t);
  $('#date').textContent = date(t);
  if (!E) return;
  const a = E.current;
  if (a && E.on_air && a.dur > 0) {
    const va = Math.max(0, t - a.t);
    $('#s-bar').style.width = Math.min(100, 100 * va / a.dur) + '%';
    $('#s-va').textContent = mmss(Math.min(va, a.dur));
    $('#s-left_').textContent = '-' + mmss(a.dur - va);
    $('#s-intro').textContent = a.intro > va ? F('INTRO %s', mmss(a.intro - va)) : '';
  } else {
    $('#s-bar').style.width = '0';
    $('#s-va').textContent = '';
    $('#s-left_').textContent = '';
    $('#s-intro').textContent = '';
  }
  const an = E.anchor;
  if (an && E.on_air) {
    $('#a-name').textContent = T('Time to: ') + (an.category === 'time_signal' ? T('the time signal') : (an.name || T('the next block')));
    $('#a-count').textContent = mmss(an.t - t);
  } else {
    $('#a-name').textContent = T('Time to the top of the hour');
    $('#a-count').textContent = mmss(3600 - ((t + TZ) % 3600));
  }
}

$('#b-go_live').addEventListener('click', async () => {
  const r = await api('/api/broadcast', {action: E && E.on_air ? 'stop' : 'start_up'});
  if (r.message) warn(r.message, 8000);
  refresh();
});

// --- the rundown, by hand
async function editRundown(o) {
  const r = await api('/api/rundown', o);
  if (r.message) alert(r.message);
  setTimeout(refresh, 300);
  return r.ok;
}

function putIn() {
  const body = h('div', {class: 'body'});
  const says = h('span', {class: 'sub', style: 'margin-right:auto'}, T('The rest of the hour is worked out again.'));
  const send = async (path, where, title) => { if (await editRundown({action: 'request', path, where})) says.textContent = F('In the rundown: %s', title); };
  let turn = 0;
  const look = async () => {
    const n = ++turn;
    const r = await api('/api/search?text=' + encodeURIComponent(text.value));
    if (n !== turn) return;
    body.replaceChildren(...(r.length ? r.map(x => h('div', {class: 'input', style: 'display:flex;gap:8px;align-items:center'},
      h('span', {style: 'flex:1'}, x.title, x.artist ? h('span', {class: 'sub'}, '  —  ' + x.artist) : null, x.dur ? h('span', {class: 'sub'}, '   ' + mmss(x.dur)) : null),
      h('button', {class: 'button small green', onclick: () => send(x.path, 'next', x.title)}, T('Next')),
      h('button', {class: 'button small', onclick: () => send(x.path, 'queue', x.title)}, T('Queue')))) : [h('div', {class: 'empty'}, T('Nothing found'))]));
  };
  const text = h('input', {type: 'text', placeholder: T('Title or artist'), oninput: look, style: 'width:100%'});
  const veil = h('div', {class: 'veil'}, h('div', {class: 'main_window'}, h('header', null, text), body,
    h('footer', null, says,
      h('button', {class: 'button', onclick: async () => { const f = await explore('file', ''); if (f) send(f, 'next', f.split(/[\\/]/).pop()); }}, T('An audio from the disk…')),
      h('button', {class: 'button', onclick: () => veil.remove()}, T('Close')))));
  document.body.append(veil);
  text.focus();
  look();
}
$('#b-put').addEventListener('click', putIn);
$('#b-hold').addEventListener('click', () => api('/api/broadcast', {action: 'hold'}));
$('#b-skip').addEventListener('click', () => api('/api/broadcast', {action: 'skip'}));
$('#b-redo').addEventListener('click', () => api('/api/broadcast', {action: 'replan'}));
$('#b-intro').addEventListener('click', async () => {
  const r = await api('/api/intro', {});
  warn(r.message, r.ok ? 4000 : 8000);
});

// ---------------------------------------------------------------- configuration

let CLOCKS = [], CFG = null, SAVED = '', ESQ = null, OUTPUTS = [], INPUTS = [], NEW = {}, TEMPLATES = {}, DAYS = [];
const dirty = () => CFG && JSON.stringify(CFG) !== SAVED;

function mark() {
  $('#save').classList.toggle('pending', dirty());
}

async function loadConfig() {
  const r = await api('/api/config');
  CFG = r.config; ESQ = r.schema; OUTPUTS = r.outputs; INPUTS = r.inputs || []; NEW = r.new;
  TEMPLATES = r.templates_cue; DAYS = r.days; CLOCKS = r.clocks || [];
  SAVED = JSON.stringify(CFG);
  mark();
}

$('#save').addEventListener('click', async () => {
  if (!CFG) return;
  const r = await api('/api/config', CFG);
  if (!r.ok) { warn(F('Could not save: %s', r.message), 8000); return; }
  await loadConfig();
  paintPage();
  warn(r.message || T('Configuration saved and applied.'));
});
window.addEventListener('beforeunload', e => { if (dirty()) { e.preventDefault(); e.returnValue = ''; } });

// --- one schema field, bound to obj[c.key]
function control(c, obj, repaint) {
  const set = (v, redraws) => { obj[c.key] = v; mark(); if (redraws) repaint(); };
  const v = obj[c.key];
  switch (c.kind) {
    case 'bool':
      return h('input', {type: 'checkbox', class: 'switch', checked: !!v,
                         onchange: e => set(e.target.checked, true)});
    case 'whole':
    case 'decimal': {
      const whole = c.kind === 'whole';
      const inp = h('input', {type: 'number', min: c.min, max: c.max, step: whole ? 1 : (c.step || 0.1), value: v,
        onchange: e => {
          let n = parseFloat(e.target.value);
          if (isNaN(n)) n = 0;
          if (c.min !== undefined) n = Math.max(c.min, n);
          if (c.max !== undefined) n = Math.min(c.max, n);
          if (whole) n = Math.round(n);
          e.target.value = n;
          set(n, false);
        }});
      return [inp, c.suffix ? h('span', {class: 'sub'}, c.suffix) : null];
    }
    case 'option':
      return h('select', {value: String(v), onchange: e => {
        const o = c.options.find(x => String(x[0]) === e.target.value);
        set(o ? o[0] : e.target.value, true);
      }}, c.options.map(o => h('option', {value: String(o[0])}, o[1])));
    case 'stations': {
      const inp = h('input', {type: 'text', value: v, placeholder: 'ALL', oninput: e => set(e.target.value, false)});
      const list = () => inp.value.split(/[,;]/).map(x => x.trim()).filter(Boolean);
      const names = ((((E || {}).network || {}).server || {}).stations || []);
      return [inp, ...names.map(n => h('button', {class: 'button small', onclick: () => {
        const now = list().filter(x => x.toUpperCase() !== 'ALL'), on = now.some(x => x.toUpperCase() === n.toUpperCase());
        inp.value = (on ? now.filter(x => x.toUpperCase() !== n.toUpperCase()) : [...now, n]).join(', ');
        set(inp.value, false);
      }}, '± ' + n))];
    }
    case 'clock':
      return h('select', {value: v, onchange: e => set(e.target.value, false)},
        h('option', {value: ''}, '—'), [...new Set([...CLOCKS, ...(v ? [v] : [])])].map(x => h('option', {value: x}, x)));
    case 'hour':
      return h('select', {value: String(v), onchange: e => set(parseInt(e.target.value, 10), false)},
        Array.from({length: 24}, (_, i) => h('option', {value: String(i)}, pad(i) + ':00')));
    case 'end_hour':
      return h('select', {value: String(v), onchange: e => set(parseInt(e.target.value, 10), false)},
        Array.from({length: 24}, (_, i) => h('option', {value: String(i + 1)}, pad(i + 1) + ':00')));
    case 'days':
      return h('div', {class: 'days'}, DAYS.map((d, i) => h('button', {class: v[i] ? 'on' : '', onclick: e => {
        v[i] = !v[i]; e.target.className = v[i] ? 'on' : ''; mark();
      }}, d)));
    case 'paragraph':
      return h('textarea', {value: v, oninput: e => set(e.target.value, false)});
    case 'key':
      return h('input', {type: 'password', value: v, autocomplete: 'new-password', oninput: e => set(e.target.value, false)});
    case 'source':
      return controlSource(c.mode || 'any', () => obj[c.key], x => set(x, false));
    case 'output': {
      const api_ = obj.api;
      const sel = h('select', {value: v, onchange: e => set(e.target.value, false)},
        h('option', {value: ''}, T('System default')),
        OUTPUTS.filter(s => s.api === api_).map(s => h('option', {value: s.name}, s.name + (s.default ? '  ' + T('(default)') : ''))),
        v && !OUTPUTS.some(s => s.api === api_ && s.name === v) ? h('option', {value: v}, v + '  ' + T('(not available)')) : null);
      return [sel, h('button', {class: 'button small', onclick: async () => {
        OUTPUTS = (await api('/api/outputs?refresh=1')).outputs; repaint();
      }}, T('Refresh'))];
    }
    case 'input': {
      // the inputs of every API; the value is "API|name"
      const values = INPUTS.map(x => x.api + '|' + x.name);
      return h('select', {value: v, onchange: e => set(e.target.value, false)},
        h('option', {value: ''}, T('System default')),
        INPUTS.map((x, i) => h('option', {value: values[i]}, x.api.replace('Windows ', '') + '  ·  ' + x.name)),
        v && !values.includes(v) ? h('option', {value: v}, v.replace('|', '  ·  ') + '  ' + T('(not available)')) : null);
    }
    default:
      return h('input', {type: 'text', value: v, oninput: e => set(e.target.value, false)});
  }
}

// --- path field with a browser and a summary of what is inside
function controlSource(mode, read, set) {
  const summary = h('div', {class: 'summary'});
  const inp = h('input', {type: 'text', value: read(), spellcheck: 'false'});
  let wait = null;
  const look = async () => {
    const path = inp.value.trim();
    summary.className = 'summary';
    if (!path || mode === 'save') { summary.textContent = ''; return; }
    try {
      const r = await api('/api/source?path=' + encodeURIComponent(path));
      if (!r.exists) { summary.textContent = T('Does not exist'); summary.className = 'summary bad'; }
      else if (mode === 'file') {     // a single file: only failures are reported
        summary.textContent = r.errors ? T('Cannot be read') : '';
        summary.className = 'summary bad';
      }
      else if (r.reading) { summary.textContent = T('Reading…'); clearTimeout(wait); wait = setTimeout(look, 1500); }
      else {
        summary.textContent = (r.files === 1 ? F('%d audio', r.files) : F('%d audios', r.files)) +
          (r.analyzed ? ' · ' + length(r.seconds) : '') +
          (r.analyzed < r.files - r.errors ? ' · ' + F('analysing (%d of %d)', r.analyzed, r.files) : '') +
          (r.errors ? ' · ' + F('%d unreadable', r.errors) : '');
        if (r.analyzed < r.files - r.errors) { clearTimeout(wait); wait = setTimeout(look, 3000); }
      }
    } catch (e) { summary.textContent = ''; }
  };
  inp.addEventListener('change', () => { set(inp.value.trim()); look(); });
  const box = h('div', {class: 'path'}, inp,
    mode === 'save' ? null : h('button', {class: 'button small', onclick: async () => {
      const r = await explore(mode, inp.value.trim());
      if (r !== null) { inp.value = r; set(r); look(); }
    }}, T('Browse…')),
    h('button', {class: 'button small', title: T('Remove'), onclick: () => { inp.value = ''; set(''); look(); }}, '✕'));
  look();
  return [box, summary];
}

function form(fields, obj, repaint, skip_) {
  const f = h('div', {class: 'form'});
  for (const c of fields) {
    if (skip_ && skip_(c)) continue;
    if (c.show_if && !c.show_if[1].includes(obj[c.show_if[0]])) continue;
    if (c.kind === 'title') { f.append(h('h3', null, c.label)); continue; }   // the schema arrives already translated
    f.append(h('div', {class: 'field'},
      h('label', null, c.label),
      h('div', {class: 'value'}, control(c, obj, repaint)),
      c.help ? h('div', {class: 'help'}, c.help) : null));
  }
  return f;
}

// --- folder browser of the station's computer
function explore(mode, initial) {
  return new Promise(resolver => {
    const body = h('div', {class: 'body'});
    const where = h('span', {class: 'sub mono', style: 'margin-right:auto;font-size:12px'});
    let current = '';
    const close = v => { veil.remove(); resolver(v); };
    const go = async path => {
      const r = await api('/api/browse?path=' + encodeURIComponent(path) + (mode === 'text' ? '&show_all=1' : ''));
      current = r.path;
      where.textContent = r.path || T('This computer');
      choose.disabled = !r.path || mode === 'file' || mode === 'text';
      const rows = [];
      // no colour emoji: some browser engines do not get on with them
      if (r.parent !== null && r.parent !== undefined) rows.push(h('div', {class: 'input', onclick: () => go(r.parent)}, '↑  ' + T('up')));
      for (const c of r.folders) rows.push(h('div', {class: 'input', onclick: () => go(c)}, '▸  ' + (r.path ? c.split(/[\\/]/).pop() : c)));
      for (const f of r.files) {
        const entries = /\.(m3u8?|pls)$/i.test(f);
        if (mode === 'file' && entries) continue;
        rows.push(h('div', {class: 'input file', onclick: () => close(f)}, (entries ? '≡  ' : (mode === 'text' ? '·  ' : '♪  ')) + f.split(/[\\/]/).pop()));
      }
      if (r.error) rows.push(h('div', {class: 'empty'}, r.error));
      body.replaceChildren(...rows);
    };
    const choose = h('button', {class: 'button green', onclick: () => close(current)}, T('Choose this folder'));
    const veil = h('div', {class: 'veil'}, h('div', {class: 'main_window'},
      h('header', null, mode === 'text' ? T('Choose a file') : mode === 'file' ? T('Choose an audio') : T('Choose a folder, a playlist or an audio')),
      body,
      h('footer', null, where, h('button', {class: 'button', onclick: () => close(null)}, T('Cancel')), choose)));
    document.body.append(veil);
    const parent = initial ? (/\.[a-z0-9]{2,4}$/i.test(initial) ? initial.replace(/[\\/][^\\/]*$/, '') : initial) : '';
    go(parent).catch(() => go(''));
  });
}

// --- list on the left, form on the right
const selection = {};
function playlistDetail(sec, op) {
  const paint = () => {
    const items = op.items();
    const fixed = op.fixed ? op.fixed() : null;
    const total = items.length + (fixed ? 1 : 0);
    let i = Math.min(selection[op.id] || 0, Math.max(0, total - 1));
    selection[op.id] = i;
    const isFixed = fixed && i === 0;
    const k = fixed ? i - 1 : i;
    const obj = isFixed ? fixed.obj : items[k];
    const inputs = [];
    if (fixed) inputs.push(h('li', {class: i === 0 ? 'sel' : '', onclick: () => { selection[op.id] = 0; paint(); }}, fixed.name, h('span', {class: 'sub'}, T('the rest'))));
    items.forEach((it, n) => {
      const idx = fixed ? n + 1 : n;
      inputs.push(h('li', {class: (idx === i ? 'sel ' : '') + (op.active(it) ? '' : 'off'),
        onclick: () => { selection[op.id] = idx; paint(); }}, it.name || T('(no name)'), h('span', {class: 'sub'}, op.sub(it))));
    });
    const move = d => {
      const j = k + d;
      if (j < 0 || j >= items.length) return;
      [items[k], items[j]] = [items[j], items[k]];
      selection[op.id] = i + d; mark(); paint();
    };
    const left = h('div', {class: 'card'},
      h('h2', null, T(op.title)),
      h('ul', {class: 'entries'}, inputs),
      h('div', {class: 'actions'},
        h('button', {class: 'button small', onclick: () => {
          items.push(JSON.parse(JSON.stringify(op.new()))); selection[op.id] = total; mark(); paint();
        }}, '+ ' + T('Add')),
        h('button', {class: 'button small', disabled: isFixed || !obj, onclick: () => {
          const clone = JSON.parse(JSON.stringify(obj)); clone.name = (clone.name || '') + ' ' + T('(copy)');
          items.splice(k + 1, 0, clone); selection[op.id] = i + 1; mark(); paint();
        }}, T('Duplicate')),
        h('button', {class: 'button small', disabled: isFixed || !obj, onclick: () => move(-1)}, '▲'),
        h('button', {class: 'button small', disabled: isFixed || !obj, onclick: () => move(1)}, '▼'),
        h('button', {class: 'button small', disabled: isFixed || !obj, onclick: () => {
          if (!confirm(F('Delete “%s”?', obj.name || ''))) return;
          items.splice(k, 1); mark(); paint();
        }}, T('Delete'))),
      op.remark ? h('p', {class: 'info'}, T(op.remark)) : null);
    const right = h('div', {class: 'card'},
      obj ? [op.before ? op.before(obj, paint) : null,
             form(op.schema, obj, paint, isFixed ? (c => c.slot_only) : null),
             op.after ? op.after(obj, paint) : null]
          : h('div', {class: 'empty'}, T(op.empty || N_('Nothing here yet. Press “Add”.'))));
    sec.replaceChildren(h('div', {class: 'two'}, left, right));
  };
  paint();
}

const schedule = x => pad(x.begin) + '–' + pad(x.until);
const GENERAL = N_('General programming');   // the factory name of the general programming
const SYSTEM = N_('System');                // the kind of the log lines that are not audio

// ---------------------------------------------------------------- pages

const PAGES = {
  slots(sec) {
    const bottom = h('div');
    sec.replaceChildren(boxRundown(), bottom);
    playlistDetail(bottom, {
      id: 'slots', title: N_('Programming'), schema: ESQ.slot,
      items: () => CFG.slots,
      fixed: () => ({obj: CFG.general, name: !CFG.general.name || CFG.general.name === GENERAL ? T(GENERAL) : CFG.general.name}),
      active: f => f.active, sub: schedule, new: () => NEW.slot,
      remark: N_('Each hour is built with the first time slot in the list that covers it; if none does, with the general programming. The order matters: use ▲ and ▼.')});
  },
  ads(sec) {
    playlistDetail(sec, {
      id: 'ads', title: N_('Blocks'), schema: ESQ.block,
      items: () => CFG.ads, active: b => b.active, new: () => NEW.block,
      sub: b => 'min ' + pad(b.minute) + ' · ' + schedule(b),
      before: b => h('div', {class: 'schema-block'},
        h('div', {class: 't-song'}, T('music'), h('small', null, F('fades %g s', CFG.signals.fade))),
        b.silence_before > 0 ? h('div', {class: 't-silence'}, F('silence %g s', b.silence_before), h('small', null, b.cue ? F('CUE at %g s', b.cue_after) : '')) : null,
        b.jingle ? h('div', {class: 't-ad_jingle'}, T('jingle'), h('small', null, T('intro'))) : null,
        h('div', {class: b.content === 'filler' ? 't-filler' : 't-spot'}, b.content === 'filler' ? T('filler') : T('spots'), h('small', null, F('%g s exactly', b.duration))),
        b.silence_after > 0 ? h('div', {class: 't-silence'}, F('to black %g s', b.silence_after), h('small', null, b.cue ? F('CUE at %g s', b.cue_rejoin_after) : '')) : null,
        b.outro_jingle ? h('div', {class: 't-ad_jingle'}, T('jingle'), h('small', null, T('return'))) : null,
        h('div', {class: 't-song'}, T('music'))),
      remark: N_('A block is scheduled in every hour of its range. The music before and after it adjusts itself so the hour still adds up.'),
      empty: N_('There are no ad or break blocks. Press “Add”.')});
  },
  icecast(sec) {
    playlistDetail(sec, {
      id: 'icecast', title: N_('Icecast servers'), schema: ESQ.icecast,
      items: () => CFG.icecast, active: x => x.active, new: () => NEW.icecast,
      sub: x => x.format + ' ' + x.bitrate + 'k',
      before: () => h('p', {class: 'info', id: 'ice-state', style: 'white-space:pre-line;margin:0 0 14px'},
        textIcecast((E && E.icecast) || [], true) || T('The streams connect when you go on air.')),
      remark: N_('The broadcast is sent to every active server, as well as to the sound card. To broadcast through Icecast only, choose “No sound card” in Settings > Audio output.'),
      empty: N_('There is no Icecast server. Press “Add”.')});
  },
  events(sec) {
    playlistDetail(sec, {
      id: 'events', title: N_('Events'), schema: ESQ.event,
      items: () => CFG.events, active: x => x.active, new: () => NEW.event,
      sub: x => 'min ' + pad(x.minute) + (x.moment === 'change' && x.kind !== 'network' ? ' ±' + x.margin : '') + ' · ' + (x.hours.trim() || schedule(x)),
      remark: N_('An audio from a file or a folder, at the hours you choose. Exactly on its minute (a bulletin, the half-hour signal: the music fades first) or with a margin: it plays at the nearest song change, without cutting anything.'),
      empty: N_('There are no events. Press “Add”.')});
  },
  signals(sec) {
    const paint = () => {
      const s = CFG.signals;
      const rows = [];
      for (let i = 0; i < 24; i++) {
        rows.push(h('div', {class: 'mono'}, pad(i) + ':00'),
          h('div', {class: 'value'}, controlSource('file', () => s.files[String(i)] || '', v => {
            if (v) s.files[String(i)] = v; else delete s.files[String(i)];
            mark();
          })));
      }
      sec.replaceChildren(
        h('div', {class: 'card', style: 'margin-bottom:16px'}, h('h2', null, T('Time signals')), form(ESQ.signals, s, paint)),
        h('div', {class: 'card'}, h('h2', null, T('The audio for each hour')),
          h('div', {class: 'actions', style: 'margin-bottom:12px'},
            h('button', {class: 'button small', onclick: async () => {
              const folder = await explore('folder', '');
              if (!folder) return;
              const r = await api('/api/signals/auto', {folder});
              const n = Object.keys(r.files).length;
              if (!n) { warn(T('That folder has no audios with an hour number in their name.')); return; }
              Object.assign(s.files, r.files); mark(); paint();
              warn(F('%d hours assigned by the number in each file name.', n));
            }}, T('Fill from a folder…')),
            h('button', {class: 'button small', onclick: () => {
              if (confirm(T('Remove the audio from all 24 hours?'))) { s.files = {}; mark(); paint(); }
            }}, T('Clear'))),
          h('div', {class: 'hours'}, rows)));
    };
    paint();
  },
  cue(sec) {
    const top = h('div');
    const bottom = h('div');
    const middle = h('div', {style: 'margin:16px 0'});
    const paintTop = () => top.replaceChildren(h('div', {class: 'card'}, h('h2', null, T('Break and endbreak CUE')),
      form(ESQ.cue, CFG.cue, paintTop),
      h('p', {class: 'info'}, T('The break CUE is sent during the silence before each block and the endbreak CUE during the closing silence (the seconds are set in each block). They go to every active server below.'))));
    const paintBottom = () => bottom.replaceChildren(h('div', {class: 'card'}, h('h2', null, T('Now playing title')),
      form(ESQ.metadata, CFG.metadata, paintBottom)));
    paintTop(); paintBottom();
    playlistDetail(middle, {
      id: 'targets', title: N_('Servers'), schema: ESQ.cue_target,
      items: () => CFG.cue.targets, active: d => d.active, sub: d => d.kind, new: () => NEW.cue_target,
      before: d => {
        // when the type changes, its own destination and messages are proposed
        if (d._kind && d._kind !== d.kind && TEMPLATES[d.kind]) {
          const v = TEMPLATES[d._kind], n = TEMPLATES[d.kind];
          if (!v || d.target === v[0]) d.target = n[0];
          if (!v || d.beginning === v[1]) d.beginning = n[1];
          if (!v || d.rejoin === v[2]) d.rejoin = n[2];
        }
        Object.defineProperty(d, '_kind', {value: d.kind, writable: true, enumerable: false, configurable: true});
        return null;
      },
      after: d => {
        const res = h('span', {class: 'summary'});
        const test = ev => async () => {
          res.textContent = T('Sending…');
          const r = await api('/api/cue/test', {target: d, event: ev});
          res.textContent = r.result;
          res.className = 'summary' + (String(r.result).startsWith('ERROR') ? ' bad' : '');
        };
        return h('div', {class: 'actions', style: 'margin-top:14px'},
          h('button', {class: 'button small', onclick: test('beginning')}, T('Test: break')),
          h('button', {class: 'button small', onclick: test('rejoin')}, T('Test: endbreak')), res);
      },
      empty: N_('There is no server to send the CUE to. Press “Add”.')});
    sec.replaceChildren(top, middle, bottom);
  },
  settings(sec) {
    const users = h('div');
    const block = (title, schema, obj) => {
      const box = h('div', {style: 'margin-bottom:16px'});
      const paint = () => box.replaceChildren(h('div', {class: 'card'}, h('h2', null, T(title)), form(schema, obj, paint)));
      paint();
      return box;
    };
    sec.replaceChildren(
      block(N_('Station'), ESQ.system, CFG),
      block(N_('Audio output'), ESQ.output, CFG.output),
      block(N_('Mix'), ESQ.mix, CFG.mix),
      block(N_('Silence detector'), ESQ.silence, CFG.silence),
      block(N_('Backup (mirror playout)'), ESQ.backup, CFG.backup),
      h('p', {class: 'info', id: 'backup-state', style: 'margin:-6px 0 16px;color:#fbbf24'}),
      block(N_('Programs from other computers'), ESQ.programs, CFG.programs),
      block(N_('Alerts'), ESQ.alerts, CFG.alerts),
      block(N_('Web panel'), ESQ.web, CFG.web), users);
    playlistDetail(users, {
      id: 'users', title: N_('Users of the web panel'), schema: ESQ.user,
      items: () => CFG.web.users, active: u => u.active, new: () => NEW.user,
      sub: u => u.role === 'view' ? T('looks') : u.role === 'operate' ? T('operates') : T('everything'),
      empty: N_('Only whoever knows the password above gets in. Press “Add” to give others their own.')});
  },
  network(sec) {
    const top = h('div', {style: 'margin-bottom:16px'}), bottom = h('div');
    const paint = () => top.replaceChildren(h('div', {class: 'card'}, h('h2', null, T('Network')), form(ESQ.network, CFG.network, paint),
      h('p', {class: 'info', id: 'network-state', style: 'white-space:pre-line;color:#fbbf24'})));
    paint();
    playlistDetail(bottom, {
      id: 'windows', title: N_('Local programming'), schema: ESQ.window,
      items: () => CFG.network.windows, active: w => w.active, new: () => NEW.window,
      sub: w => 'min ' + pad(w.minute) + ' · ' + w.duration + ' min' + ' · ' + (w.codes.trim() || 'ALL'),
      remark: N_('At that time the local programming CUE is sent. Here nothing changes: this broadcast goes on for the stations that do not break away.'),
      empty: N_('There is no local programming. Press “Add”.')});
    sec.replaceChildren(top, bottom);
  },
  async broadcast_log(sec) {
    const paint = async wanted => {
      const r = await api('/api/log' + (wanted ? '?date=' + encodeURIComponent(wanted) : ''));
      sec.replaceChildren(h('div', {class: 'card'},
        h('h2', null, T('Broadcast log')),
        h('div', {class: 'actions', style: 'margin-bottom:12px'},
          h('select', {value: r.date, onchange: e => paint(e.target.value)}, r.days.map(d => h('option', {value: d}, d))),
          h('button', {class: 'button small', onclick: () => paint(r.date)}, T('Refresh')),
          h('span', {class: 'sub'}, F('%d lines', r.rows.length) + ' · ' + T('the files are in datos/registro'))),
        certificateBox(),
        r.rows.length ? h('table', null,
          h('thead', null, h('tr', null, [N_('Time'), N_('Type'), N_('Title'), N_('Artist'), N_('Seconds'), N_('Note')].map(x => h('th', null, T(x))))),
          h('tbody', null, r.rows.slice().reverse().map(f => h('tr', null,
            // the kinds and the system lines are translated here
            h('td', {class: 'mono'}, f.hour), h('td', null, T(f.kind)), h('td', null, f.kind === SYSTEM ? T(f.title) : f.title),
            h('td', {class: 'sub'}, f.artist), h('td', {class: 'mono'}, f.seconds), h('td', {class: 'remark'}, f.remark)))))
          : h('div', {class: 'empty'}, T('Nothing has been broadcast yet.'))));
    };
    await paint('');
  },
};

// ---------------------------------------------------------------- aux lists, cart wall, preview
/* Live operation: every command goes straight to the server (POST /api/aux); it does not
   go through "Save changes". The page is built once and then only what changes is redrawn,
   so neither the selection nor the scroll is lost. */

const MODES = [['manual', N_('Manual')], ['assist', N_('Live assist')], ['auto', N_('Automatic')]];
const WITH_MAIN = [['over', N_('Main: over')], ['duck', N_('Main: duck')],
                       ['mute', N_('Main: mute')]];
let AUX = null, AUXV = -1, AUXP = null;
const AUXEL = [[], [], [], []];

function menuFloating(ev, options) {
  ev.preventDefault();
  ev.stopPropagation();
  document.querySelectorAll('.menu-floating').forEach(m => m.remove());
  const m = h('div', {class: 'menu-floating'}, options.filter(Boolean).map(([text, f]) =>
    h('div', {onclick: () => { m.remove(); f(); }}, text)));
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(ev.clientX, innerWidth - r.width - 8)) + 'px';
  m.style.top = Math.max(8, Math.min(ev.clientY, innerHeight - r.height - 8)) + 'px';
  setTimeout(() => document.addEventListener('click', () => m.remove(), {once: true}), 0);
}

async function auxAction(d) {
  const r = await api('/api/aux', d);
  if (r.message) warn(r.message, r.ok ? 4000 : 8000);
  refreshAux();
  return r;
}

function optionsSelect(options, value, change) {
  return h('select', {value: value, onchange: e => change(e.target.value)}, options.map(([v, t]) => h('option', {value: v}, T(t))));
}

function panelPlaylist(n) {
  const P = {n, sel: new Set()};
  const L = () => AUX.lists[n];
  const acc = (action, d) => auxAction(Object.assign({action, entries: n}, d || {}));
  const fit = fields => acc('settings', {fields});
  P.name = h('span', {class: 'name'});
  P.state = h('span', {class: 'state'});
  P.title = h('span', {class: 't'});
  P.left_ = h('span', {class: 'r mono'});
  P.artist = h('span', {class: 'a'});
  P.intro = h('span', {class: 'i mono'});
  P.va = h('span', {class: 'mono'});
  P.bar = h('div');
  P.mode = optionsSelect(MODES, 'assist', v => fit({mode: v}));
  P.mode.title = T('Manual: each file is fired by hand. Live assist: segues up to a stop point. Automatic: segues everything.');
  P.main_air = optionsSelect(WITH_MAIN, 'over', v => fit({main_air: v}));
  P.main_air.title = T('What happens to the main playout while this list plays. The main playout never stops: its hour keeps running underneath.');
  P.rows = h('ul', {class: 'aux-rows'});
  P.total = h('span', {class: 'total'});
  const options = ev => {
    const e = L();
    const outputs = [[(e.output ? '' : '● ') + T('Output: with the broadcast'), () => fit({output: ''})]].concat(
      OUTPUTS.map(s => [(e.output === s.api + '|' + s.name ? '● ' : '') + T('Output: ') + s.api.replace('Windows ', '') + ' · ' + s.name,
                        () => fit({output: s.api + '|' + s.name})]));
    menuFloating(ev, [
      [T('Rename…'), () => { const t = prompt(T('List name:'), e.name); if (t !== null) fit({name: t}); }],
      [(e.loop ? '✓ ' : '') + T('Loop: start over at the end'), () => fit({loop: !e.loop})],
      [(e.title ? '✓ ' : '') + T('Announce the title (RDS, Icecast) while playing'), () => fit({title: !e.title})],
      [F('How much the main playout is ducked… (%g dB)', e.duck_db), () => {
        const t = prompt(T('dB the main playout is ducked:'), e.duck_db); if (t !== null) fit({duck_db: parseFloat(t)}); }],
      [F('Volume of this list… (%g dB)', e.gain_db), () => {
        const t = prompt(T('dB (on top of the normalized level):'), e.gain_db); if (t !== null) fit({gain_db: parseFloat(t)}); }],
      ...outputs,
      [T('Empty the list'), () => { if (confirm(F('Remove all audio files from “%s”?', e.visible))) acc('clear'); }],
    ]);
  };
  P.root = h('div', {class: 'card aux-entries'},
    h('div', {class: 'aux-hdr'}, P.name, P.state, h('button', {class: 'button small', onclick: options}, T('Options') + ' ▾')),
    h('div', {class: 'aux-what'}, P.title, P.left_),
    h('div', {class: 'aux-sub'}, P.artist, P.intro, P.va),
    h('div', {class: 'bar'}, P.bar),
    h('div', {class: 'aux-controls'},
      h('button', {class: 'button green', title: T('Play (or resume after pause)'), onclick: () => acc('play')}, '▶'),
      h('button', {class: 'button', title: T('Pause'), onclick: () => acc('pause')}, '❚❚'),
      h('button', {class: 'button', title: T('Stop'), onclick: () => acc('stop')}, '■'),
      h('button', {class: 'button', title: T('Skip to next'), onclick: () => acc('next_item')}, '⏭')),
    h('div', {class: 'aux-settings'}, P.mode, P.main_air),
    P.rows,
    h('div', {class: 'aux-footer'},
      h('button', {class: 'button small', onclick: async () => {
        const r = await explore('any', '');
        if (r) acc('add', {paths: [r]});
      }}, '+ ' + T('Audio files, folder or playlist…')),
      P.total));
  P.repopulate = () => {
    const els = AUXEL[n];
    P.sel = new Set([...P.sel].filter(i => i < els.length));
    P.rows.replaceChildren(...els.map((d, i) => h('li', {draggable: 'true', title: d.path,
      onclick: ev => { if (!ev.ctrlKey) P.sel.clear(); if (P.sel.has(i)) P.sel.delete(i); else P.sel.add(i); P.mark(); },
      ondblclick: () => acc('play', {index: i}),
      ondragstart: ev => ev.dataTransfer.setData('text/plain', String(i)),
      ondragover: ev => ev.preventDefault(),
      ondrop: ev => {
        ev.preventDefault();
        const from_dict = parseInt(ev.dataTransfer.getData('text/plain'), 10);
        if (!isNaN(from_dict) && from_dict !== i) acc('move', {index: from_dict, target: i});
      },
      oncontextmenu: ev => {
        const chosen = P.sel.has(i) ? [...P.sel] : [i];
        menuFloating(ev, [
          [T('Play now'), () => acc('play', {index: i})],
          [T('Cue as next'), () => acc('cue', {index: i})],
          [(d.stop ? '✓ ' : '') + T('Stop point after this one'), () => acc('stop_point', {index: i})],
          [T('Preview'), () => acc('preview', {index: i})],
          [T('Preview the ending'), () => acc('preview', {index: i, final: true})],
          [T('Intro…'), async () => {
            const t = prompt(T('Intro seconds (0 = no mark):'), d.intro || 0);
            if (t === null) return;
            const r = await api('/api/intro', {path: d.path, seconds: parseFloat(t) || 0});
            warn(r.message); AUXV = -1; refreshAux();
          }],
          i > 0 ? [T('Move up'), () => acc('move', {index: i, target: i - 1})] : null,
          i < els.length - 1 ? [T('Move down'), () => acc('move', {index: i, target: i + 1})] : null,
          [T('Remove from the list') + (chosen.length > 1 ? '  (' + chosen.length + ')' : ''),
           () => { P.sel.clear(); acc('remove', {indices: chosen}); }],
        ]);
      }},
      h('span', {class: 'n mono'}, String(i + 1)),
      h('span', {class: 't'}, d.title, d.artist ? h('span', {class: 'sub'}, '  —  ' + d.artist) : null),
      d.intro ? h('span', {class: 'i mono'}, 'i' + Math.round(d.intro)) : null,
      d.stop ? h('span', {class: 'p', title: T('Stop point')}) : null,
      h('span', {class: 'd mono'}, d.dur ? mmss(d.dur) : (d.pending ? '…' : '—')))));
    P.mark();
  };
  P.mark = () => {
    const e = L();
    [...P.rows.children].forEach((li, i) => {
      li.classList.toggle('plays', e.state === 'playing' && i === e.current);
      li.classList.toggle('sig', i === e.cursor);
      li.classList.toggle('sel', P.sel.has(i));
    });
  };
  P.paint = () => {
    const e = L();
    P.name.textContent = e.visible;
    P.state.textContent = T({playing: N_('playing'), pause: N_('paused'), stopped: N_('stopped')}[e.state]) +
      (e.output ? '  ·  ' + F('via %s', e.output.split('|').pop()) : '');
    if (document.activeElement !== P.mode) P.mode.value = e.mode;
    if (document.activeElement !== P.main_air) P.main_air.value = e.main_air;
    if (e.elements) { AUXEL[n] = e.elements; P.repopulate(); } else P.mark();
    const parts = [e.n_elements === 1 ? T('1 audio file') : F('%d audios', e.n_elements)];
    if (e.total) parts.push(mmss(e.total));
    if (e.left_ !== null && e.state === 'playing') parts.push(F('stops at %s', hour(e.end)));
    P.total.textContent = parts.join('  ·  ');
    P.tic();
  };
  P.tic = () => {
    const e = L();
    if (e.state === 'playing' || e.state === 'pause') {
      const va = e.state === 'pause' ? e.va : Math.max(0, now() - e.t_start);
      P.title.textContent = e.what;
      P.artist.textContent = e.who || '';
      P.bar.style.width = e.dur ? Math.min(100, 100 * va / e.dur) + '%' : '0';
      P.va.textContent = mmss(va) + (e.dur ? ' / ' + mmss(e.dur) : '');
      P.left_.textContent = e.state === 'playing' ? (e.dur ? '-' + mmss(e.dur - va) : '') : T('PAUSED');
      P.intro.textContent = e.state === 'playing' && e.intro > va ? F('INTRO %s', mmss(e.intro - va)) : '';
    } else {
      const sig = AUXEL[n][e.cursor];
      P.title.textContent = !e.n_elements ? T('Empty list') : (sig ? F('Next: %s', sig.title) : T('At the end of the list'));
      P.artist.textContent = P.va.textContent = P.left_.textContent = P.intro.textContent = '';
      P.bar.style.width = '0';
    }
  };
  return P;
}

function pageAux(sec) {
  const panels = [0, 1, 2, 3].map(panelPlaylist);
  const pads = [];
  const padsBox = h('div', {class: 'pads'});
  for (let i = 0; i < 16; i++) {
    const P = {num: h('span', {class: 'num'}, String(i + 1)), dur: h('span', {class: 'dur mono'}),
               full: h('div', {class: 'full'}), text: h('span')};
    const assign = async () => { const r = await explore('file', ''); if (r) auxAction({action: 'assign', button: i, path: r}); };
    P.el = h('div', {class: 'pad empty',
      onclick: () => { if (AUX.cartwall.buttons[i].path) auxAction({action: 'fire', button: i}); else assign(); },
      oncontextmenu: ev => {
        const b = AUX.cartwall.buttons[i];
        menuFloating(ev, [
          [T('Assign an audio file…'), assign],
          b.path ? [T('Change the label…'), () => {
            const t = prompt(T('Button text:'), b.own ? b.label : '');
            if (t !== null) auxAction({action: 'button', button: i, fields: {label: t}}); }] : null,
          b.path ? [(b.loop ? '✓ ' : '') + T('Looped (a music bed)'), () => auxAction({action: 'button', button: i, fields: {loop: !b.loop}})] : null,
          b.path ? [T('Preview'), () => auxAction({action: 'preview', button: i})] : null,
          b.path ? [T('Remove the audio'), () => auxAction({action: 'assign', button: i, path: ''})] : null,
        ]);
      }}, P.full, P.num, P.text, P.dur);
    pads.push(P);
    padsBox.append(P.el);
  }
  const bMain = optionsSelect(WITH_MAIN, 'over', v => auxAction({action: 'cartwall', fields: {main_air: v}}));
  const preSel = h('select', {style: 'width:100%', onchange: e => {
    const [api_, name] = e.target.value ? e.target.value.split('|') : ['', ''];
    auxAction({action: 'preview_device', api: api_, device: name || ''});
  }}, h('option', {value: ''}, T('System default')),
     OUTPUTS.map(s => h('option', {value: s.api + '|' + s.name}, s.api.replace('Windows ', '') + ' · ' + s.name)));
  const preSame = h('div', {class: 'summary bad'}, T('Careful: it is the same sound card as the broadcast, the preview would be heard on air.'));
  const preWhat = h('div', {style: 'font-weight:600;margin-top:8px'});
  const preBar = h('div');
  const preT = h('span', {class: 'mono sub', style: 'flex:1'});
  const notice = h('div', {class: 'info', style: 'color:#fbbf24;margin:0 0 10px;white-space:pre-line'});
  sec.replaceChildren(h('div', {class: 'aux'},
    h('div', {class: 'aux-lists'}, panels.map(p => p.root)),
    h('div', null,
      h('button', {class: 'button red', style: 'width:100%;margin-bottom:12px;padding:12px',
        title: T('Stops the four lists and the cart wall (the main playout goes on)'),
        onclick: () => auxAction({action: 'stop_all'})}, '■ ' + T('STOP ALL')),
      notice,
      h('div', {class: 'card', style: 'margin-bottom:14px'}, h('h2', null, T('Cart wall')), padsBox,
        h('div', {class: 'actions', style: 'margin-top:10px'}, bMain,
          h('button', {class: 'button small', onclick: () => auxAction({action: 'stop_cartwall'})}, T('Stop cart wall'))),
        h('p', {class: 'info'}, T('Click: fire or stop. Right click: assign, label, loop.'))),
      h('div', {class: 'card'}, h('h2', null, T('Preview')), preSel, preSame, preWhat,
        h('div', {class: 'bar', style: 'height:7px'}, preBar),
        h('div', {class: 'actions'}, preT,
          h('button', {class: 'button small', title: T('Press it right when the vocals come in: the end of the intro is noted'),
            onclick: async () => {
              const r = await api('/api/intro', {preview: true});
              warn(r.message, r.ok ? 4000 : 8000); AUXV = -1; refreshAux();
            }}, T('Mark intro here')),
          h('button', {class: 'button small', onclick: () => auxAction({action: 'stop_preview'})}, '■'))))));
  AUXP = {panels, pads, bMain, preSel, preSame, preWhat, preBar, preT, notice};
  AUXV = -1;
  refreshAux();
}

async function refreshAux() {
  if (page !== 'aux_lists' || !AUXP) return;
  try { AUX = await api('/api/aux?v=' + AUXV); } catch (e) { return; }
  AUXV = AUX.version;
  AUXP.panels.forEach(p => p.paint());
  if (document.activeElement !== AUXP.bMain) AUXP.bMain.value = AUX.cartwall.main_air;
  const pre = AUX.preview;
  if (document.activeElement !== AUXP.preSel) AUXP.preSel.value = pre.device ? pre.api + '|' + pre.device : '';
  AUXP.preSame.hidden = !pre.same;
  const texts = [];
  if (!AUX.ready) texts.push(T('Not on air: the lists that play with the broadcast and the cart wall wait for it to start. Lists with their own sound card work anyway.'));
  if (AUX.emergency.active) texts.push(T('EMERGENCY LIST ON AIR: the main broadcast is silent.'));
  AUX.notices.slice(-2).forEach(a => texts.push(a.text));
  AUXP.notice.textContent = texts.join('\n');
  ticAux();
}

function ticAux() {
  if (page !== 'aux_lists' || !AUXP || !AUX) return;
  AUXP.panels.forEach(p => p.tic());
  AUX.cartwall.buttons.forEach((b, i) => {
    const P = AUXP.pads[i];
    const va = b.playing ? Math.max(0, now() - b.t_start) : 0;
    P.el.className = 'pad' + (b.path ? '' : ' empty') + (b.playing ? ' plays' : '');
    P.el.title = b.path || T('No audio: click to assign one');
    P.text.textContent = b.label || '';
    P.num.textContent = String(i + 1) + (b.loop ? '  ∞' : '');
    P.dur.textContent = b.dur ? (b.playing ? '-' + mmss(b.dur - va) : mmss(b.dur)) : '';
    P.full.style.width = b.playing && b.dur ? Math.min(100, 100 * va / b.dur) + '%' : '0';
  });
  const pre = AUX.preview;
  if (pre.playing) {
    const va = pre.va + Math.max(0, now() - AUX.now);
    AUXP.preWhat.textContent = pre.what;
    AUXP.preBar.style.width = pre.dur ? Math.min(100, 100 * va / pre.dur) + '%' : '0';
    AUXP.preT.textContent = mmss((pre.ofs || 0) + va) + (pre.dur ? ' / ' + mmss((pre.ofs || 0) + pre.dur) : '');
  } else {
    AUXP.preWhat.textContent = T('Nothing in preview');
    AUXP.preBar.style.width = '0';
    AUXP.preT.textContent = '';
  }
}

// ---------------------------------------------------------------- recordings
let GRAB = null;
function pageRecordings(sec) {
  const state = h('div', {class: 'info', style: 'white-space:pre-line;margin:0'}, T('Nothing.'));
  const middle = h('div', {style: 'margin:16px 0'});
  const bottom = h('div');
  const paintBottom = () => bottom.replaceChildren(h('div', {class: 'card'}, h('h2', null, T('Air logger')),
    form(ESQ.logger, CFG.logger, paintBottom)));
  sec.replaceChildren(boxPrerecord(), h('div', {class: 'card'}, h('h2', null, T('Recording now')), state), middle, bottom);
  paintBottom();
  playlistDetail(middle, {
    id: 'recordings', title: N_('Scheduled recordings'), schema: ESQ.recording,
    items: () => CFG.recordings, active: g => g.active, new: () => NEW.recording,
    sub: g => pad(g.hour) + ':' + pad(g.minute) + ' · ' + g.duration + ' min',
    remark: N_('Lines, correspondents or remotes to record at a set time. When finished, the recording can go into an aux list by itself.'),
    empty: N_('There are no scheduled recordings. Press “Add”.')});
  GRAB = state;
  refreshGrab();
}
async function refreshGrab() {
  if (page !== 'recordings' || !GRAB) return;
  let g;
  try { g = await api('/api/recordings'); } catch (e) { return; }
  const name = f => f.split(/[\\/]/).pop();
  const lines = g.in_progress.map(x => '●  ' + x.name + '  —  ' + name(x.file) + '  (' + F('%s left', mmss(x.left_)) + ')');
  if (g.logger) lines.push('●  ' + T('Air logger') + '  —  ' + g.logger.file);
  g.finished.slice(0, 5).forEach(x => lines.push(hour(x.t) + '  ' + x.name + '  —  ' + name(x.file) +
    (x.error ? '   ' + F('ERROR: %s', x.error) : '')));
  GRAB.textContent = lines.join('\n') || T('Nothing.');
}

// ---------------------------------------------------------------- pre-record hours to a file
const PRE = {date: '', hour: 20, hours: 1, mode: 'program', format: 'mp3', bitrate: 320, folder: '', name: '',
             signals: false, ads: false, events: true};
let PRE_CLOCK = null;
function boxPrerecord() {
  const box = h('div', {class: 'card', style: 'margin-bottom:16px'});
  const row = (lbl, ...ctl) => h('div', {class: 'field'}, h('label', null, lbl), h('div', {class: 'value'}, ctl));
  const sel = (key, ops, num) => h('select', {value: String(PRE[key]), onchange: e => {
    PRE[key] = num ? parseInt(e.target.value, 10) : e.target.value; if (key === 'mode') paint();
  }}, ops.map(o => h('option', {value: String(o[0])}, o[1])));
  const switch_ = (key, text) => h('label', {style: 'display:inline-flex;gap:8px;align-items:center;margin-right:16px'},
    h('input', {type: 'checkbox', class: 'switch', checked: PRE[key], onchange: e => { PRE[key] = e.target.checked; }}), T(text));
  const state = h('div', {class: 'info', style: 'white-space:pre-line'});
  const PHASES = {commence: N_('Preparing…'), analyze: N_('Analysing the library…'), render: N_('Pre-recording…'),
                 save: N_('Saving the programme…')};
  const look = async () => {
    clearTimeout(PRE_CLOCK);
    if (!box.isConnected) return;
    let e;
    try { e = await api('/api/prerecord'); } catch (x) { return; }
    const running = e.phase in PHASES;
    make.disabled = running;
    stop.hidden = !running;
    if (running) {
      state.textContent = T(PHASES[e.phase]) + '  ' + Math.round(100 * e.portion) + ' %' + (e.phase === 'render' ? '  ·  ' + e.text : '');
      PRE_CLOCK = setTimeout(look, 700);
    } else if (e.phase === 'good') state.textContent = [T('Done:')].concat(e.files, e.notices || []).join('\n');
    else if (e.phase === 'bad') state.textContent = F('Could not pre-record: %s', e.text);
  };
  const make = h('button', {class: 'button green', onclick: async () => {
    if (!PRE.folder) { warn(T('Choose where to save it.')); return; }
    const name = (PRE.name || CFG.station).replace(/[\\/:*?"<>|]+/g, '_');
    const date__ = PRE.date || new Date((now() + TZ) * 1000).toISOString().slice(0, 10);
    const bar = PRE.folder.includes('\\') ? '\\' : '/';
    const d = Object.assign({}, PRE, {name, date: date__, output: PRE.mode === 'hours' ? PRE.folder :
      PRE.folder.replace(/[\\/]+$/, '') + bar + name + ' ' + date__ + ' ' + pad(PRE.hour) + 'h.' + (PRE.mode === 'program' ? 'gpa' : PRE.format)});
    const r = await api('/api/prerecord', d);
    if (!r.ok) { warn(r.message, 9000); return; }
    look();
  }}, T('Pre-record'));
  const stop = h('button', {class: 'button', hidden: true, onclick: async () => { await api('/api/prerecord', {cancel: true}); look(); }}, T('Cancel'));
  const paint = () => {
    const formats = [['mp3', 'MP3 320 kbps'], ['flac', T('FLAC, lossless')]];
    if (PRE.mode !== 'program') formats.push(['wav', T('WAV, uncompressed')]);
    else if (PRE.format === 'wav') PRE.format = 'flac';
    box.replaceChildren(h('h2', null, T('Pre-record hours to a file')),
      row(T('What to make'), sel('mode', [['program', T('A .gpa programme, to add voice tracks and broadcast it')],
        ['one', T('A single audio file')], ['hours', T('One audio file per hour')]])),
      row(T('Name'), h('input', {type: 'text', value: PRE.name, placeholder: CFG.station, oninput: e => { PRE.name = e.target.value; }})),
      row(T('Programming of'), h('input', {type: 'date', value: PRE.date, onchange: e => { PRE.date = e.target.value; }}),
        h('span', {class: 'sub'}, T('from')), sel('hour', Array.from({length: 24}, (_, i) => [i, pad(i) + ':00']), true),
        h('span', {class: 'sub'}, T('for')), sel('hours', Array.from({length: 24}, (_, i) => [i + 1, (i + 1) + ' h']), true)),
      row(T('Format'), sel('format', formats)),
      row(T('Folder'), controlSource('folder', () => PRE.folder, v => { PRE.folder = v; })),
      row(T('Include'), switch_('events', 'Events'), switch_('signals', 'Time signals'), switch_('ads', 'Ads')),
      h('p', {class: 'info'}, T('If GIMEL is going to broadcast it, leave out time signals and ads: it adds them live, on time.')),
      state, h('div', {class: 'actions'}, make, stop));
  };
  paint();
  setTimeout(look, 0);
  return box;
}

// ---------------------------------------------------------------- import a log
function boxRundown() {
  const d = {file: '', target: '', audios: '', kind: 'music', date: ''};
  const box = h('div', {class: 'card', style: 'margin-bottom:16px'});
  let is_open = false;
  const paint = () => {
    if (!is_open) {
      box.replaceChildren(h('div', {class: 'actions', style: 'align-items:center'},
        h('h2', {style: 'margin:0;flex:1'}, T('Imported logs')),
        h('button', {class: 'button small', onclick: () => { is_open = true; paint(); }}, T('Import a log (music or traffic)…'))));
      return;
    }
    const row = (lbl, ctl) => h('div', {class: 'field'}, h('label', null, lbl), h('div', {class: 'value'}, ctl));
    const file = h('input', {type: 'text', value: d.file, oninput: e => { d.file = e.target.value; }});
    box.replaceChildren(h('h2', null, T('Import a log')),
      row(T('Exported file'), h('div', {class: 'path'}, file, h('button', {class: 'button small', onclick: async () => {
        const r = await explore('text', d.file);
        if (r) { d.file = r; file.value = r; }
      }}, T('Browse…')))),
      row(T('It is'), h('select', {value: d.kind, onchange: e => { d.kind = e.target.value; }},
        h('option', {value: 'music'}, T('Music: one list per hour')),
        h('option', {value: 'ads'}, T('Traffic: one list per break (hour and minute of the block)')))),
      row(T('Date'), [h('input', {type: 'date', value: d.date, onchange: e => { d.date = e.target.value; }}),
                        h('span', {class: 'sub'}, T('empty: the one in the file (or its name)'))]),
      row(T('Put the lists in'), controlSource('folder', () => d.target, v => { d.target = v; })),
      row(T('Audio folder'), controlSource('folder', () => d.audios, v => { d.audios = v; })),
      h('p', {class: 'info'}, T('Almost any text export works (MusicMaster, Selector, Powergold, the traffic system): from each line the time and the audio are taken, as a path, a file name or a cart number (the file in the audio folder whose name starts with it). Then set “Imported log” as the order of the time slot or block, with that folder.')),
      h('div', {class: 'actions'},
        h('button', {class: 'button green', onclick: async () => {
          if (!d.file || !d.target) { warn(T('The file or the folder to put the lists in is missing.')); return; }
          const r = await api('/api/log-import', d);
          warn(r.ok ? F('Log imported: %s', r.message) : F('Could not import: %s', r.message), 9000);
        }}, T('Import')),
        h('button', {class: 'button', onclick: () => { is_open = false; paint(); }}, T('Close'))));
  };
  paint();
  return box;
}

// ---------------------------------------------------------------- proof of play
function certificateBox() {
  const today = new Date((now() + TZ) * 1000).toISOString().slice(0, 10);
  const begin = h('input', {type: 'date', value: today.slice(0, 8) + '01'});
  const until = h('input', {type: 'date', value: today});
  const filter_text = h('input', {type: 'text', placeholder: T('advertiser or campaign (optional)'), style: 'width:220px'});
  return h('div', {class: 'actions', style: 'margin:0 0 14px;align-items:center'},
    h('span', {class: 'sub'}, T('Proof of play') + ':'), begin, until, filter_text,
    h('button', {class: 'button small', onclick: () => window.open('/api/certificate?begin=' + begin.value + '&until=' + until.value +
      '&filter_text=' + encodeURIComponent(filter_text.value), '_blank', 'noopener')}, T('Open to print')));
}

PAGES.aux_lists = pageAux;
PAGES.recordings = pageRecordings;

let page = 'broadcast';
function paintPage() {
  for (const b of document.querySelectorAll('#nav button[data-page]')) b.classList.toggle('active', b.dataset.page === page);
  for (const s of document.querySelectorAll('.page')) s.classList.toggle('active', s.id === 'p-' + page);
  if (PAGES[page] && CFG) PAGES[page]($('#p-' + page));
}
$('#nav').addEventListener('click', e => {
  const p = e.target.dataset && e.target.dataset.page;
  if (p) { page = p; paintPage(); }
});

(async () => {
  await loadTexts();
  await refresh();
  setInterval(refresh, 500);
  setInterval(tic, 250);
  setInterval(refreshAux, 500);
  setInterval(ticAux, 200);
  setInterval(refreshGrab, 2000);
  try { await loadConfig(); paintPage(); } catch (e) { warn(F('Could not read the configuration: %s', e.message), 10000); }
})();
