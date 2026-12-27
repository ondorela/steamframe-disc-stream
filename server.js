'use strict';
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { spawn, execFile } = require('child_process');
const { readDvd, timeToPosition } = require('./dvd');

const CONFIG = path.join(__dirname, 'config.json');
if (!fs.existsSync(CONFIG)) { console.error('config.json がありません。config.example.json を config.json という名前でコピーして、Steam Frame の IP アドレスを書いてください。'); process.exit(3); }
const config = JSON.parse(fs.readFileSync(CONFIG, 'utf8').trim()); // trim は先頭の BOM も取り除く
const PORT = Number(process.env.PORT || config.port);
const SELF = Object.values(os.networkInterfaces()).flat().map(a => a.address); // この PC 自身
const ALLOW = new Set(['127.0.0.1', '::1', ...SELF, ...config.allow, ...(process.env.ALLOW || '').split(',').filter(Boolean)]);
const VLC_PORT = PORT + 1;
const TMP = path.join(os.tmpdir(), 'disc-stream');
const SEG = 2;                 // 1 セグメントの秒数
const AHEAD_MAX = 45;          // これ以上先まで変換したら VLC を一時停止
const AHEAD_MIN = 20;          // ここまで減ったら再開
const KEEP_BEHIND = 60;        // 視聴済みセグメントを残す数
const IDLE_MS = 10 * 60 * 1000;
const QUALITY = {
  low: { kbps: 2000, maxheight: 720 },
  mid: { kbps: 5000 },
  high: { kbps: 10000 },
  max: { kbps: 20000 },
};

const sleep = ms => new Promise(r => setTimeout(r, ms));
class UserError extends Error {}

// ---- ディスク -------------------------------------------------------------
let discs = [];
function listDrives() {
  const cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; ConvertTo-Json -Compress @(Get-CimInstance Win32_CDROMDrive | Select-Object Drive,MediaLoaded,VolumeName,Size)";
  return new Promise((res, rej) => execFile('powershell.exe', ['-NoProfile', '-Command', cmd], { windowsHide: true, encoding: 'utf8' },
    (e, out) => { try { e ? rej(e) : res(JSON.parse(out || '[]')); } catch (x) { rej(x); } }));
}
let scanned = '';
async function scan(force) {
  const drives = await listDrives();
  const key = JSON.stringify(drives);
  if (!force && key === scanned) return discs; // ディスクが変わっていなければ読み直さない
  const found = [];
  for (const d of drives) {
    if (!/^[A-Z]:$/.test(d.Drive || '')) continue;
    const disc = { drive: d.Drive[0], label: d.VolumeName || '', type: 'none', titles: [] };
    const root = d.Drive + '/';
    if (d.MediaLoaded) {
      try {
        if (fs.existsSync(root + 'BDMV/index.bdmv')) disc.type = 'bluray';
        else if (fs.existsSync(root + 'VIDEO_TS/VIDEO_TS.IFO')) { disc.titles = readDvd(root); disc.type = 'dvd'; }
        else disc.type = 'other';
      } catch (e) { disc.type = 'error'; disc.error = e.message; }
    }
    found.push(disc);
  }
  scanned = found.some(d => d.type === 'error') ? '' : key;
  return (discs = found);
}
function eject(drive) {
  // 光学ドライブとして見つかったものだけを対象にする
  if (!discs.some(d => d.drive === drive)) throw new UserError('ドライブが見つかりません。');
  const cmd = "$i=(New-Object -ComObject Shell.Application).Namespace(17).ParseName('" + drive + ":\\'); $i.InvokeVerb('Eject'); Start-Sleep 3";
  return new Promise((res, rej) => execFile('powershell.exe', ['-NoProfile', '-STA', '-Command', cmd], { windowsHide: true },
    e => (e ? rej(new UserError('取り出せませんでした。')) : res({}))));
}
const SERVER = crypto.randomBytes(6).toString('hex'); // アプリが同じ PC かどうかを見分ける印
const publicDisc = d => ({ ...d, pc: os.hostname(), server: SERVER, titles: d.titles.map(({ cells, tmap, blocks, ...t }) => t) });

