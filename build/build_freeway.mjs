#!/usr/bin/env node
// Build Freeway 1 mainline geometry and hourly section flows for the 3D prototype.
// Standard library only; reads trips through the sqlite3 command-line tool.
//
// Usage: node build_freeway.mjs <realestate_lvr root> <outdir>
//
// A section's flow is the mean, over the ten 2026-09 weekdays in the warehouse, of trips whose
// origin and destination gantries are both on 01F in the same direction and whose span covers
// that section. Limits, repeated in the output's "limits" field:
//   - trips that enter or leave through another freeway or the 01H viaduct are not counted,
//     so these numbers are lower bounds, not section volumes;
//   - every section of a trip is counted in the hour M08A records for that trip;
//   - hour-section means under 10 are withheld (null).

import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { gunzipSync } from 'node:zlib';
import { join } from 'node:path';

const [root, outdir] = process.argv.slice(2);
if (!root || !outdir) {
  console.error('usage: build_freeway.mjs <realestate_lvr root> <outdir>');
  process.exit(2);
}

// --- WGS84/GRS80 longitude and latitude to EPSG:3826 (TM2, central meridian 121) ---
const A = 6378137;
const F = 1 / 298.257222101;
const K0 = 0.9999;
const FE = 250000;
const N = F / (2 - F);
const RECT = (A / (1 + N)) * (1 + N ** 2 / 4 + N ** 4 / 64);
const ALPHA = [
  N / 2 - (2 / 3) * N ** 2 + (5 / 16) * N ** 3 + (41 / 180) * N ** 4,
  (13 / 48) * N ** 2 - (3 / 5) * N ** 3 + (557 / 1440) * N ** 4,
  (61 / 240) * N ** 3 - (103 / 140) * N ** 4,
  (49561 / 161280) * N ** 4,
];
const E = (2 * Math.sqrt(N)) / (1 + N);

export function toTM2(lon, lat) {
  const phi = (lat * Math.PI) / 180;
  const dl = ((lon - 121) * Math.PI) / 180;
  const s = Math.sin(phi);
  const t = Math.sinh(Math.atanh(s) - E * Math.atanh(E * s));
  const xi = Math.atan2(t, Math.cos(dl));
  const eta = Math.atanh(Math.sin(dl) / Math.sqrt(1 + t * t));
  let x = eta;
  let y = xi;
  ALPHA.forEach((a, i) => {
    const k = 2 * (i + 1);
    x += a * Math.cos(k * xi) * Math.sinh(k * eta);
    y += a * Math.sin(k * xi) * Math.cosh(k * eta);
  });
  return [FE + K0 * RECT * x, K0 * RECT * y];
}

// --- Section geometry from the eTag pair list ---
const xml = gunzipSync(readFileSync(join(root, 'data/transport/freeway/ETagPair_0000_20261030.xml.gz'))).toString('utf8');
const blocks = xml.match(/<ETagPair>[\s\S]*?<\/ETagPair>/g) ?? [];
const pick = (b, tag) => b.match(new RegExp(`<${tag}>([^<]*)</${tag}>`))?.[1];
const mileage = (id) => Number(id.slice(3, 7)) / 10;

const sections = [];
for (const b of blocks) {
  const start = pick(b, 'StartETagGantryID');
  const end = pick(b, 'EndETagGantryID');
  if (!/^01F\d{4}[NS]$/.test(start ?? '') || !/^01F\d{4}[NS]$/.test(end ?? '')) continue;
  const dir = start.at(-1);
  if (end.at(-1) !== dir) throw new Error(`direction mismatch ${start} ${end}`);
  sections.push({
    id: `${start}-${end}`, start, end, dir,
    kmFrom: Math.min(mileage(start), mileage(end)),
    kmTo: Math.max(mileage(start), mileage(end)),
    name: pick(b, 'Description'),
    distanceKm: Number(pick(b, 'Distance')),
    path: null,
    geometry: null,
    hourly: new Array(24).fill(0),
  });
}

