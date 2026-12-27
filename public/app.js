'use strict';
const $ = id => document.getElementById(id);
const video = $('video');
const LANG = { ja: '日本語', en: '英語', fr: 'フランス語', de: 'ドイツ語', es: 'スペイン語', it: 'イタリア語', zh: '中国語', ko: '韓国語' };
let discs = [], hls = null, cur = null, serial = 0, hideTimer = 0, dragging = false, retries = 0;

const fmt = s => {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0');
};
async function api(url, body) {
  const r = await fetch(url, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || 'サーバーエラー (' + r.status + ')');
  return j;
}
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 保存できなくても再生は続ける */ } },
};
const resumeKey = c => 'pos:' + c.disc.label + ':' + c.disc.type + ':' + c.title;

function el(tag, text, cls) { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; }
let shown = '';
async function loadDiscs(mode) {
  const quiet = mode === 'quiet';
  if (!quiet) { shown = ''; $('message').textContent = 'ディスクを読み込んでいます…'; }
  try {
    const next = await api('/api/discs' + (mode === 'force' ? '?force' : ''));
    if (cur || (quiet && JSON.stringify(next) === shown)) return;
    discs = next; shown = JSON.stringify(next);
    $('message').textContent = discs.length ? '' : '光学ドライブが見つかりません。';
  } catch (e) { if (cur) return; discs = []; shown = ''; $('message').textContent = '読み込めませんでした: ' + e.message; }
  $('discs').replaceChildren(...discs.map(d => {
    const box = el('section', '', 'disc');
    const kind = { dvd: 'DVD', bluray: 'Blu-ray', none: 'ディスクなし', other: '動画ディスクではありません', error: '読み取りエラー: ' + d.error }[d.type];
    box.append(el('h2', d.label || d.drive + ': ドライブ'), el('p', d.drive + ': ・ ' + kind));
    const list = el('div', '', 'titles');
    if (d.type === 'bluray') {
      const b = el('button', '本編を再生', 'main'); b.onclick = () => open(d, 0); list.append(b);
    }
    const shorts = el('div', '', 'titles');
    const longest = Math.max(0, ...d.titles.map(t => t.duration));
    for (const t of d.titles) {
      const at = store.get('pos:' + d.label + ':dvd:' + t.n, 0);
      const b = el('button', 'タイトル ' + t.n + ' (' + fmt(t.duration) + ')' + (at ? ' — ' + fmt(at) + ' から続き' : ''), t.duration === longest ? 'main' : '');
      b.onclick = () => open(d, t.n);
      // 警告・ロゴ・予告などの短いタイトルは畳んでおく
      (t.duration < 120 && t.duration < longest ? shorts : list).append(b);
    }
    box.append(list);
    if (shorts.childElementCount) { const x = el('details'); x.append(el('summary', '短い映像 (警告・ロゴ・予告など)'), shorts); box.append(x); }
    if (d.type !== 'none') {
      const x = el('button', '取り出す', 'eject');
      x.onclick = async () => {
        x.disabled = true; $('message').textContent = '取り出しています…';
        try { await api('/api/eject', { drive: d.drive }); await loadDiscs('force'); } catch (e) { x.disabled = false; $('message').textContent = e.message; }
      };
      box.append(x);
    }
    return box;
  }));
}

function open(disc, title) {
  const t = disc.titles.find(x => x.n === title);
  const ja = t && t.audio.find(a => a.lang === 'ja');
  cur = { disc, title, info: t || null, duration: t ? t.duration : 0, offset: 0, audio: ja ? ja.index : t && t.audio.length ? 0 : null, sub: null };
  $('quality').value = store.get('quality', 'mid');
  $('home').hidden = true; $('player').hidden = false;
  fillOptions(); wake();
  play(store.get(resumeKey(cur), 0));
}
function options(select, list, value) {
  select.replaceChildren(...list.map(([v, text]) => { const o = el('option', text); o.value = v; return o; }));
  select.value = String(value);
}
function fillOptions() {
  const i = cur.info || { audio: [], subs: [], chapters: [] };
  const lang = x => LANG[x.lang] || x.lang || '言語不明';
  options($('audio'), i.audio.length ? i.audio.map(a => [a.index, (a.index + 1) + ': ' + lang(a) + (a.channels ? ' ' + a.codec + ' ' + (a.channels > 2 ? a.channels - 1 + '.1' : a.channels) + 'ch' : '')]) : [['', '自動']], cur.audio ?? (i.audio.length ? 0 : ''));
  options($('sub'), [['', 'なし'], ...i.subs.map(s => [s.index, (s.index + 1) + ': ' + lang(s)])], cur.sub ?? '');
  options($('chapter'), i.chapters.length ? i.chapters.map((c, n) => [n, (n + 1) + ' (' + fmt(c) + ')']) : [['', '—']], i.chapters.length ? 0 : '');
  const titles = cur.disc.type === 'dvd' ? cur.disc.titles.map(t => [t.n, t.n + ' (' + fmt(t.duration) + ')'])
    : [[0, '本編 (自動)'], ...Array.from({ length: cur.titleCount || 0 }, (_, n) => [n + 1, String(n + 1)])];
  options($('title'), titles, cur.title);
}