// ---- 再生セッション ---------------------------------------------------------
let session = null;
let queue = Promise.resolve();
const serial = fn => (queue = queue.then(fn, fn));

async function vlc(s) {
  const r = await fetch('http://127.0.0.1:' + VLC_PORT + '/requests/status.json', {
    headers: { Authorization: 'Basic ' + Buffer.from(':' + s.password).toString('base64') },
    signal: AbortSignal.timeout(3000),
  });
  if (!r.ok) throw new Error('VLC HTTP ' + r.status);
  return r.json();
}

// 変換を休ませる・再開する。VLC 自身の一時停止は、休んだ秒数だけ出力の時刻 (PTS) が飛ぶので使わない。
// プロセスごと止めれば VLC からは時間が経っていないのと同じで、時刻は続いたままになる。
let freezer = null;
function freeze(s, on) {
  if (s.exited) return;
  if (!freezer) {
    const code = "$t = Add-Type -PassThru -Name Nt -Namespace DiscStream -MemberDefinition '"
      + '[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr h); [DllImport("ntdll.dll")] public static extern int NtResumeProcess(IntPtr h);'
      + "'; while ($l = [Console]::In.ReadLine()) { $a = $l.Split(' '); try { $p = [Diagnostics.Process]::GetProcessById([int]$a[1]);"
      + " if ($p.ProcessName -eq 'vlc') { if ($a[0] -eq 's') { $r = $t::NtSuspendProcess($p.Handle) } else { $r = $t::NtResumeProcess($p.Handle) }; if ($r) { [Console]::Error.WriteLine('freeze: ' + $r) } } }"
      + " catch { [Console]::Error.WriteLine($_.Exception.Message) } }";
    const p = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(code, 'utf16le').toString('base64')],
      { stdio: ['pipe', 'ignore', 'pipe'], windowsHide: true });
    const gone = () => { if (freezer === p) freezer = null; };
    p.on('error', gone);
    p.on('exit', gone);
    p.stdin.on('error', gone);
    p.stderr.on('data', d => { const t = String(d); if (!t.startsWith('#< CLIXML') && !t.startsWith('<Objs')) console.warn(t.trim()); });
    freezer = p;
  }
  freezer.stdin.write((on ? 's ' : 'r ') + s.child.pid + '\n');
}

async function stop() {
  const s = session;
  session = null;
  if (!s) return;
  clearInterval(s.timer);
  if (!s.exited) { s.child.kill(); await Promise.race([s.exit, sleep(5000)]); }
  await fs.promises.rm(s.dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }).catch(e => console.warn(e.message));
}