// The ETagPair geometry field does not line up with its own gantries (ends up to about 8 km away,
// lengths from 0.4x to 22x the official distance), so it cannot be used per section. Instead the
// vertices of all shapes form one directed road graph, and each section is the shortest route
// between its two gantry positions, accepted only when its length agrees with the official mileage.
const gantries = {};
const etagXml = gunzipSync(readFileSync(join(root, 'data/transport/freeway/ETag_0000_20261030.xml.gz'))).toString('utf8');
for (const b of etagXml.match(/<ETag>[\s\S]*?<\/ETag>/g) ?? []) {
  gantries[pick(b, 'ETagGantryID')] = toTM2(Number(pick(b, 'PositionLon')), Number(pick(b, 'PositionLat')));
}

const shapeXml = gunzipSync(readFileSync(join(root, 'data/transport/freeway/SectionShape_0000_20261030.xml.gz'))).toString('utf8');
const wktLines = [
  ...(shapeXml.match(/<SectionShape>[\s\S]*?<\/SectionShape>/g) ?? []).map((b) => pick(b, 'Geometry')),
  ...blocks.filter((b) => /^01F/.test(pick(b, 'StartETagGantryID') ?? '') && /^01F/.test(pick(b, 'EndETagGantryID') ?? '')).map((b) => pick(b, 'Geometry')),
];
const nodeIds = new Map();
const nodes = [];
const edges = [];
function nodeOf(key, lon, lat) {
  let id = nodeIds.get(key);
  if (id === undefined) {
    id = nodes.length;
    nodeIds.set(key, id);
    nodes.push(toTM2(lon, lat));
    edges.push([]);
  }
  return id;
}
for (const wkt of wktLines) {
  if (!wkt || !/^\s*LINESTRING/i.test(wkt)) continue;
  const pts = wkt.slice(wkt.indexOf('(') + 1, wkt.lastIndexOf(')')).split(',').map((p) => p.trim().split(/\s+/));
  let prev = -1;
  for (const [lon, lat] of pts) {
    const id = nodeOf(`${lon},${lat}`, Number(lon), Number(lat));
    if (prev >= 0 && prev !== id) {
      edges[prev].push([id, Math.hypot(nodes[id][0] - nodes[prev][0], nodes[id][1] - nodes[prev][1])]);
    }
    prev = id;
  }
}

function pointSegmentDistance(p, a, b) {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
}

// Dijkstra in a corridor around the straight line between the gantries.
// Gaps in the graph up to GAP metres can be crossed only forwards, along the direction of travel.
const GAP = 60;
function route(a, b, corridor) {
  const inside = [];
  for (let i = 0; i < nodes.length; i++) if (pointSegmentDistance(nodes[i], a, b) <= corridor) inside.push(i);
  const nearest = (p) => inside.reduce((best, i) => {
    const d = Math.hypot(nodes[i][0] - p[0], nodes[i][1] - p[1]);
    return d < best[1] ? [i, d] : best;
  }, [-1, Infinity]);
  const [from, snapA] = nearest(a);
  const [to, snapB] = nearest(b);
  if (from < 0 || to < 0) return null;
  const set = new Set(inside);
  const cell = new Map();
  for (const i of inside) {
    const k = `${Math.floor(nodes[i][0] / GAP)},${Math.floor(nodes[i][1] / GAP)}`;
    if (!cell.has(k)) cell.set(k, []);
    cell.get(k).push(i);
  }
  const heading = [b[0] - a[0], b[1] - a[1]];
  const dist = new Map([[from, 0]]);
  const prev = new Map();
  const heap = [[0, from]];
  const done = new Set();
  while (heap.length) {
    let m = 0;
    for (let i = 1; i < heap.length; i++) if (heap[i][0] < heap[m][0]) m = i;
    const [d, u] = heap[m];
    heap[m] = heap.at(-1);
    heap.pop();
    if (done.has(u)) continue;
    done.add(u);
    if (u === to) break;
    const relax = (v, w) => {
      if (!set.has(v)) return;
      if (d + w < (dist.get(v) ?? Infinity)) {
        dist.set(v, d + w);
        prev.set(v, u);
        heap.push([d + w, v]);
      }
    };
    for (const [v, w] of edges[u]) relax(v, w);
    const [ux, uy] = nodes[u];
    const [cx, cy] = [Math.floor(ux / GAP), Math.floor(uy / GAP)];
    for (let i = -1; i <= 1; i++) {
      for (let j = -1; j <= 1; j++) {
        for (const v of cell.get(`${cx + i},${cy + j}`) ?? []) {
          const [dx, dy] = [nodes[v][0] - ux, nodes[v][1] - uy];
          const w = Math.hypot(dx, dy);
          if (v !== u && w <= GAP && dx * heading[0] + dy * heading[1] > 0) relax(v, w + 5);
        }
      }
    }
  }
  if (!dist.has(to)) return null;
  const chain = [to];
  while (chain.at(-1) !== from) chain.push(prev.get(chain.at(-1)));
  chain.reverse();
  return { pts: chain.map((i) => nodes[i]), snapA, snapB };
}

