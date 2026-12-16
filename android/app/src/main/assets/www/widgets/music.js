// Now Playing stage: a spinning record with the cover as its label, a tonearm, synced lyrics and large transport
// controls. It is a normal widget (type "musicstage") and main.js also adds one full-screen "Music" page that
// holds it, so it works without touching the saved layout.
//
// Lyrics come from LRCLIB (https://lrclib.net, free, no account): when a track plays, its title, artist, album and
// length are looked up there. Nothing else leaves the phone. Radio streams are never looked up.
// Your own lyrics library on the computer (tools/lyrics-server.py, reached through the agent) is asked too: it answers from songs
// fetched for your playlists, .lrc files and lyrics you synced here with the sync editor, and keeps what it fetches.
import { toast, API, D, api, averageColor, emit, fmtTime, h, haptic, media, safeFetch, setArtColor, streaming, setMediaState, setVolDragging, store, t, volDragging } from '../main.js';
import { W } from '../registry.js';
import { deckCommand, deckState, integrationCommand, invalidateDeckState } from './controls.js';

// ---------------------------------------------------------------- lyrics
const LRC_HOST = 'https://lrclib.net/api';
const memo = new Map();       // key -> { synced: [{ t, text }] | null, plain: string | null } | 'none'
const pending = new Map();

/** "Song (feat. X) - 2011 Remaster" -> "Song": the plain title matches far more often. */
const cleanTitle = (s) => String(s || '')
  .replace(/\s*[(\[][^)\]]*(feat|ft\.|remaster|live|version|edit|mix|official|video|audio|lyrics?)[^)\]]*[)\]]/gi, '')
  .replace(/\s+-\s+(.*(remaster|live|version|edit|mix|mono|stereo).*)$/i, '')
  .trim();
const cleanArtist = (s) => String(s || '').split(/\s*(?:,|&|;|\bfeat\.?|\bft\.?|\bx\b)\s*/i)[0].trim();

const stampMs = (mm, ss) => (+mm * 60 + parseFloat(ss.replace(':', '.'))) * 1000;
// Rich LRC: "<mm:ss.xx>" before a word gives that word's own time, for word-by-word highlighting.
function lrcWords(body) {
  if (!/<\d+:\d+(?:[.:]\d+)?>/.test(body)) return null;
  const words = [];
  for (const m of body.matchAll(/<(\d+):(\d+(?:[.:]\d+)?)>([^<]*)/g)) {
    for (const w of m[3].split(/\s+/).filter(Boolean)) words.push({ t: stampMs(m[1], m[2]), w });
  }
  return words.length ? words : null;
}
export function parseLrc(text) {
  const out = [];
  for (const raw of String(text || '').split(/\r?\n/)) {
    const stamps = [...raw.matchAll(/\[(\d+):(\d+(?:[.:]\d+)?)\]/g)];
    if (!stamps.length) continue;
    const body = raw.replace(/\[[^\]]*\]/g, '');
    const line = body.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
    const words = stamps.length === 1 ? lrcWords(body) : null;   // a repeated line's word times belong to its first stamp only
    for (const m of stamps) out.push(words ? { t: stampMs(m[1], m[2]), text: line, words } : { t: stampMs(m[1], m[2]), text: line });
  }
  return out.sort((a, b) => a.t - b.t);
}
const lrcStamp = (ms) => { const s = Math.max(0, ms) / 1000, m = Math.floor(s / 60); return `[${String(m).padStart(2, '0')}:${(s - m * 60).toFixed(2).padStart(5, '0')}]`; };
export const buildLrc = (lines) => lines.map((l) => `${lrcStamp(l.t)} ${l.text || ''}`.trimEnd()).join('\n') + '\n';

async function directJson(url) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 9000);
  try {
    const r = await safeFetch(url, { signal: ctl.signal });
    if (r.status === 404) return null;
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return await r.json();
  } finally { clearTimeout(timer); }
}

// A second road to LRCLIB when this phone's network cannot reach it: the computer asks for it (tools/lyrics-relay.py, started by the
// "pb-lyrics-relay" shortcut). The phone leaves the request in the agent's webhook store and reads the answer from there.
// The computer side is the lyrics server (tools/lyrics-server.py; the shortcut keeps its old name): it answers from your library first.
let relayStarted = 0, directDownAt = 0, relayAliveAt = 0, relayQuietAt = 0;
const RELAY_OK = /^https:\/\/lrclib\.net\/api\/(get|search)\?/;
const rid = () => Math.random().toString(36).slice(2, 10);
const startRelay = () => { if (Date.now() - relayStarted > 60_000) { relayStarted = Date.now(); api('/run/pb-lyrics-relay', 'POST', 6000).catch(() => {}); } };
async function relayAsk(req, wait = 12_000) {
  startRelay();
  await api('/push/lyrics-req?ttl=40&value=' + encodeURIComponent(JSON.stringify(req)), 'POST', 4000);
  const t0 = Date.now();
  while (Date.now() - t0 < wait) {
    await new Promise((r) => setTimeout(r, 500));
    let item = null;
    try { item = await api('/push/lyrics-res-' + req.id, 'GET', 3000); } catch (_) { /* not there yet */ }
    if (item && item.data) {
      relayAliveAt = Date.now();
      const d = typeof item.data === 'string' ? JSON.parse(item.data) : item.data;
      if (d.status === 404) return null;
      if (d.status >= 400) throw new Error('relay ' + d.status);
      return d.body ? JSON.parse(d.body) : null;
    }
  }
  relayQuietAt = Date.now();
  throw new Error('relay timeout');
}
async function relayJson(url, wait) {
  if (!RELAY_OK.test(url)) throw new Error('not relayed');
  return relayAsk({ id: rid(), url }, wait);
}
const relayAlive = () => Date.now() - relayAliveAt < 600_000;

async function getJson(url) {
  const lrc = url.startsWith(LRC_HOST);
  // The computer answered a moment ago (its library comes first), or the phone could not reach LRCLIB: ask the computer first.
  if (lrc && (relayAlive() || Date.now() - directDownAt < 300_000)) {
    try { return await relayJson(url); } catch (_) { /* then try directly anyway */ }
  }
  try { return await directJson(url); } catch (e) {
    if (!lrc) throw e;
    directDownAt = Date.now();
    return await relayJson(url);
  }
}