async function start(q) {
  const disc = discs.find(d => d.drive === q.drive);
  if (!disc || !['dvd', 'bluray'].includes(disc.type)) throw new UserError('再生できるディスクが見つかりません。「ディスクを再読込」を押してください。');
  const int = (v, max) => { const n = Number(v); return Number.isInteger(n) && n >= 0 && n <= max ? n : null; };
  const title = int(q.title, 9999), audio = int(q.audio, 63), sub = int(q.sub, 63);
  const quality = Object.hasOwn(QUALITY, q.quality) ? QUALITY[q.quality] : QUALITY.mid;
  const deint = q.deint === 'on' || (q.deint !== 'off' && disc.type === 'dvd'); // Blu-ray の多くは元からプログレッシブ
  let time = Math.max(0, Number(q.time) || 0);

  let mrl, startAt = 0, duration = null;
  if (disc.type === 'dvd') {
    const t = disc.titles.find(x => x.n === title);
    if (!t) throw new UserError('そのタイトルはありません。');
    duration = t.duration;
    time = Math.min(time, Math.max(0, duration - 5));
    mrl = 'dvdsimple:///' + disc.drive + ':/#' + t.n;
    // 時計のリセット位置の直前・直後なら、その位置ちょうどのチャプターから始める
    const edge = t.starts.find(x => time > x - 3 && time < x + 2);
    if (edge !== undefined && edge < duration - 5) time = edge;
    const chapter = edge === undefined ? -1 : t.chapters.findIndex(c => Math.abs(c - time) < 0.05);
    if (chapter >= 0) mrl += ':' + (chapter + 1);
    else startAt = timeToPosition(t, edge === undefined ? time : time + 2) * Math.floor(duration);
  } else {
    startAt = time;
    mrl = 'bluray:///' + disc.drive + ':/' + (title ? '#' + title : '');
  }
  await stop();

  const id = crypto.randomBytes(6).toString('hex');
  const dir = path.join(TMP, id);
  await fs.promises.mkdir(dir, { recursive: true });
  const out = dir.replace(/\\/g, '/');
  const x264 = 'x264{preset=veryfast,profile=high,keyint=60,min-keyint=30,scenecut=0,vbv-maxrate=' + Math.round(quality.kbps * 1.3) + ',vbv-bufsize=' + quality.kbps * 2 + '}';
  const sout = '#transcode{vcodec=h264,venc=' + x264 + ',vb=' + quality.kbps
    + (quality.maxheight ? ',maxheight=' + quality.maxheight : '')
    + (deint ? ',vfilter=deinterlace{mode=yadif}' : '') + ',acodec=mp4a,ab=192,channels=2,samplerate=48000' + (sub !== null ? ',soverlay' : '') + '}'
    + ':std{access=livehttp{seglen=' + SEG + ',delsegs=false,numsegs=0,index=' + out + '/vlc.m3u8,index-url=s-########.ts},mux=ts{use-key-frames},dst=' + out + '/s-########.ts}';
  const password = crypto.randomBytes(16).toString('hex');
  const args = ['-I', 'http', '--http-host', '127.0.0.1', '--http-port', String(VLC_PORT), '--http-password', password,
    '--ignore-config', '--no-one-instance', '--no-sout-all', // 選んだ音声・字幕だけを出力する
    '--no-media-library', '--no-bluray-menu',
    ...(startAt > 0 ? ['--start-time', startAt.toFixed(2)] : []),
    ...(audio !== null ? ['--audio-track', String(audio)] : ['--audio-language', q.lang === 'en' ? 'en,eng' : 'ja,jpn']),
    ...(sub !== null ? ['--sub-track', String(sub)] : ['--no-spu']),
    '--sout', sout, mrl, 'vlc://quit'];
  const child = spawn(config.vlc, args, { stdio: 'ignore', windowsHide: true });
  const s = { id, dir, child, password, disc, title, time, duration, audio, sub, quality: q.quality || 'mid',
    index: '', first: 0, checked: 0, last: 0, scanned: 0, pts: {}, cut: false, served: 0, removed: 0, paused: false, exited: false, touched: Date.now(), started: Date.now(), info: null, error: null };
  s.exit = new Promise(r => {
    child.once('error', e => { s.error = 'VLC を起動できません: ' + e.message; s.exited = true; r(); });
    child.once('exit', () => { s.exited = true; r(); });
  });
  session = s;
  let busy = false;
  s.timer = setInterval(async () => {
    if (busy) return;
    busy = true;
    try { await tick(s); } catch { /* VLC 起動直後は接続できないことがある */ } finally { busy = false; }
  }, 500);
  return { id, time, duration };
}