const polyLength = (pts) => pts.slice(1).reduce((n, p, i) => n + Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]), 0);

// A gantry in TDCS can be missing from the eTag position list. Place it by mileage along the route
// between its nearest neighbours that do have positions, and record that.
const placedByMileage = [];
for (const dir of ['N', 'S']) {
  const ids = [...new Set(sections.filter((s) => s.dir === dir).flatMap((s) => [s.start, s.end]))].sort((p, q) => mileage(p) - mileage(q));
  for (let i = 0; i < ids.length; i++) {
    if (gantries[ids[i]]) continue;
    let lo = i - 1;
    let hi = i + 1;
    while (lo >= 0 && !gantries[ids[lo]]) lo--;
    while (hi < ids.length && !gantries[ids[hi]]) hi++;
    if (lo < 0 || hi >= ids.length) throw new Error(`cannot place gantry ${ids[i]}`);
    const [from, to] = dir === 'S' ? [ids[lo], ids[hi]] : [ids[hi], ids[lo]];
    const r = route(gantries[from], gantries[to], 3000);
    if (!r) throw new Error(`no route to place gantry ${ids[i]}`);
    const total = polyLength(r.pts);
    let want = (Math.abs(mileage(ids[i]) - mileage(from)) / Math.abs(mileage(to) - mileage(from))) * total;
    for (let k = 1; k < r.pts.length; k++) {
      const [p, q] = [r.pts[k - 1], r.pts[k]];
      const len = Math.hypot(q[0] - p[0], q[1] - p[1]);
      if (want <= len) {
        gantries[ids[i]] = [p[0] + ((q[0] - p[0]) * want) / len, p[1] + ((q[1] - p[1]) * want) / len];
        break;
      }
      want -= len;
    }
    if (!gantries[ids[i]]) gantries[ids[i]] = r.pts.at(-1);
    placedByMileage.push(ids[i]);
  }
}
console.log('gantries placed by mileage', placedByMileage);

for (const s of sections) {
  const a = gantries[s.start];
  const b = gantries[s.end];
  if (!a || !b) throw new Error(`no gantry position for ${s.id}`);
  s.gantryPlacedByMileage = placedByMileage.includes(s.start) || placedByMileage.includes(s.end);
  const span = (s.kmTo - s.kmFrom) * 1000;
  let best = null;
  for (const corridor of [800, 1500, 3000]) {
    const r = route(a, b, corridor);
    if (!r || r.snapA > 300 || r.snapB > 300) continue;
    const ratio = polyLength(r.pts) / span;
    if (ratio >= 0.8 && ratio <= 1.25) { best = { ...r, ratio }; break; }
  }
  const raw = best ? [a, ...best.pts, b] : [a, b];
  s.geometry = best ? 'routed' : 'straight-fallback';
  s.lengthRatio = Number((polyLength(raw) / span).toFixed(3));
  const path = [];
  raw.forEach((p, i) => {
    const last = path.at(-1);
    if (last && i < raw.length - 1 && Math.hypot(p[0] - last[0], p[1] - last[1]) < 150) return; // thin to about 150 m
    path.push([Math.round(p[0]), Math.round(p[1])]);
  });
  s.path = path;
}
for (const dir of ['N', 'S']) {
  const chain = sections.filter((s) => s.dir === dir).sort((a, b) => a.kmFrom - b.kmFrom);
  for (let i = 1; i < chain.length; i++) {
    if (Math.abs(chain[i].kmFrom - chain[i - 1].kmTo) > 1e-6) {
      throw new Error(`${dir} chain gap between ${chain[i - 1].id} and ${chain[i].id}`);
    }
  }
}

// --- Hourly trips, 2026-09 weekdays ---
const db = join(root, 'warehouse/taiwan_region.sqlite');
const sql = `select 小時, 起點門架, 終點門架, sum(旅次), count(distinct 日期)
  from tdcs_od_hour
  where 日期 like '2026-09-%' and 起點門架 like '01F%' and 終點門架 like '01F%' and 起點門架 <> 終點門架
  group by 1,2,3;`;