// Lyrics synced on this phone go to the library on the computer. The agent takes values in the URL only (up to 8 KB a request), so
// the record travels in parts of about 5 KB. Saves that could not be delivered wait in an outbox and are sent with the next lookup.
async function sendToComputer(rec) {
  const id = rid(), text = JSON.stringify(rec), parts = [];
  let cur = '', len = 0;
  for (const ch of text) {
    const n = encodeURIComponent(JSON.stringify(ch).slice(1, -1)).length;
    if (len + n > 4800 && cur) { parts.push(cur); cur = ''; len = 0; }
    cur += ch; len += n;
  }
  parts.push(cur);
  startRelay();
  for (let i = 0; i < parts.length; i++) {
    await api(`/push/lyrics-save-${id}-${i}?ttl=120&value=` + encodeURIComponent(JSON.stringify({ t: parts[i] })), 'POST', 4000);
  }
  return relayAsk({ id, op: 'save', parts: parts.length }, 15_000);
}
let outboxBusy = false;
export async function flushOutbox() {
  if (outboxBusy) return;
  const box = store.get('lrc:outbox', []);
  if (!box.length) return;
  outboxBusy = true;
  try {
    while (box.length) { await sendToComputer(box[0]); box.shift(); store.set('lrc:outbox', box); }
  } catch (_) { /* the computer is not reachable now: try again later */ } finally { outboxBusy = false; }
}

// origin: 'user' (synced by you), 'file' (an .lrc file in your library), 'lrclib'
function fromRecord(rec) {
  if (!rec) return null;
  const origin = rec.source || 'lrclib';
  const synced = rec.syncedLyrics ? parseLrc(rec.syncedLyrics) : null;
  if (synced && synced.length) return { synced, plain: null, origin };
  if (rec.plainLyrics) return { synced: null, plain: String(rec.plainLyrics), origin };
  return null;
}

const lyricsKey = (m) => `${cleanArtist(m.artist)}|${cleanTitle(m.title)}|${Math.round((m.durMs || 0) / 1000)}`.toLowerCase();
function remember(key, res) {
  memo.set(key, res);
  const index = store.get('lrc:index', []).filter((k) => k !== key);
  index.push(key);
  while (index.length > 200) store.set('lrc:' + index.shift(), null);   // synced lyrics already fetched keep working on any network
  store.set('lrc:index', index);
  store.set('lrc:' + key, res);
}

/** Lyrics synced with the sync editor: shown at once, kept on the phone, and sent to the library on the computer. */
export function saveSynced(m, lines) {
  const key = lyricsKey(m);
  const synced = lines.map((l) => ({ t: l.t, text: l.text }));
  remember(key, { synced, plain: null, origin: 'user' });
  const rec = { trackName: cleanTitle(m.title), artistName: cleanArtist(m.artist), albumName: m.album || '',
    duration: m.durMs > 0 ? Math.round(m.durMs / 100) / 10 : null, syncedLyrics: buildLrc(synced) };
  store.set('lrc:outbox', [...store.get('lrc:outbox', []).filter((r) => !(r.trackName === rec.trackName && r.artistName === rec.artistName)), rec].slice(-50));
  return flushOutbox();
}

export function loadLyrics(m) {
  const title = cleanTitle(m.title), artist = cleanArtist(m.artist);
  if (!title || m.app === 'Internet Radio') return Promise.resolve('none');
  const key = lyricsKey(m);
  flushOutbox();
  if (memo.has(key)) return Promise.resolve(memo.get(key));
  const saved = store.get('lrc:' + key, null);
  if (saved) { memo.set(key, saved); return Promise.resolve(saved); }
  if (pending.has(key)) return pending.get(key);
  const q = new URLSearchParams({ track_name: title, artist_name: artist });
  if (m.album) q.set('album_name', m.album);
  if (m.durMs > 0) q.set('duration', String(Math.round(m.durMs / 1000)));
  const p = (async () => {
    let res = null, failed = false;
    try { res = fromRecord(await getJson(`${LRC_HOST}/get?${q}`)); } catch (_) { failed = true; /* try the search below */ }
    if (!res) {
      try {
        const s = new URLSearchParams({ track_name: title, artist_name: artist });
        const list = await getJson(`${LRC_HOST}/search?${s}`);
        failed = false;
        if (Array.isArray(list)) {
          // prefer a synced hit whose length is close to the track's
          const ranked = list.map((r) => ({ r, d: m.durMs > 0 && r.duration ? Math.abs(r.duration * 1000 - m.durMs) : 0, s: r.syncedLyrics ? 0 : 1 }))
            .sort((a, b) => a.s - b.s || a.d - b.d);
          for (const { r, d } of ranked) { if (d > 6000) continue; res = fromRecord(r); if (res) break; }
        }
      } catch (_) { failed = true; }
    }
    // Fallback when LRCLIB has nothing or cannot be reached (it can be down, or blocked on some networks): lyrics.ovh gives plain,
    // not time-synced, lyrics. Nothing is remembered about a failed lookup, so the next play tries LRCLIB again.
    // Nothing on LRCLIB: your library on the computer may still have it (an .lrc file, or a song you synced on another phone).
    // (Skipped for 10 minutes after the computer did not answer, so songs without lyrics do not wait every time.)
    if (!res && !relayAlive() && Date.now() - relayQuietAt > 600_000) {
      try { res = fromRecord(await relayJson(`${LRC_HOST}/get?${q}`, 5000)); } catch (_) { /* no lyrics server running */ }
    }
    if (!res && artist) {
      try {
        const o = await getJson(`https://api.lyrics.ovh/v1/${encodeURIComponent(artist)}/${encodeURIComponent(title)}`);
        if (o && typeof o.lyrics === 'string' && o.lyrics.trim().length > 20) res = { synced: null, plain: o.lyrics.split(String.fromCharCode(13)).join('').trim(), source: 'lyrics.ovh' };
      } catch (_) { /* nothing more to try */ }
    }
    if (!res && failed) throw new Error('lyrics services unreachable');
    res = res || 'none';
    // Plain lyrics from the fallback are shown but not remembered, so the next play asks LRCLIB again and gets the time-synced ones.
    if (!(res !== 'none' && res.source)) memo.set(key, res);
    if (res !== 'none' && !res.source) remember(key, res);
    return res;
  })().finally(() => pending.delete(key));
  pending.set(key, p);
  return p;
}