async function tick(s) {
  if (session !== s) return;
  if (Date.now() - s.touched > IDLE_MS) { console.log('無操作のため停止'); return serial(() => (session === s ? stop() : null)); }
  try {
    const text = await fs.promises.readFile(path.join(s.dir, 'vlc.m3u8'), 'utf8');
    const n = (text.match(/^s-\d+\.ts/gm) || []).length;
    if (n >= s.last && !s.cut) { s.index = text; s.last = n; }
  } catch { /* まだ無い */ }
  while (!s.cut && s.scanned < s.last) {
    const n = ++s.scanned, name = path.join(s.dir, segName(n));
    const at = findJump(await fs.promises.readFile(name), s.pts);
    if (at < 0) continue;
    // 時計が飛んだ所で終わりにする。続きは視聴側が次の区切りから始め直す
    await fs.promises.truncate(name, at);
    s.cut = true;
    s.last = n;
    s.child.kill();
  }
  while (!s.first && s.checked < s.last) {
    const n = s.checked + 1;
    if (hasVideoKey(await fs.promises.readFile(path.join(s.dir, segName(n))))) { s.first = n; s.served = n - 1; }
    s.checked = n;
  }
  if (!s.first && !s.error && (s.exited || Date.now() - s.started > 60000)) {
    s.error = s.disc.type === 'bluray'
      ? 'Blu-ray を開けませんでした。コピー保護 (AACS / BD+) 付きのディスクは、この PC の VLC では再生できません。'
      : 'ディスクを読み取れませんでした。VLC 単体で再生できるか確認してください。';
  }
  for (; s.removed < s.served - KEEP_BEHIND; s.removed++) {
    await fs.promises.rm(path.join(s.dir, segName(s.removed + 1)), { force: true }).catch(() => {});
  }
  if (s.exited) return;
  // 視聴側の進み具合に合わせて VLC を休ませたり動かしたりする
  const ahead = s.last - s.served;
  const want = s.paused ? ahead > AHEAD_MIN : ahead > AHEAD_MAX;
  if (want !== s.paused) { freeze(s, want); s.paused = want; }
  if (!s.paused && s.disc.type === 'bluray') s.info = await vlc(s);
}
// 途中から始めると先頭のセグメントが音声だけになることがある。ブラウザーは最初の
// セグメントでトラック構成を決めるので、H.264 の IDR を含む最初のセグメントを探す
function hasVideoKey(b) {
  for (let p = 0; p + 188 <= b.length; p += 188) {
    if (b[p] !== 0x47 || !(b[p + 3] & 0x10)) continue;
    let q = p + 4 + (b[p + 3] & 0x20 ? b[p + 4] + 1 : 0);
    if (b[p + 1] & 0x40) { // PES 先頭: 映像以外は飛ばす
      if (b[q] !== 0 || b[q + 1] !== 0 || b[q + 2] !== 1 || (b[q + 3] & 0xf0) !== 0xe0) continue;
      const pid = b.readUInt16BE(p + 1) & 0x1fff;
      for (let k = p; k + 188 <= b.length; k += 188) {
        if ((b.readUInt16BE(k + 1) & 0x1fff) !== pid || !(b[k + 3] & 0x10)) continue;
        for (let i = k + 4 + (b[k + 3] & 0x20 ? b[k + 4] + 1 : 0); i + 3 < k + 188; i++) {
          if (b[i] === 0 && b[i + 1] === 0 && b[i + 2] === 1 && (b[i + 3] & 0x9f) === 5) return true;
        }
      }
      return false;
    }
  }
  return false;
}
// 同じストリームの時刻 (PTS) が 5 秒以上飛ぶ最初のパケット位置を返す。無ければ -1
function findJump(b, last) {
  for (let p = 0; p + 188 <= b.length; p += 188) {
    if (b[p] !== 0x47 || !(b[p + 1] & 0x40) || !(b[p + 3] & 0x10)) continue;
    const q = p + 4 + (b[p + 3] & 0x20 ? b[p + 4] + 1 : 0);
    if (q + 14 > p + 188 || b.readUIntBE(q, 3) !== 1 || !(b[q + 7] & 0x80)) continue;
    const pid = b.readUInt16BE(p + 1) & 0x1fff, t = q + 9;
    const pts = ((b[t] >> 1 & 7) * 2 ** 30 + (b[t + 1] << 22) + ((b[t + 2] >> 1) << 15) + (b[t + 3] << 7) + (b[t + 4] >> 1)) / 90000;
    if (last[pid] !== undefined && Math.abs(pts - last[pid]) > 5) return p;
    last[pid] = pts;
  }
  return -1;
}
const segName = n => 's-' + String(n).padStart(8, '0') + '.ts';