const dayList = execFileSync('sqlite3', [db, "select distinct 日期 from tdcs_od_hour where 日期 like '2026-09-%' order by 1;"], { encoding: 'utf8' }).trim().split('\n');
const rows = execFileSync('sqlite3', ['-separator', ',', db, sql], { encoding: 'utf8', maxBuffer: 1 << 30 }).trim().split('\n');
const DAYS = dayList.length;

const byDir = { N: sections.filter((s) => s.dir === 'N'), S: sections.filter((s) => s.dir === 'S') };
let counted = 0;
let skippedDirection = 0;
for (const line of rows) {
  const [h, o, d, trips] = line.split(',');
  const dir = o.at(-1);
  if (d.at(-1) !== dir || !byDir[dir]) { skippedDirection += Number(trips); continue; }
  const lo = Math.min(mileage(o), mileage(d));
  const hi = Math.max(mileage(o), mileage(d));
  const forward = dir === 'S' ? mileage(d) > mileage(o) : mileage(d) < mileage(o);
  if (!forward) { skippedDirection += Number(trips); continue; }
  counted += Number(trips);
  for (const s of byDir[dir]) {
    if (s.kmFrom >= lo - 1e-6 && s.kmTo <= hi + 1e-6) s.hourly[Number(h)] += Number(trips);
  }
}

let withheld = 0;
for (const s of sections) {
  s.hourly = s.hourly.map((v) => {
    const mean = v / DAYS;
    if (mean < 10) { withheld++; return null; }
    return Math.round(mean);
  });
}

// --- About ten orientation labels; positions are rough city centres ---
const labels = [
  ['臺北', 121.5654, 25.0330], ['新竹', 120.9675, 24.8138], ['臺中', 120.6736, 24.1477],
  ['嘉義', 120.4491, 23.4801], ['臺南', 120.2270, 22.9999], ['高雄', 120.3014, 22.6273],
  ['宜蘭', 121.7534, 24.7570], ['花蓮', 121.6014, 23.9910], ['臺東', 121.1440, 22.7583],
  ['玉山', 120.9574, 23.4700],
].map(([name, lon, lat]) => {
  const [x, y] = toTM2(lon, lat);
  return { name, x: Math.round(x), y: Math.round(y) };
});

mkdirSync(outdir, { recursive: true });
writeFileSync(join(outdir, 'freeway1.json'), JSON.stringify({
  source: '交通部高速公路局 TDCS M08A；eTag 門架對線形（ETagPair，2026-10-30 版）',
  crs: 'EPSG:3826',
  period: { days: dayList, label: '2026 年 9 月 10 個平日的每小時平均' },
  unit: '車次／小時（所有車種）',
  limits: [
    '只算起訖都在國 1 主線且方向一致的旅次；從國 3、國 2 等其他國道或五楊高架進出的不算，所以是低估，不是路段總流量',
    '一趟旅次的每一段都算在 M08A 記錄的同一小時，長途旅次沒有依行駛時間往後遞移',
    '每小時平均低於 10 的不顯示',
    '車多不等於塞車',
    `路線是用路段線形組成路網、在相鄰門架之間找出的最短路徑，長度對里程的比值在 ${Math.min(...sections.map((s) => s.lengthRatio))}～${Math.max(...sections.map((s) => s.lengthRatio))}；其中 ${sections.filter((s) => s.geometry !== 'routed').length} 段找不到合格路徑，畫成門架間直線；${placedByMileage.length} 個門架沒有座標，依里程放置`,
  ],
  stats: { sections: sections.length, tripsCounted: counted, tripsSkippedDirection: skippedDirection, hourCellsWithheld: withheld },
  sections,
  labels,
}));

const peak = Math.max(...sections.flatMap((s) => s.hourly.map((v) => v ?? 0)));
const best = sections.find((s) => s.hourly.includes(peak));
console.log({ sections: sections.length, days: DAYS, counted, skippedDirection, withheld, peak, peakSection: best.id, peakName: best.name, peakHour: best.hourly.indexOf(peak) });
console.log('points', sections.reduce((n, s) => n + s.path.length, 0));
console.log('check 臺北 TM2', toTM2(121.5654, 25.0330));
