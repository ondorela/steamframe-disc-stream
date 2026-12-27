'use strict';
// DVD-Video の IFO (暗号化されない目次情報) からタイトル・チャプター・音声・字幕を読む
const fs = require('fs');
const path = require('path');

const bcd = x => (x >> 4) * 10 + (x & 15);
function dvdTime(b, p) {
  const fps = (b[p + 3] >> 6) === 1 ? 25 : 30;
  return bcd(b[p]) * 3600 + bcd(b[p + 1]) * 60 + bcd(b[p + 2]) + bcd(b[p + 3] & 0x3f) / fps;
}
const langOf = (b, p) => {
  const s = b.toString('latin1', p, p + 2);
  return /^[a-z]{2}$/.test(s) ? s : '';
};

function readVts(dir, vts) {
  const b = fs.readFileSync(path.join(dir, 'VTS_' + String(vts).padStart(2, '0') + '_0.IFO'));
  const audio = [];
  for (let i = 0, n = Math.min(b.readUInt16BE(0x202), 8); i < n; i++) {
    const p = 0x204 + i * 8;
    const codec = { 0: 'AC-3', 2: 'MPEG', 3: 'MPEG', 4: 'LPCM', 6: 'DTS' }[b[p] >> 5] || '?';
    audio.push({ index: i, lang: langOf(b, p + 2), codec, channels: (b[p + 1] & 7) + 1 });
  }
  const subs = [];
  for (let i = 0, n = Math.min(b.readUInt16BE(0x254), 32); i < n; i++) {
    subs.push({ index: i, lang: langOf(b, 0x256 + i * 6 + 2) });
  }
  return { b, audio, subs };
}

function readTitle(vts, ttn) {
  const b = vts.b;
  // PTT 表: タイトル内チャプター → (PGC, プログラム)
  const ptt = b.readUInt32BE(0xc8) * 2048;
  const count = b.readUInt16BE(ptt);
  const end = b.readUInt32BE(ptt + 4) + 1;
  const from = b.readUInt32BE(ptt + 8 + (ttn - 1) * 4);
  const to = ttn < count ? b.readUInt32BE(ptt + 8 + ttn * 4) : end;
  const parts = [];
  for (let p = from; p + 4 <= to; p += 4) {
    parts.push({ pgc: b.readUInt16BE(ptt + p), pg: b.readUInt16BE(ptt + p + 2) });
  }
  const pgcn = parts[0].pgc;
  const pgci = b.readUInt32BE(0xcc) * 2048;
  const pgc = pgci + b.readUInt32BE(pgci + 8 + (pgcn - 1) * 8 + 4);
  const nCells = b[pgc + 3];
  const map = pgc + b.readUInt16BE(pgc + 0xe6);
  const cellTable = pgc + b.readUInt16BE(pgc + 0xe8);
  const cells = [];
  let time = 0, blocks = 0;
  for (let i = 0; i < nCells; i++) {
    const p = cellTable + i * 24;
    const kind = b[p] >> 6; // 2,3 = 別アングルのセル
    if (kind === 2 || kind === 3) continue;
    const dur = dvdTime(b, p + 4);
    const first = b.readUInt32BE(p + 8), last = b.readUInt32BE(p + 20);
    cells.push({ no: i + 1, reset: !!(b[p] & 2), time, dur, first, last, blocks });
    time += dur;
    blocks += last - first + 1;
  }
  const chapters = parts.filter(x => x.pgc === pgcn).map(x => {
    const cell = b[map + x.pg - 1];
    return (cells.find(c => c.no >= cell) || cells[0]).time;
  });
  // ディスク側の時計 (STC) がリセットされる位置。VLC の変換はここをまたぐと音声が落ちるため、区切って再生する
  const starts = cells.filter(c => c.reset || c === cells[0]).map(c => c.time);
  // 時刻 → セクタの対応表 (無いディスクもある)
  const tmap = [];
  const tm = b.readUInt32BE(0xd4) * 2048;
  if (tm && pgcn <= b.readUInt16BE(tm)) {
    const q = tm + b.readUInt32BE(tm + 8 + (pgcn - 1) * 4);
    const unit = b[q], n = b.readUInt16BE(q + 2);
    for (let i = 0; unit && i < n; i++) tmap.push({ time: (i + 1) * unit, sector: b.readUInt32BE(q + 4 + i * 4) & 0x7fffffff });
  }
  return { duration: dvdTime(b, pgc + 4), chapters, starts, cells, blocks, tmap };
}

function readDvd(root) {
  const dir = path.join(root, 'VIDEO_TS');
  const v = fs.readFileSync(path.join(dir, 'VIDEO_TS.IFO'));
  const o = v.readUInt32BE(0xc4) * 2048;
  const cache = {};
  const titles = [];
  for (let i = 0, n = v.readUInt16BE(o); i < n; i++) {
    const p = o + 8 + i * 12, no = v[p + 6];
    try {
      const vts = cache[no] || (cache[no] = readVts(dir, no));
      titles.push({ n: i + 1, audio: vts.audio, subs: vts.subs, ...readTitle(vts, v[p + 7]) });
    } catch (e) {
      console.warn('title', i + 1, e.message);
    }
  }
  return titles;
}

// VLC はタイトル内の位置をセクタ比率で扱うため、実時刻を比率 (0..1) に変換する
function timeToPosition(t, sec) {
  let sector = null;
  const cell = [...t.cells].reverse().find(c => c.time <= sec) || t.cells[0];
  if (!cell) return Math.min(1, sec / t.duration);
  const inCell = s => s >= cell.first && s <= cell.last;
  // 前後の対応点で補間する。セル境界も対応点として使う
  let a = { time: cell.time, sector: cell.first }, z = { time: cell.time + cell.dur, sector: cell.last };
  for (const m of t.tmap) {
    if (!inCell(m.sector)) continue;
    if (m.time <= sec && m.time >= a.time) a = m;
    if (m.time > sec && m.time < z.time) { z = m; break; }
  }
  const r = z.time > a.time ? (sec - a.time) / (z.time - a.time) : 0;
  sector = a.sector + (z.sector - a.sector) * Math.min(1, Math.max(0, r));
  return (cell.blocks + sector - cell.first) / t.blocks;
}

module.exports = { readDvd, timeToPosition };