const now = () => (cur ? cur.offset + (video.currentTime || 0) : 0);
const overlay = t => { $('overlay').textContent = t; };
function detach() { if (hls) { hls.destroy(); hls = null; } video.removeAttribute('src'); video.load(); }

async function play(time) {
  const mine = ++serial, c = cur;
  detach();
  c.offset = time; c.loading = true;
  overlay('ディスクを読み込んでいます…');
  try {
    const r = await api('/api/play', { drive: c.disc.drive, title: c.title, time, audio: c.audio ?? undefined, sub: c.sub ?? undefined, quality: $('quality').value, deint: $('deint').value });
    if (mine !== serial) return;
    c.offset = r.time;
    for (;;) {
      const s = await api('/api/status');
      if (mine !== serial) return;
      if (!s.active || s.id !== r.id) throw new Error('別の再生が始まったため停止しました。');
      if (s.error) throw new Error(s.error);
      if (s.ready) { applyInfo(s); break; }
      await new Promise(f => setTimeout(f, 400));
      if (mine !== serial) return;
    }
    attach('/hls/' + r.id + '/index.m3u8', mine);
  } catch (e) { if (mine === serial) { c.loading = false; overlay(e.message); wake(); } }
}
function applyInfo(s) {
  if (s.duration) cur.duration = s.duration;
  if (cur.disc.type === 'bluray') {
    cur.info = { audio: s.audio || [], subs: s.subs || [], chapters: [] };
    cur.titleCount = s.titles || 0;
    fillOptions();
  }
}
function attach(url, mine) {
  if (!Hls.isSupported()) { overlay('このブラウザーは再生に対応していません。Chromium を使ってください。'); return; }
  hls = new Hls({ startPosition: 0, liveSyncDurationCount: 3, liveMaxLatencyDurationCount: Infinity, maxLiveSyncPlaybackRate: 1,
    maxBufferLength: 40, maxMaxBufferLength: 60, backBufferLength: 60 });
  hls.on(Hls.Events.ERROR, (_, d) => {
    if (!d.fatal || mine !== serial) return;
    if (d.type === Hls.ErrorTypes.MEDIA_ERROR && retries++ < 2) return hls.recoverMediaError();
    if (retries++ < 4) return play(now());
    overlay('再生が止まりました (' + d.details + ')。再生ボタンでやり直せます。');
    cur.failed = true; detachKeepPosition(); wake();
  });
  const begin = () => video.play().catch(e => {
    if (mine !== serial || e.name === 'AbortError') return; // 読み込み直しによる中断は canplay で再試行
    cur.autoplay = false; overlay('再生ボタンを押してください'); wake();
  });
  cur.autoplay = true;
  hls.on(Hls.Events.MANIFEST_PARSED, begin);
  video.oncanplay = () => { if (cur?.autoplay && video.paused) begin(); };
  hls.loadSource(url); hls.attachMedia(video);
}
function detachKeepPosition() { const t = now(); serial++; detach(); cur.offset = t; }

function seekTo(t) {
  t = Math.min(Math.max(0, t), Math.max(0, cur.duration - 3));
  const local = t - cur.offset, end = video.seekable.length ? video.seekable.end(video.seekable.length - 1) : 0;
  // 変換済みで消されていない範囲ならそのまま移動し、それ以外はディスク側で頭出しする
  if (hls && local >= 0 && local < end - 4 && local > video.currentTime - 60) { video.currentTime = local; return; }
  play(t);
}
async function leave() {
  save(); serial++; detach(); cur = null;
  if (document.fullscreenElement) document.exitFullscreen();
  $('player').hidden = true; $('home').hidden = false;
  await api('/api/stop', {}).catch(() => {});
  loadDiscs();
}
function save() {
  if (!cur || !hls || !video.currentTime) return;
  const t = now();
  store.set(resumeKey(cur), t > 15 && t < cur.duration - 60 ? Math.floor(t) : 0);
}
function toggle() {
  if (!cur) return;
  if (cur.failed) { cur.failed = false; retries = 0; play(cur.offset); return; }
  cur.autoplay = false;
  video.paused ? video.play().catch(() => {}) : video.pause();
}
function wake() {
  $('player').classList.remove('quiet'); clearTimeout(hideTimer);
  hideTimer = setTimeout(() => { if (!video.paused && !dragging && document.activeElement?.tagName !== 'SELECT') $('player').classList.add('quiet'); }, 4000);
}
const chapterAt = t => (cur.info ? cur.info.chapters : []).findLastIndex(c => c <= t + 0.5);