// ---------------------------------------------------------------- colours from the cover
// Three colours for the backdrop, all from the cover's strongest hue: that hue, a close neighbour of it, and a deep tone of
// the other side, kept soft and dark so it never shouts. Grey covers get a neutral blue-grey so the page never goes flat.
const NEUTRAL = { g1: '62, 64, 84', g2: '36, 38, 56', g3: '26, 28, 40' };
const toCss = (c) => c.map((v) => Math.round(Math.max(0, Math.min(255, v)))).join(', ');
const boost = (c, peak) => { const k = peak / (Math.max(...c) || 1); return c.map((v) => v * k); };
function rgbHue(r, g, b) {
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  if (!d) return 0;
  const h6 = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return (h6 * 60 + 360) % 360;
}
function hsl(h, s, l) {
  h = ((h % 360) + 360) % 360;
  const k = (1 - Math.abs(2 * l - 1)) * s, x = k * (1 - Math.abs(((h / 60) % 2) - 1)), m = l - k / 2;
  const [r, g, b] = h < 60 ? [k, x, 0] : h < 120 ? [x, k, 0] : h < 180 ? [0, k, x] : h < 240 ? [0, x, k] : h < 300 ? [x, 0, k] : [k, 0, x];
  return [(r + m) * 255, (g + m) * 255, (b + m) * 255];
}
export function coverPalette(img) {
  try {
    const N = 28, cv = document.createElement('canvas');
    cv.width = cv.height = N;
    const cx = cv.getContext('2d', { willReadFrequently: true });
    cx.drawImage(img, 0, 0, N, N);
    const d = cx.getImageData(0, 0, N, N).data;
    const bins = Array.from({ length: 12 }, () => ({ w: 0, c: [0, 0, 0] }));
    const all = [0, 0, 0];
    for (let i = 0; i < d.length; i += 4) {
      const r = d[i], g = d[i + 1], b = d[i + 2], mx = Math.max(r, g, b), mn = Math.min(r, g, b);
      all[0] += r; all[1] += g; all[2] += b;
      const v = mx / 255, sat = mx ? (mx - mn) / mx : 0;
      if (v < 0.18 || sat < 0.22) continue;
      const dd = mx - mn;
      let hh = mx === r ? ((g - b) / dd) % 6 : mx === g ? (b - r) / dd + 2 : (r - g) / dd + 4;
      hh = (hh * 60 + 360) % 360;
      const bin = bins[Math.floor(hh / 30) % 12], w = sat * (0.4 + v);
      bin.w += w; bin.c[0] += r * w; bin.c[1] += g * w; bin.c[2] += b * w;
    }
    const n = d.length / 4;
    const mean = all.map((v) => v / n);
    const order = bins.map((b, i) => ({ ...b, i })).filter((b) => b.w > 0).sort((a, b) => b.w - a.w);
    if (!order.length || order[0].w < 3) return NEUTRAL;
    // One hue from the cover, then only neighbours of it, kept soft and dark: a calm analogous trio, never a loud contrast.
    const first = order[0], [r0, g0, b0] = first.c.map((v) => v / first.w);
    const hue = rgbHue(r0, g0, b0);
    return {
      g1: toCss(hsl(hue, 0.46, 0.28)),
      g2: toCss(hsl(hue + 24, 0.42, 0.21)),
      g3: toCss(hsl(hue - 20, 0.36, 0.14)),
    };
  } catch (_) { return null; }
}

// ---------------------------------------------------------------- the widget
const ico = {
  prev: '<svg viewBox="0 0 24 24"><path d="M6 5h2.4v14H6zM20 5.5v13a.8.8 0 0 1-1.25.66L9.6 12.66a.8.8 0 0 1 0-1.32l9.15-6.5A.8.8 0 0 1 20 5.5z"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M15.6 5H18v14h-2.4zM4 5.5v13a.8.8 0 0 0 1.25.66l9.15-6.5a.8.8 0 0 0 0-1.32l-9.15-6.5A.8.8 0 0 0 4 5.5z"/></svg>',
  play: '<svg class="i-play" viewBox="0 0 24 24"><path d="M7 4.6v14.8a1 1 0 0 0 1.5.86l12-7.4a1 1 0 0 0 0-1.72l-12-7.4A1 1 0 0 0 7 4.6z"/></svg>'
    + '<svg class="i-pause" viewBox="0 0 24 24"><rect x="5.5" y="4" width="4.4" height="16" rx="1.4"/><rect x="14.1" y="4" width="4.4" height="16" rx="1.4"/></svg>',
  // Spotify's lyrics glyph: a microphone leaning to the left
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><g transform="rotate(45 12 12)"><rect x="7.6" y="0.8" width="8.8" height="10.4" rx="4.4"/><path d="M7.6 5h8.8M7.6 8h8.8" stroke-width="1.4"/><rect x="9.8" y="12.6" width="4.4" height="9" rx="2.2"/></g></svg>',
  heart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20.4S3.6 15.2 3.6 9.2A4.6 4.6 0 0 1 12 6.6a4.6 4.6 0 0 1 8.4 2.6c0 6-8.4 11.2-8.4 11.2z"/></svg>',
  queue: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 6.5h12M3.5 12h7.5M3.5 17.5h7.5"/><path d="M15 12.6v6.8l5.6-3.4z" fill="currentColor"/></svg>',
  repeat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17 2.8l3.6 3.6L17 10"/><path d="M3.6 11V9.4a3 3 0 0 1 3-3h13.9"/><path d="M7 21.2l-3.6-3.6L7 14"/><path d="M20.4 13v1.6a3 3 0 0 1-3 3H3.5"/><path class="one" d="M11.1 10.6l1.5-1v5.4" stroke-width="1.6"/></svg>',
  speakerLo: '<svg viewBox="0 0 24 24"><path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/></svg>',
  speakerHi: '<svg viewBox="0 0 24 24"><path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M15 8.6a4.8 4.8 0 0 1 0 6.8M17.4 6a8.4 8.4 0 0 1 0 12" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
};