function playlist(s) {
  const lines = ['#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-TARGETDURATION:' + (SEG + 1), '#EXT-X-MEDIA-SEQUENCE:' + s.first, '#EXT-X-PLAYLIST-TYPE:EVENT'];
  for (const m of s.index.matchAll(/#EXTINF:([\d.]+),[^\n]*\n(s-(\d+)\.ts)/g)) if (Number(m[3]) >= s.first && Number(m[3]) <= s.last) lines.push('#EXTINF:' + m[1] + ',', m[2]);
  if (s.exited) lines.push('#EXT-X-ENDLIST');
  return lines.join('\n') + '\n';
}

function status() {
  const s = session;
  if (!s) return { active: false };
  s.touched = Date.now();
  const r = { active: true, id: s.id, ready: s.first > 0 && (s.last > s.first || s.exited), error: s.error, duration: s.duration,
    converted: Math.max(0, s.last - s.first + 1) * SEG, buffering: s.paused ? 'paused' : 'running' };
  if (s.disc.type === 'bluray' && s.info && s.info.information) {
    const info = s.info.information;
    if (s.info.length > 0) r.duration = s.info.length;
    r.titles = (info.titles || []).length;
    // VLC の言語設定でキー名が変わるので、値から種別を判断する
    const streams = Object.entries(info.category || {}).filter(([k]) => k !== 'meta')
      .sort((a, b) => parseInt(a[0].replace(/\D/g, ''), 10) - parseInt(b[0].replace(/\D/g, ''), 10)).map(([, v]) => v);
    const pick = re => streams.filter(v => Object.values(v).some(x => re.test(x)))
      .map((v, index) => ({ index, lang: v['言語'] || v.Language || '', codec: v['コーデック'] || v.Codec || '' }));
    r.audio = pick(/^(オーディオ|Audio)$/);
    r.subs = pick(/^(字幕|Subtitle)$/);
  }
  return r;
}

// ---- HTTP ------------------------------------------------------------------
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };
const STATIC = { '/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css', '/hls.min.js': 'hls.min.js' };
function send(res, code, body, type) {
  const json = typeof body !== 'string' && !Buffer.isBuffer(body);
  res.writeHead(code, { 'Content-Type': type || (json ? 'application/json; charset=utf-8' : 'text/plain; charset=utf-8'), 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
  res.end(json ? JSON.stringify(body) : body);
}
async function readJson(req) {
  // JSON 必須にして、他サイトのページからの操作 (CSRF) を防ぐ
  if (!/^application\/json\b/.test(req.headers['content-type'] || '')) throw new UserError('application/json が必要です');
  let s = '';
  for await (const c of req) { s += c; if (s.length > 10000) throw new UserError('長すぎます'); }
  try { return JSON.parse(s || '{}') || {}; } catch { throw new UserError('JSON が不正です'); }
}
async function handle(req, res) {
  const ip = (req.socket.remoteAddress || '').replace(/^::ffff:/, '');
  if (!ALLOW.has(ip)) { console.warn('拒否:', ip); return send(res, 403, 'この端末 (' + ip + ') は許可されていません。config.json の allow に追加してください。'); }
  const url = req.url.split('?')[0];
  if (req.method === 'GET') {
    if (Object.hasOwn(STATIC, url)) return send(res, 200, await fs.promises.readFile(path.join(__dirname, 'public', STATIC[url])), MIME[path.extname(STATIC[url])]);
    if (url === '/api/discs') return send(res, 200, (await serial(async () => { if (!session) await scan(req.url.endsWith('?force')); return discs; })).map(publicDisc));
    if (url === '/api/status') return send(res, 200, status());
    const ts = /^\/ts\/([0-9a-f]{12})$/.exec(url);
    if (ts && session && session.id === ts[1]) return stream(session, res);
    const m = /^\/hls\/([0-9a-f]{12})\/(index\.m3u8|s-(\d{8})\.ts)$/.exec(url);
    const s = session;
    if (m && s && s.id === m[1]) {
      s.touched = Date.now();
      if (!m[3]) return send(res, 200, playlist(s), 'application/vnd.apple.mpegurl');
      const n = Number(m[3]);
      if (n > s.last) return send(res, 404, 'まだありません');
      const data = await fs.promises.readFile(path.join(s.dir, segName(n))).catch(() => null);
      if (!data) return send(res, 404, '削除済みです');
      s.served = Math.max(s.served, n);
      return send(res, 200, data, 'video/mp2t');
    }
  }
  if (req.method === 'POST') {
    if (url === '/api/play') { const q = await readJson(req); return send(res, 200, await serial(() => start(q))); }
    if (url === '/api/eject') { const q = await readJson(req); return send(res, 200, await serial(async () => { await stop(); return eject(q.drive); })); }
    if (url === '/api/quit' && /^(127\.0\.0\.1|::1)$/.test(ip)) { await readJson(req); await serial(stop); send(res, 200, {}); setTimeout(() => process.exit(0), 200); return; }
    if (url === '/api/stop') { await readJson(req); await serial(stop); return send(res, 200, {}); }
  }
  send(res, 404, 'not found');
}

// 専用アプリ向け: セグメントをつないだ 1 本の MPEG-TS。受信側が止まれば変換も止まる
async function stream(s, res) {
  let open = true;
  res.on('close', () => { open = false; });
  res.writeHead(200, { 'Content-Type': 'video/mp2t', 'Cache-Control': 'no-store' });
  for (let n = Math.max(s.first, 1); open && session === s; n++) {
    while (open && session === s && !s.exited && (!s.first || n > s.last)) await sleep(150);
    if (!open || session !== s || n > s.last) break;
    if (n < s.first) n = s.first;
    s.served = Math.max(s.served, n);
    const data = await fs.promises.readFile(path.join(s.dir, segName(n))).catch(() => null);
    if (!data) break;
    if (!res.write(data)) await new Promise(r => { const f = () => { res.off('drain', f); res.off('close', f); r(); }; res.on('drain', f); res.on('close', f); });
  }
  res.end();
}

if (!fs.existsSync(config.vlc)) { console.error('VLC が見つかりません: ' + config.vlc); process.exit(1); }
const server = http.createServer((req, res) => handle(req, res).catch(e => {
  if (!(e instanceof UserError)) console.error(e);
  if (!res.headersSent) send(res, e instanceof UserError ? 400 : 500, { error: e.message }); else res.destroy();
}));
server.on('error', e => { console.error(e.code === 'EADDRINUSE' ? 'ポート ' + PORT + ' は使用中です。すでに起動していませんか?' : e); process.exit(e.code === 'EADDRINUSE' ? 3 : 1); });
server.listen(PORT, async () => {
  // 前回が異常終了していた場合の残り (このアプリが起動した VLC と一時ファイル) を掃除
  await new Promise(r => execFile('powershell.exe', ['-NoProfile', '-Command',
    "Get-CimInstance Win32_Process -Filter \"Name='vlc.exe'\" | Where-Object { $_.CommandLine -like '*access=livehttp*/disc-stream/*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"], { windowsHide: true }, r));
  if (!session) await fs.promises.rm(TMP, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }).catch(() => {});
  console.log('disc-stream 起動中。Steam Frame のブラウザーで次のどれかを開いてください:');
  for (const [name, list] of Object.entries(os.networkInterfaces())) for (const a of list) {
    if (a.family === 'IPv4' && !a.internal && !a.address.startsWith('169.254.')) console.log('  http://' + a.address + ':' + PORT + '/   (' + name + ')');
  }
  console.log('接続を許可する端末: ' + config.allow.join(', ') + ' とこの PC' + '\n終了は Ctrl+C');
});
for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP', 'SIGBREAK']) process.on(sig, () => serial(stop).then(() => process.exit(0)));
process.on('exit', () => { if (session && !session.exited) session.child.kill(); });