$('reload').onclick = () => loadDiscs('force');
$('deint').value = store.get('deint', 'auto');
$('deint').onchange = e => { store.set('deint', e.target.value); e.target.blur(); play(now()); };
setInterval(() => { if (!cur && !document.hidden) loadDiscs('quiet'); }, 15000); // ディスクの入れ替えを自動で反映
$('back').onclick = leave;
$('toggle').onclick = toggle;
video.onclick = () => { if ($('player').classList.contains('quiet')) wake(); else toggle(); };
document.querySelectorAll('[data-skip]').forEach(b => { b.onclick = () => seekTo(now() + Number(b.dataset.skip)); });
$('prev').onclick = () => { const c = cur.info?.chapters || [], i = chapterAt(now()); seekTo(c.length ? c[Math.max(0, now() - c[i] > 5 ? i : i - 1)] : 0); };
$('next').onclick = () => { const c = cur.info?.chapters || [], n = c[chapterAt(now()) + 1]; if (n !== undefined) seekTo(n); };
$('full').onclick = () => (document.fullscreenElement ? document.exitFullscreen() : $('player').requestFullscreen().catch(() => {}));
$('seek').oninput = () => { dragging = true; $('now').textContent = fmt($('seek').value); };
$('seek').onchange = () => { dragging = false; seekTo(Number($('seek').value)); };
$('chapter').onchange = e => { seekTo(cur.info.chapters[Number(e.target.value)]); e.target.blur(); };
const num = v => (v === '' ? null : Number(v));
$('audio').onchange = e => { cur.audio = num(e.target.value); e.target.blur(); play(now()); };
$('sub').onchange = e => { cur.sub = num(e.target.value); e.target.blur(); play(now()); };
$('quality').onchange = e => { store.set('quality', e.target.value); e.target.blur(); play(now()); };
$('title').onchange = e => { save(); const d = cur.disc, q = Number(e.target.value); e.target.blur(); open(d, q); };
$('volume').value = store.get('volume', 1); video.volume = $('volume').value;
$('volume').oninput = e => { video.volume = e.target.value; store.set('volume', Number(e.target.value)); };
for (const ev of ['pointermove', 'pointerdown', 'keydown']) $('player').addEventListener(ev, wake);
document.addEventListener('keydown', e => {
  if (!cur || /^(SELECT|INPUT|BUTTON)$/.test(e.target.tagName)) return;
  const f = { ' ': toggle, ArrowLeft: () => seekTo(now() - 10), ArrowRight: () => seekTo(now() + 30), f: $('full').onclick }[e.key];
  if (f) { e.preventDefault(); f(); }
});
video.addEventListener('playing', () => { if (cur) { cur.loading = false; cur.autoplay = false; } overlay(''); $('toggle').textContent = '一時停止'; wake(); });
video.addEventListener('pause', () => { $('toggle').textContent = '再生'; save(); wake(); });
video.addEventListener('waiting', () => { if (hls) overlay('読み込み中…'); });
video.addEventListener('canplay', () => { if (hls && !cur.loading) overlay(''); });
video.addEventListener('ended', () => {
  const edge = (cur.info?.starts || []).find(x => x > cur.offset + 5 && Math.abs(x - now()) < 10);
  if (edge !== undefined && edge < cur.duration - 20) { play(edge); return; } // 話の境目など、ディスクの区切り store.set(resumeKey(cur), 0); overlay('再生が終わりました'); wake(); });
setInterval(() => {
  if (!cur) return;
  const t = now();
  if (!dragging) { $('seek').max = Math.floor(cur.duration) || 1; $('seek').value = t; $('now').textContent = fmt(t); }
  $('total').textContent = fmt(cur.duration);
  $('toggle').textContent = video.paused && !cur.autoplay && !cur.loading ? '再生' : '一時停止';
  const i = chapterAt(t);
  if (i >= 0 && document.activeElement !== $('chapter')) $('chapter').value = i;
}, 500);
setInterval(() => { save(); if (video.currentTime > 60) retries = 0; }, 10000);
loadDiscs();