W.musicstage = {
  bare: true,
  needs: ['state', 'fast'],
  create(box, ctx) {
    box.classList.add('ms-root');
    box.innerHTML = `
      <div class="ms-bg"><img alt=""></div><div class="ms-veil"><i class="ms-g on"></i><i class="ms-g"></i></div>
      <div class="ms-stage">
        <div class="ms-glow"></div>
        <div class="ms-deck">
          <div class="ms-disc">
            <div class="ms-spin">
              <div class="ms-grooves"></div>
              <div class="ms-label"><img class="ms-art" alt=""><span class="ms-ph">♪</span></div>
              <i class="ms-hole"></i>
            </div>
            <div class="ms-sheen"></div>
          </div>
          <div class="ms-arm"><i class="ms-pivot"></i><i class="ms-bar"></i><i class="ms-head"></i></div>
        </div>
        <div class="ms-info">
          <div class="ms-source"></div>
          <div class="ms-title">${t('w.nothingPlaying')}</div>
          <div class="ms-artist">${t('w.startOnPc')}</div>
        </div>
        <div class="ms-lyrics" aria-live="off"><div class="ms-lines"></div><div class="ms-note"></div></div>
        <div class="ms-sync" hidden>
          <div class="ms-sy-head"><b>Sync lyrics</b><span class="ms-sy-count"></span><button class="ms-sy-x" aria-label="Close">✕</button></div>
          <div class="ms-sy-hint"></div>
          <div class="ms-sy-lines"><div class="ms-sy-prev"></div><div class="ms-sy-cur"></div><div class="ms-sy-next"></div></div>
          <div class="ms-sy-bar">
            <button class="ms-sy-btn" data-sy="restart">Start over</button>
            <button class="ms-sy-btn" data-sy="undo">Undo</button>
            <button class="ms-sy-btn main" data-sy="tap">Tap</button>
            <button class="ms-sy-btn main" data-sy="save" hidden>Save</button>
          </div>
        </div>
        <div class="ms-queue"><div class="ms-qlist"></div><div class="ms-note ms-qnote"></div></div>
        <div class="ms-dock">
          <div class="ms-prog"><span class="ms-pos">0:00</span><div class="ms-bar2"><div class="ms-fill"></div></div><span class="ms-dur">0:00</span></div>
          <div class="ms-ctl">
            <button class="ms-btn big" data-media="prev" aria-label="Previous">${ico.prev}</button>
            <button class="ms-btn big play" data-media="playpause" aria-label="Play/Pause">${ico.play}</button>
            <button class="ms-btn big" data-media="next" aria-label="Next">${ico.next}</button>
          </div>
          <div class="ms-tools">
            <button class="ms-ico" aria-label="Lyrics" data-act="lyrics">${ico.mic}</button>
            <button class="ms-ico" aria-label="Queue" data-act="queue">${ico.queue}</button>
            <button class="ms-ico ms-like" aria-label="Like" data-like>${ico.heart}</button>
            <button class="ms-ico ms-rep" aria-label="Repeat" data-repeat>${ico.repeat}</button>
          </div>
          <div class="ms-vol"><i class="lo">${ico.speakerLo}</i><input type="range" class="ms-volr" min="0" max="100" step="1" value="50"><i class="hi">${ico.speakerHi}</i></div>
        </div>
      </div>`;
    const q = (s) => box.querySelector(s);
    const art = q('.ms-art'), bg = q('.ms-bg img'), spin = q('.ms-spin'), vol = q('.ms-volr');
    const lines = q('.ms-lines'), note = q('.ms-note'), lyrics = q('.ms-lyrics');
    const fill = q('.ms-fill'), posEl = q('.ms-pos'), durEl = q('.ms-dur');
    let shownPos = '';
    let artId = -1, lyricKey = '', lyr = null, active = -1, view = store.get('ms-view', '');   // '', 'lyrics' or 'queue'
    let volTimer = 0, volumeRelease = 0, visible = true, raf = 0, angle = 0, omega = 0, last = 0, ro = null;
    // With the lyrics' controls hidden the page dots go too (same tap, as in Spotify); they come back with the controls,
    // when the view changes, or when another page is shown.
    const syncNav = () => document.body.classList.toggle('hide-dots', box.classList.contains('ms-bare') && visible);
    const paintView = () => {
      box.classList.toggle('lyr-on', !!view);          // either panel shrinks the record to the corner
      box.classList.toggle('show-queue', view === 'queue');
      if (view !== 'lyrics') box.classList.remove('ms-bare');
      syncNav();
      box.querySelectorAll('[data-act]').forEach((b) => b.classList.toggle('on', b.dataset.act === view));
    };
    paintView();

    // ---- layout: a tall (portrait) widget stacks the disc above the text
    const fit = () => box.classList.toggle('ms-tall', box.clientHeight > box.clientWidth * 1.05);
    if (window.ResizeObserver) { ro = new ResizeObserver(fit); ro.observe(box); }
    fit();
    window.addEventListener('resize', fit);


    // ---- breathing in time with the music: the PC's bass (from the spectrum the agent already analyses) gives the beat,
    // the median gap between bass hits gives the tempo (folded into 70-160 bpm), and the backdrop swells once per beat
    let beatDur = 0, lastOn = 0, ivs = [], hist = [];
    const setBeat = (ms) => { if (!beatDur || Math.abs(ms - beatDur) / beatDur > 0.06) { beatDur = ms; box.style.setProperty('--beat', ms + 'ms'); } };
    const onSpectrum = (e) => {
      const b = e.detail?.b;
      if (!b || !visible || !media?.playing) return;
      let bass = 0;
      for (let i = 6; i < 14; i++) bass += b[i];            // the low end: the first six bands sit below 40 Hz and stay empty
      bass /= 8;
      hist.push(bass); if (hist.length > 40) hist.shift();
      const avg = hist.reduce((a, c) => a + c, 0) / hist.length, now = performance.now();
      if (bass > avg * 1.25 + 5 && bass >= (hist[hist.length - 2] || 0) && now - lastOn > 300) {
        if (lastOn && now - lastOn < 1500) { ivs.push(now - lastOn); if (ivs.length > 10) ivs.shift(); }
        lastOn = now;
        if (ivs.length >= 4) {
          let ms = [...ivs].sort((x, y) => x - y)[ivs.length >> 1];
          while (ms < 375) ms *= 2;
          while (ms > 857) ms /= 2;
          setBeat(Math.round(ms));
        }
      }
    };
    window.addEventListener('phonebox-spectrum', onSpectrum);
    const keepCapture = setInterval(() => { if (visible && media?.playing && streaming()) api('/spectrum', 'GET', 1500).catch(() => {}); }, 2000);
    // ---- art
    // the backdrop: two layers that cross-fade, so a new song's colours melt in instead of snapping
    const layers = [...box.querySelectorAll('.ms-g')];
    let gSig = '';
    const paintBg = (pal) => {
      pal = pal || NEUTRAL;
      const sig = pal.g1 + '|' + pal.g2 + '|' + pal.g3;
      if (sig === gSig) return;
      gSig = sig;
      const next = layers.find((l) => !l.classList.contains('on')) || layers[0];
      next.style.setProperty('--g1', pal.g1); next.style.setProperty('--g2', pal.g2); next.style.setProperty('--g3', pal.g3);
      layers.forEach((l) => l.classList.toggle('on', l === next));
    };
    paintBg(null);
    art.addEventListener('load', () => { art.classList.add('on'); bg.classList.add('on'); setArtColor(averageColor(art)); paintBg(coverPalette(art)); });
    art.addEventListener('error', () => { art.classList.remove('on'); bg.classList.remove('on'); paintBg(null); });

    // ---- the record keeps its own angle so it spins up and winds down like a turntable instead of freezing
    const tickSpin = (now) => {
      raf = 0;
      if (!visible) { last = 0; return; }
      const dt = last ? Math.min(64, now - last) : 16;
      last = now;
      const target = media?.playing ? 36 : 0;               // degrees per second: a slow, calm turn (a real 33⅓ rpm record is 200)
      omega += (target - omega) * Math.min(1, dt / (target ? 700 : 1100));
      if (Math.abs(omega) < 0.05 && !target) omega = 0;
      angle = (angle + (omega * dt) / 1000) % 360;
      spin.style.transform = `rotate(${angle.toFixed(2)}deg)`;
      if (omega || target) raf = requestAnimationFrame(tickSpin);
      else last = 0;
    };
    const kick = () => { if (!raf && visible) raf = requestAnimationFrame(tickSpin); };
    if (window.IntersectionObserver) {
      new IntersectionObserver((e) => { visible = e[e.length - 1].isIntersecting; box.classList.toggle('ms-off', !visible); if (visible) kick(); syncNav(); }).observe(box);
    }

    // ---- controls
    box.querySelectorAll('[data-media]').forEach((btn) => btn.addEventListener('click', async () => {
      haptic();
      const action = btn.dataset.media;
      if (action === 'playpause' && media) {
        media.playing = !media.playing; media.at = performance.now(); media.playHold = { until: performance.now() + 8000, value: media.playing };
        box.classList.toggle('playing', media.playing); kick();
      }
      try {
        const res = await api('/media/' + action, 'POST');
        if (res && typeof res === 'object' && 'media' in res) setMediaState(res.media);
        invalidateDeckState(); emit('tick');
      } catch (_) {}
    }));
    // The views differ in layout (size and position of the record, title and controls). Animating left/top/width/height
    // re-runs layout every frame, which is what made this page stutter. Instead the new layout is applied at once and
    // each block is played from where it was to where it is with a transform (FLIP), which the GPU does on its own.
    const EASE = 'cubic-bezier(.22,.9,.24,1)';
    const moveFrom = (el, from, scale) => {
      if (!el.animate) return;
      const to = el.getBoundingClientRect();
      const dx = from.left - to.left, dy = from.top - to.top, sx = scale && to.width ? from.width / to.width : 1;
      if (!dx && !dy && sx === 1) return;
      el.animate([{ transformOrigin: '0 0', transform: `translate(${dx}px, ${dy}px) scale(${sx})` }, { transformOrigin: '0 0', transform: 'none' }], { duration: 420, easing: EASE });
    };
    const fadeIn = (el) => { if (el.animate) el.animate([{ opacity: 0, transform: 'translateY(10px)' }, { opacity: 1, transform: 'none' }], { duration: 320, easing: 'ease-out' }); };
    const deck = q('.ms-deck'), info = q('.ms-info'), dock = q('.ms-dock');
    const setView = (next) => {
      haptic();
      const deckFrom = deck.getBoundingClientRect();
      view = view === next ? '' : next; store.set('ms-view', view);
      paintView();
      moveFrom(deck, deckFrom, true); fadeIn(info); fadeIn(dock);
      if (view === 'lyrics') { active = -2; follow(true); }
      if (view === 'queue') loadQueue(true);
    };
    q('[data-act="lyrics"]').addEventListener('click', () => setView('lyrics'));
    q('[data-act="queue"]').addEventListener('click', () => setView('queue'));
    // Tap the empty space of the lyrics to hide the progress bar and controls (more room for the words), tap again to
    // bring them back, as in Spotify. A tap on a line itself still jumps to it.
    lyrics.addEventListener('click', (e) => {
      const ln = e.target.closest('.ms-line');
      if (ln && !ln.classList.contains('now')) return;   // another line: jump to it (handled on the line)
      haptic();
      box.classList.toggle('ms-bare');
      syncNav();
      setTimeout(() => follow(true), 60);
      setTimeout(() => follow(true), 420);
    });
    // ---- like: saves the playing Spotify track to Liked Songs (the agent's "favorite" action)
    const like = q('[data-like]');
    const likedIds = new Set(store.get('ms-liked', []));
    let curId = null;
    const paintLike = () => {
      const on = !!curId && likedIds.has(curId);
      like.classList.toggle('liked', on);
      like.setAttribute('aria-pressed', String(on));
      like.setAttribute('aria-label', on ? 'Liked' : 'Like');
      like.disabled = media?.app !== 'Spotify';
    };
    async function refreshCurrent() {
      try { const d = await api('/controls/spotify/state', 'GET', 15000); curId = d.connected ? d.current?.id || null : null; } catch (_) { curId = null; }
      paintLike();
    }
    like.addEventListener('click', async (e) => {
      e.stopPropagation(); haptic();
      if (!curId) await refreshCurrent();
      if (!curId) { toast('Spotify is not connected yet: PhoneBox settings → Control Deck → Spotify connection', 'err'); return; }
      if (likedIds.has(curId)) { toast('Already in Liked Songs. Remove it from the Spotify app.'); return; }
      like.classList.add('pop');
      try {
        await integrationCommand('spotify/action/favorite', {});
        likedIds.add(curId); store.set('ms-liked', [...likedIds].slice(-300));
        toast('Added to Liked Songs', 'ok');
      } catch (_) { toast('Could not add to Liked Songs', 'err'); }
      setTimeout(() => like.classList.remove('pop'), 500);
      paintLike();
    });
    // ---- repeat: the computer's media session (Spotify's desktop app answers it): off -> all -> one -> off
    const repBtn = q('[data-repeat]');
    let repMode = 'None', repCan = false, repId = null, repAt = 0;
    const REPEAT_NEXT = { None: 2, List: 1, Track: 0 };      // Windows' modes: 0 none, 1 track, 2 list
    const paintRep = () => {
      repBtn.classList.toggle('on', repMode !== 'None');
      repBtn.classList.toggle('one', repMode === 'Track');
      repBtn.disabled = !repCan;
      const word = repMode === 'Track' ? 'Repeat one' : repMode === 'List' ? 'Repeat all' : 'Repeat off';
      repBtn.setAttribute('aria-label', word); repBtn.setAttribute('aria-pressed', String(repMode !== 'None'));
    };
    async function refreshRepeat(force) {
      if (!force && performance.now() - repAt < 8000) return;
      repAt = performance.now();
      try {
        const list = (await deckState(force)).media || [];
        const p = list.find((x) => /spotify/i.test(x.name || '')) || list.find((x) => x.playing) || list[0];
        repId = p?.id || null; repCan = !!p?.canRepeat; repMode = p?.repeat || 'None';
      } catch (_) { repCan = false; }
      paintRep();
    }
    repBtn.addEventListener('click', async (e) => {
      e.stopPropagation(); haptic();
      if (!repId) await refreshRepeat(true);
      if (!repId || !repCan) { toast('The player on the computer does not allow repeat from here', 'err'); return; }
      const value = REPEAT_NEXT[repMode] ?? 2, before = repMode;
      repMode = value === 2 ? 'List' : value === 1 ? 'Track' : 'None'; paintRep();
      try {
        await deckCommand('media', { id: repId, op: 'repeat', value });
        toast(repMode === 'Track' ? 'Repeat one' : repMode === 'List' ? 'Repeat all' : 'Repeat off', 'ok');
        repAt = performance.now();
      } catch (_) { repMode = before; paintRep(); toast('Could not change repeat', 'err'); refreshRepeat(true); }
    });
    paintRep();
    // tap the record to flip between it and the last panel
    q('.ms-deck').addEventListener('click', () => setView(view ? view : 'lyrics'));
    q('.ms-bar2').addEventListener('click', async (e) => {
      if (!media || !media.durMs || !media.canSeek) return;
      const r = e.currentTarget.getBoundingClientRect();
      const ms = Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * media.durMs);
      haptic(); media.posMs = ms; media.at = performance.now();
      try { await api('/media/seek?ms=' + ms, 'POST'); } catch (_) {}
    });
    const paintVol = (v) => vol.style.setProperty('--p', v + '%');
    vol.addEventListener('input', () => {
      clearTimeout(volumeRelease); setVolDragging(vol, true); paintVol(vol.value);
      clearTimeout(volTimer); volTimer = setTimeout(() => api('/volume?level=' + vol.value, 'POST').catch(() => {}), 120);
    });
    vol.addEventListener('change', () => { clearTimeout(volumeRelease); volumeRelease = setTimeout(() => setVolDragging(vol, false), 600); });
    vol.addEventListener('pointercancel', () => { clearTimeout(volTimer); setVolDragging(vol, false); });

    // ---- lyrics
    const showNote = (text) => { lines.replaceChildren(); note.textContent = text || ''; lyrics.classList.toggle('empty', !!text); };
    const buildLines = () => {
      active = -2;
      if (lyr === 'none' || !lyr) return showNote(lyr === 'none' ? 'No lyrics for this track' : '');
      note.textContent = ''; lyrics.classList.remove('empty');
      lyrics.classList.toggle('plain', !lyr.synced);
      if (lyr.synced) {
        lines.replaceChildren(...lyr.synced.map((l, i) => {
          const d = l.words ? h('div', 'ms-line words', ...l.words.map((w) => h('span', 'ms-w', w.w + ' '))) : h('div', 'ms-line', l.text || '♪');
          if (!l.text) d.classList.add('gap');
          d.addEventListener('click', async (e) => {
            if (d.classList.contains('now')) return;   // the line being sung: the tap hides/shows the controls instead
            e.stopPropagation();
            if (!media?.canSeek) return;
            haptic(); media.posMs = l.t; media.at = performance.now();
            try { await api('/media/seek?ms=' + Math.round(l.t), 'POST'); } catch (_) {}
          });
          return d;
        }), footer());
      } else {
        lines.replaceChildren(...(lyr.source ? [h('div', 'ms-src', 'Not time-synced: the synced-lyrics service (lrclib.net) could not be reached from this phone.')] : []),
          syncButton('Sync these lyrics', 'ms-syncbtn top'), h('div', 'ms-plain', lyr.plain), footer());
        lines.style.transform = '';
      }
    };
    // where the lyrics came from, and a way to (re)time them
    const ORIGIN = { user: 'Synced by you', file: 'From your lyrics library', lrclib: 'Lyrics from LRCLIB', 'lyrics.ovh': 'Lyrics from lyrics.ovh' };
    const syncButton = (label, cls) => {
      const b = h('button', cls || 'ms-syncbtn', label);
      b.type = 'button';
      b.addEventListener('click', (e) => { e.stopPropagation(); openSync(); });
      return b;
    };
    const footer = () => h('div', 'ms-lfoot', h('span', null, ORIGIN[lyr.source || lyr.origin] || ''), syncButton(lyr.synced ? 'Sync again' : 'Sync these lyrics'));
    const follow = (force) => {
      if (!lyr || lyr === 'none' || !lyr.synced || !media) return;
      const pos = media.posMs + (media.playing ? performance.now() - media.at : 0) + 250; // a hair early reads better
      let i = -1;
      const L = lyr.synced;
      let lo = 0, hi = L.length - 1;
      while (lo <= hi) { const mid = (lo + hi) >> 1; if (L[mid].t <= pos) { i = mid; lo = mid + 1; } else hi = mid - 1; }
      const cur = L[i];
      if (cur && cur.words && lines.children[i]) {
        const spans = lines.children[i].children;
        for (let k = 0; k < spans.length && k < cur.words.length; k++) spans[k].classList.toggle('sung', cur.words[k].t <= pos);
      }
      if (i === active && !force) return;
      const prev = active;
      active = i;
      const kids = lines.children;
      // lines further than 6 from both the old and the new position are already at their dimmest: leave them alone
      const full = force || prev < -1;
      const from = full ? 0 : Math.max(0, Math.min(prev, i) - 6), to = full ? kids.length - 1 : Math.min(kids.length - 1, Math.max(prev, i) + 6);
      for (let k = from; k <= to; k++) {
        const d = k - i;
        kids[k].classList.toggle('now', d === 0);
        kids[k].style.setProperty('--ld', Math.min(5, Math.abs(d)));
      }
      const el = kids[Math.max(0, i)];
      if (!el) return;
      const view = lyrics.clientHeight;
      const y = el.offsetTop + el.offsetHeight / 2 - view * 0.34;
      lines.style.transform = `translateY(${-Math.max(0, y)}px)`;
    };

    // ---- sync editor: tap once when each line starts, while the song plays. The tap is taken a little early (people tap late).
    const sy = q('.ms-sync'), syCur = q('.ms-sy-cur'), syPrev = q('.ms-sy-prev'), syNext = q('.ms-sy-next');
    const syHint = q('.ms-sy-hint'), syCount = q('.ms-sy-count');
    const REACTION = 180;
    let syLines = [], syTimes = [], syFor = '';
    const nowPos = () => (media ? media.posMs + (media.playing ? performance.now() - media.at : 0) : 0);
    const paintSync = () => {
      const n = syTimes.length, done = n >= syLines.length;
      syPrev.textContent = n ? syLines[n - 1] : '';
      syCur.textContent = done ? 'All lines are timed' : syLines[n];
      syNext.textContent = done ? '' : syLines[n + 1] || '';
      syCount.textContent = `${n} / ${syLines.length}`;
      syHint.textContent = done ? 'Save keeps them on this phone and in your lyrics library on the computer.'
        : n ? 'Tap the moment the big line starts.' : (media?.canSeek ? 'Start over plays the song from the beginning. ' : 'Play the song from the beginning. ') + 'Then tap the moment the big line starts.';
      q('[data-sy="tap"]').hidden = done;
      q('[data-sy="save"]').hidden = !done;
      q('[data-sy="undo"]').disabled = !n;
    };
    const openSync = () => {
      const m = D.state?.media;
      if (!m || !lyr || lyr === 'none') return;
      syLines = lyr.synced ? lyr.synced.map((l) => l.text).filter(Boolean) : String(lyr.plain || '').split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
      if (!syLines.length) return;
      haptic();
      syTimes = []; syFor = lyricKey;
      sy.hidden = false; box.classList.add('ms-syncing');
      paintSync();
    };
    const closeSync = () => { sy.hidden = true; box.classList.remove('ms-syncing'); syTimes = []; };
    const seekTo = async (ms) => {
      if (!media?.canSeek) return;
      media.posMs = Math.max(0, ms); media.at = performance.now();
      try { await api('/media/seek?ms=' + Math.round(Math.max(0, ms)), 'POST'); } catch (_) {}
    };
    q('.ms-sy-x').addEventListener('click', (e) => { e.stopPropagation(); haptic(); closeSync(); });
    sy.addEventListener('click', (e) => e.stopPropagation());
    q('[data-sy="restart"]').addEventListener('click', () => { haptic(); syTimes = []; paintSync(); seekTo(0); });
    q('[data-sy="undo"]').addEventListener('click', () => {
      if (!syTimes.length) return;
      haptic();
      const t0 = syTimes.pop();
      paintSync();
      seekTo(t0 - 3000);                               // back a little before that line, to tap it again
    });
    // pointerdown, not click: a tap counts the moment the finger lands
    q('[data-sy="tap"]').addEventListener('pointerdown', (e) => {
      e.preventDefault();
      if (!media?.playing) { toast('Play the song first', 'err'); return; }
      if (syTimes.length >= syLines.length) return;
      const t = Math.max(0, nowPos() - REACTION);
      if (syTimes.length && t <= syTimes[syTimes.length - 1]) return;   // a double tap
      haptic();
      syTimes.push(t);
      paintSync();
    });
    q('[data-sy="save"]').addEventListener('click', async () => {
      const m = D.state?.media;
      if (!m || syFor !== lyricKey) { toast('The song changed: sync it again', 'err'); closeSync(); return; }
      haptic();
      const synced = syLines.map((text, i) => ({ t: syTimes[i], text }));
      lyr = { synced, plain: null, origin: 'user' };
      closeSync(); buildLines(); follow(true);
      toast('Synced lyrics saved', 'ok');
      await saveSynced(m, synced);
      if (store.get('lrc:outbox', []).length) toast('Kept on this phone; the computer gets them when its lyrics server runs');
    });

    // ---- queue (Spotify, through the agent's Control Deck integration)
    const qlist = q('.ms-qlist'), qnote = q('.ms-qnote');
    let qAt = 0, qBusy = false, qSig = '', likeFor = null;
    const SPOTIFY_COVER = /^https:\/\/i\.scdn\.co\/image\/[A-Za-z0-9]+$/;
    async function loadQueue(force) {
      if (qBusy || (!force && performance.now() - qAt < 5000)) return;
      qBusy = true; qAt = performance.now();
      try {
        const data = await api('/controls/spotify/state', 'GET', 15000);
        const sig = JSON.stringify(data);
        if (sig === qSig && !force) return;
        qSig = sig;
        if (!data.connected) { qlist.replaceChildren(); qnote.textContent = 'Spotify is not connected to PhoneBox yet.\nOn your computer: PhoneBox settings → Control Deck → Spotify connection.'; return; }
        if (!data.queue?.length) { qlist.replaceChildren(); qnote.textContent = 'Nothing queued'; return; }
        qnote.textContent = '';
        qlist.replaceChildren(h('div', 'ms-qhead', 'Next in queue'), ...data.queue.map((item) => {
          const cover = h('span', 'ms-qcover');
          if (SPOTIFY_COVER.test(item.image || '')) { const im = h('img'); im.alt = ''; im.referrerPolicy = 'no-referrer'; im.onerror = () => im.remove(); im.src = item.image; cover.append(im); }
          const b = h('button', 'ms-qitem', cover, h('span', 'ms-qtxt', h('b', null, item.name || ''), h('small', null, item.artist || '')));
          b.type = 'button';
          b.addEventListener('click', async () => { haptic(); try { await integrationCommand('spotify/action/play-queued', { id: item.id }); qAt = 0; loadQueue(true); } catch (_) {} });
          return b;
        }));
      } catch (e) { qlist.replaceChildren(); qnote.textContent = 'Queue unavailable'; }
      finally { qBusy = false; }
    }

    const syncLyrics = (m) => {
      const key = m ? `${m.title}|${m.artist}|${m.durMs}` : '';
      if (key === lyricKey) return;
      if (key !== syFor && !sy.hidden) closeSync();
      lyricKey = key; lyr = null; active = -2; lines.style.transform = ''; ivs = []; hist = []; lastOn = 0; beatDur = 0; box.style.removeProperty('--beat');
      if (!m) return showNote('');
      if (m.app === 'Internet Radio') { lyr = 'none'; return showNote('Live radio'); }
      showNote('');
      loadLyrics(m).then((res) => { if (key !== lyricKey) return; lyr = res; buildLines(); follow(true); }, () => {
        if (key !== lyricKey) return; lyr = 'none'; buildLines();
      });
    };

    return {
      update(kind) {
        if (kind === 'fast') {
          if (!media) return;
          if (media.durMs > 0) {
            const pos = Math.min(media.durMs, media.posMs + (media.playing ? performance.now() - media.at : 0));
            fill.style.transform = `scaleX(${pos / media.durMs})`;
            const a1 = fmtTime(pos);
            if (a1 !== shownPos) { shownPos = a1; posEl.textContent = a1; durEl.textContent = '-' + fmtTime(media.durMs - pos); }
          } else if (media.app === 'Internet Radio') {
            fill.style.transform = media.playing ? 'scaleX(1)' : 'scaleX(0)';
            const a2 = fmtTime(Math.max(0, (media.posMs || 0) + (media.playing ? performance.now() - media.at : 0)));
            if (a2 !== shownPos) { shownPos = a2; posEl.textContent = a2; }
          }
          if (view === 'lyrics') follow(false);
          if (view === 'queue') loadQueue(false);
          return;
        }
        fit();
        refreshRepeat(false);
        const m = D.state?.media, a = D.state?.audio;
        vol.disabled = (!a || a.canControl === false);
        box.classList.toggle('volume-unavailable', vol.disabled);
        if (a && !volDragging) { vol.value = a.volume; paintVol(a.volume); }
        box.classList.toggle('idle', !m);
        box.classList.toggle('playing', !!(media ? media.playing : m?.playing));   // the held state, not the raw sample
        kick();
        if (!m) {
          q('.ms-title').textContent = t('w.nothingPlaying');
          q('.ms-artist').textContent = t('w.pressToResume');
          q('.ms-source').textContent = '';
          fill.style.transform = 'scaleX(0)'; shownPos = ''; posEl.textContent = '0:00'; durEl.textContent = '0:00';
          if (artId !== 0) { artId = 0; art.classList.remove('on'); bg.classList.remove('on'); setArtColor(null); paintBg(null); }
          syncLyrics(null);
          return;
        }
        q('.ms-source').textContent = m.app || 'Media';
        q('.ms-title').textContent = m.title || 'Unknown track';
        q('.ms-artist').textContent = [m.artist, m.album].filter(Boolean).join(' — ') || '—';
        if (m.app === 'Internet Radio' && !(m.durMs > 0)) q('.ms-dur').textContent = m.playing ? 'LIVE' : '0:00';
        if (m.artId !== artId) {
          artId = m.artId;
          if (m.artId) { art.src = bg.src = `${API}/art?id=${m.artId}`; }
          else { art.classList.remove('on'); bg.classList.remove('on'); setArtColor(null); paintBg(null); }
        }
        if (m.title !== likeFor) { likeFor = m.title; curId = null; paintLike(); repAt = 0; refreshRepeat(true); if (m.app === 'Spotify') refreshCurrent(); }
        syncLyrics(m);
      },
      destroy() { window.removeEventListener('phonebox-spectrum', onSpectrum); clearInterval(keepCapture); document.body.classList.remove('hide-dots'); clearTimeout(volTimer); clearTimeout(volumeRelease); setVolDragging(vol, false); if (raf) cancelAnimationFrame(raf); ro?.disconnect(); window.removeEventListener('resize', fit); },
    };
  },
};
