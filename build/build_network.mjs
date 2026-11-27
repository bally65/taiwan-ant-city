#!/usr/bin/env node
// Build the whole freeway gantry network for the 3D prototype: section geometry, hourly flows
// for 2024-09 and 2026-09, and county-to-county origin/destination mixes per section.
// Node standard library only; trips are read through the sqlite3 command-line tool, and county
// lookup of points goes through build_geo.py (geopandas) so there is a single set of polygons.
//
// Usage: node build_network.mjs [realestate_lvr root] [outdir]
//   defaults: the realestate_lvr folder two levels above this file, and ./data
// Output: data/network.json, data/od.json
//
// Method (limits are repeated in network.json "limits"):
//   1. Gantry graph = every ETagPair (same-road and cross-road), directed start -> end, weight = Distance (km).
//   2. Every (hour, origin gantry, destination gantry) row of M08A with origin != destination is assigned
//      to the shortest path in that graph, and its trip count is added to every section on the path.
//   3. Section geometry = shortest route over the vertices of SectionShape and of all ETagPair shapes
//      (ETagPair shapes do not line up with their own gantries, so they only supply vertices),
//      accepted when its length is within 0.8-1.25 of the official Distance; otherwise a straight line.

import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { gunzipSync } from 'node:zlib';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const root = resolve(process.argv[2] ?? join(HERE, '../..'));
const outdir = resolve(process.argv[3] ?? join(HERE, 'data'));
const PY = '<家目錄>/.local/share/light-skills/venv/bin/python';
const GEO = join(HERE, 'build_geo.py');
const T0 = Date.now();
const lap = (m) => console.log(`[${((Date.now() - T0) / 1000).toFixed(1)}s] ${m}`);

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

const FWY = join(root, 'data/transport/freeway');
const pick = (b, tag) => b.match(new RegExp(`<${tag}>([^<]*)</${tag}>`))?.[1];
const unesc = (s) => (s ?? '').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
const mileage = (id) => Number(id.slice(3, 7)) / 10;
const readXml = (f) => gunzipSync(readFileSync(join(FWY, f))).toString('utf8');

// --- 1. Pairs, gantry positions ---
const pairXml = readXml('ETagPair_0000_20261030.xml.gz');
const pairBlocks = pairXml.match(/<ETagPair>[\s\S]*?<\/ETagPair>/g) ?? [];
const sections = pairBlocks.map((b) => {
  const start = pick(b, 'StartETagGantryID');
  const end = pick(b, 'EndETagGantryID');
  const rs = start.slice(0, 3);
  const re = end.slice(0, 3);
  return {
    id: `${start}-${end}`, start, end,
    road: rs === re ? rs : `${rs}>${re}`,
    link: rs !== re,
    dir: start.at(-1), dirEnd: end.at(-1),
    name: unesc(pick(b, 'Description')),
    distanceKm: Number(pick(b, 'Distance')),
    path: null, geometry: null, lengthRatio: null,
    wkt: pick(b, 'Geometry'),
  };
});
{
  const ids = sections.map((s) => s.id);
  if (new Set(ids).size !== ids.length) throw new Error('duplicate section ids');
}
const gantryPos = {};
for (const b of readXml('ETag_0000_20261030.xml.gz').match(/<ETag>[\s\S]*?<\/ETag>/g) ?? []) {
  gantryPos[pick(b, 'ETagGantryID')] = toTM2(Number(pick(b, 'PositionLon')), Number(pick(b, 'PositionLat')));
}
const graphGantries = [...new Set(sections.flatMap((s) => [s.start, s.end]))].sort();
lap(`pairs ${sections.length}, graph gantries ${graphGantries.length}, positioned ${graphGantries.filter((g) => gantryPos[g]).length}`);

// --- 2. Vertex graph for geometry ---
const nodeIds = new Map();
const nodeXY = [];
const edges = [];
function nodeOf(lon, lat) {
  const key = `${lon},${lat}`;
  let id = nodeIds.get(key);
  if (id === undefined) {
    id = nodeXY.length;
    nodeIds.set(key, id);
    nodeXY.push(toTM2(Number(lon), Number(lat)));
    edges.push([]);
  }
  return id;
}
const wkts = [
  ...(readXml('SectionShape_0000_20261030.xml.gz').match(/<SectionShape>[\s\S]*?<\/SectionShape>/g) ?? []).map((b) => pick(b, 'Geometry')),
  ...sections.map((s) => s.wkt),
];
for (const wkt of wkts) {
  if (!wkt || !/^\s*LINESTRING/i.test(wkt)) continue;
  const pts = wkt.slice(wkt.indexOf('(') + 1, wkt.lastIndexOf(')')).split(',').map((p) => p.trim().split(/\s+/));
  let prev = -1;
  for (const [lon, lat] of pts) {
    if (!(Number.isFinite(Number(lon)) && Number.isFinite(Number(lat)))) { prev = -1; continue; }
    const id = nodeOf(lon, lat);
    if (prev >= 0 && prev !== id) {
      edges[prev].push([id, Math.hypot(nodeXY[id][0] - nodeXY[prev][0], nodeXY[id][1] - nodeXY[prev][1])]);
    }
    prev = id;
  }
}
const NN = nodeXY.length;
const NXs = Float64Array.from(nodeXY, (p) => p[0]);
const NYs = Float64Array.from(nodeXY, (p) => p[1]);
lap(`road vertices ${NN}`);

// Binary min-heap of [priority, value]
class Heap {
  constructor() { this.a = []; }
  get size() { return this.a.length; }
  push(p, v) {
    const a = this.a;
    a.push([p, v]);
    let i = a.length - 1;
    while (i > 0) {
      const j = (i - 1) >> 1;
      if (a[j][0] < a[i][0] || (a[j][0] === a[i][0] && a[j][1] <= a[i][1])) break;
      [a[i], a[j]] = [a[j], a[i]];
      i = j;
    }
  }
  pop() {
    const a = this.a;
    const top = a[0];
    const last = a.pop();
    if (a.length) {
      a[0] = last;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1;
        const r = l + 1;
        let m = i;
        const less = (x, y) => a[x][0] < a[y][0] || (a[x][0] === a[y][0] && a[x][1] < a[y][1]);
        if (l < a.length && less(l, m)) m = l;
        if (r < a.length && less(r, m)) m = r;
        if (m === i) break;
        [a[i], a[m]] = [a[m], a[i]];
        i = m;
      }
    }
    return top;
  }
}

// Dijkstra in a corridor around the straight line between two positions.
// Gaps in the vertex graph up to GAP metres can be crossed only forwards, along the direction of travel.
const GAP = 60;
function route(a, b, corridor) {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const len2 = dx * dx + dy * dy || 1;
  const inside = [];
  for (let i = 0; i < NN; i++) {
    const t = Math.max(0, Math.min(1, ((NXs[i] - a[0]) * dx + (NYs[i] - a[1]) * dy) / len2));
    if (Math.hypot(NXs[i] - a[0] - t * dx, NYs[i] - a[1] - t * dy) <= corridor) inside.push(i);
  }
  const nearest = (p) => {
    let best = -1;
    let bd = Infinity;
    for (const i of inside) {
      const d = Math.hypot(NXs[i] - p[0], NYs[i] - p[1]);
      if (d < bd) { bd = d; best = i; }
    }
    return [best, bd];
  };
  const [from, snapA] = nearest(a);
  const [to, snapB] = nearest(b);
  if (from < 0 || to < 0) return null;
  const set = new Set(inside);
  const cell = new Map();
  const ck = (cx, cy) => cx * 65536 + cy;
  for (const i of inside) {
    const k = ck(Math.floor(NXs[i] / GAP), Math.floor(NYs[i] / GAP));
    if (!cell.has(k)) cell.set(k, []);
    cell.get(k).push(i);
  }
  const dist = new Map([[from, 0]]);
  const prev = new Map();
  const heap = new Heap();
  heap.push(0, from);
  const done = new Set();
  while (heap.size) {
    const [d, u] = heap.pop();
    if (done.has(u)) continue;
    done.add(u);
    if (u === to) break;
    const relax = (v, w) => {
      if (!set.has(v)) return;
      if (d + w < (dist.get(v) ?? Infinity)) {
        dist.set(v, d + w);
        prev.set(v, u);
        heap.push(d + w, v);
      }
    };
    for (const [v, w] of edges[u]) relax(v, w);
    const [ux, uy] = [NXs[u], NYs[u]];
    const [cx, cy] = [Math.floor(ux / GAP), Math.floor(uy / GAP)];
    for (let i = -1; i <= 1; i++) {
      for (let j = -1; j <= 1; j++) {
        for (const v of cell.get(ck(cx + i, cy + j)) ?? []) {
          const [ex, ey] = [NXs[v] - ux, NYs[v] - uy];
          const w = Math.hypot(ex, ey);
          if (v !== u && w <= GAP && ex * dx + ey * dy > 0) relax(v, w + 5);
        }
      }
    }
  }
  if (!dist.has(to)) return null;
  const chain = [to];
  while (chain.at(-1) !== from) chain.push(prev.get(chain.at(-1)));
  chain.reverse();
  return { pts: chain.map((i) => nodeXY[i]), snapA, snapB };
}
const polyLength = (pts) => pts.slice(1).reduce((n, p, i) => n + Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]), 0);

// --- 3. Gantries with no position: place by mileage along the route between neighbours that have one ---
const placedByMileage = [];
{
  const groups = new Map();
  for (const g of graphGantries) {
    const k = g.slice(0, 3) + g.at(-1);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(g);
  }
  for (const [k, list] of groups) {
    const dir = k.at(-1);
    const ids = list.sort((p, q) => mileage(p) - mileage(q));
    for (let i = 0; i < ids.length; i++) {
      if (gantryPos[ids[i]]) continue;
      let lo = i - 1;
      let hi = i + 1;
      while (lo >= 0 && !gantryPos[ids[lo]]) lo--;
      while (hi < ids.length && !gantryPos[ids[hi]]) hi++;
      if (lo < 0 || hi >= ids.length) throw new Error(`cannot place gantry ${ids[i]}`);
      const [from, to] = dir === 'S' ? [ids[lo], ids[hi]] : [ids[hi], ids[lo]];
      const r = route(gantryPos[from], gantryPos[to], 3000);
      if (!r) throw new Error(`no route to place gantry ${ids[i]}`);
      const total = polyLength(r.pts);
      let want = (Math.abs(mileage(ids[i]) - mileage(from)) / Math.abs(mileage(to) - mileage(from))) * total;
      for (let q = 1; q < r.pts.length; q++) {
        const [p, c] = [r.pts[q - 1], r.pts[q]];
        const len = Math.hypot(c[0] - p[0], c[1] - p[1]);
        if (want <= len) {
          gantryPos[ids[i]] = [p[0] + ((c[0] - p[0]) * want) / len, p[1] + ((c[1] - p[1]) * want) / len];
          break;
        }
        want -= len;
      }
      if (!gantryPos[ids[i]]) gantryPos[ids[i]] = r.pts.at(-1);
      placedByMileage.push(ids[i]);
    }
  }
}
lap(`gantries placed by mileage: ${placedByMileage.join(' ')}`);

// --- 4. Section geometry ---
const CORRIDORS = [800, 1500, 3000, 6000, 12000];
for (const s of sections) {
  const a = gantryPos[s.start];
  const b = gantryPos[s.end];
  const want = s.distanceKm * 1000;
  let best = null;
  for (const corridor of CORRIDORS) {
    const r = route(a, b, corridor);
    if (!r || r.snapA > 300 || r.snapB > 300) continue;
    const len = polyLength([a, ...r.pts, b]);
    const ok = len / want >= 0.8 && len / want <= 1.25 || Math.abs(len - want) <= 150;
    if (ok) { best = { ...r }; break; }
  }
  const raw = best ? [a, ...best.pts, b] : [a, b];
  s.geometry = best ? 'routed' : 'straight-fallback';
  s.lengthRatio = Number((polyLength(raw) / want).toFixed(3));
  s.gantryPlacedByMileage = placedByMileage.includes(s.start) || placedByMileage.includes(s.end);
  const path = [];
  raw.forEach((p, i) => {
    const last = path.at(-1);
    if (last && i < raw.length - 1 && Math.hypot(p[0] - last[0], p[1] - last[1]) < 150) return; // thin to about 150 m
    path.push([Math.round(p[0]), Math.round(p[1])]);
  });
  s.path = path;
  s.exactLength = polyLength(raw);
  delete s.wkt;
}
lap(`geometry: routed ${sections.filter((s) => s.geometry === 'routed').length}, straight ${sections.filter((s) => s.geometry !== 'routed').length}`);

// section midpoint (by length along the path)
function midpoint(path) {
  const total = polyLength(path);
  let want = total / 2;
  for (let i = 1; i < path.length; i++) {
    const [p, q] = [path[i - 1], path[i]];
    const len = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (want <= len && len > 0) return [p[0] + ((q[0] - p[0]) * want) / len, p[1] + ((q[1] - p[1]) * want) / len];
    want -= len;
  }
  return path.at(-1);
}

// --- 5. Counties of gantries and section midpoints (geopandas, one polygon set) ---
const mids = sections.map((s) => midpoint(s.path));
const gantryList = graphGantries;
const pts = [...gantryList.map((g) => gantryPos[g]), ...mids];
const located = JSON.parse(execFileSync(PY, ['-I', GEO, 'locate', root], { input: JSON.stringify(pts), encoding: 'utf8', maxBuffer: 1 << 28 }));
const gCounty = new Map(gantryList.map((g, i) => [g, located[i]]));
sections.forEach((s, i) => { s.county = located[gantryList.length + i]; });
const countyNames = [...new Set(located.filter(Boolean))].sort();
lap(`counties with gantries or sections: ${countyNames.length} (${countyNames.join('、')}); unlocated ${located.filter((c) => !c).length}`);

// --- 6. Shortest paths in the gantry graph ---
const gIdx = new Map(gantryList.map((g, i) => [g, i]));
const NG = gantryList.length;
const secStart = sections.map((s) => gIdx.get(s.start));
const adj = Array.from({ length: NG }, () => []);
sections.forEach((s, i) => adj[secStart[i]].push([gIdx.get(s.end), s.distanceKm, i]));
const prevSec = [];
const reach = [];
for (let o = 0; o < NG; o++) {
  const dist = new Float64Array(NG).fill(Infinity);
  const ps = new Int32Array(NG).fill(-1);
  dist[o] = 0;
  const h = new Heap();
  h.push(0, o);
  const fin = new Uint8Array(NG);
  while (h.size) {
    const [d, u] = h.pop();
    if (fin[u]) continue;
    fin[u] = 1;
    for (const [v, w, si] of adj[u]) {
      if (d + w < dist[v] - 1e-12) { dist[v] = d + w; ps[v] = si; h.push(dist[v], v); }
    }
  }
  prevSec.push(ps);
  reach.push(dist);
}
function pathOf(o, d) {
  const ps = prevSec[o];
  if (o === d || !Number.isFinite(reach[o][d])) return null;
  const out = [];
  let cur = d;
  while (cur !== o) {
    const si = ps[cur];
    out.push(si);
    cur = secStart[si];
  }
  return out;
}
lap('all-pairs shortest paths done');

// --- 7. Trips ---
const db = join(root, 'warehouse/taiwan_region.sqlite');
const sql = (q) => execFileSync('sqlite3', ['-separator', ',', db, q], { encoding: 'utf8', maxBuffer: 1 << 30 }).trim();
const NS = sections.length;
const CIDX = new Map(countyNames.map((c, i) => [c, i]));
const NC = countyNames.length;
const OTHER = NC; // index of 其他
const gCountyIdx = gantryList.map((g) => (gCounty.get(g) ? CIDX.get(gCounty.get(g)) : OTHER));

function loadYear(ym, wantOd) {
  const days = sql(`select distinct 日期 from tdcs_od_hour where substr(日期,1,7)='${ym}' order by 1`).split('\n');
  const hoursPerDay = sql(`select count(*) from (select 日期,小時 from tdcs_od_hour where substr(日期,1,7)='${ym}' group by 1,2)`);
  const rows = sql(`select 小時,起點門架,終點門架,sum(旅次) from tdcs_od_hour where substr(日期,1,7)='${ym}' group by 1,2,3`).split('\n');
  const seen = new Set();
  const flow = new Float64Array(NS * 24);
  const orig = wantOd ? new Float64Array(NS * 24 * (NC + 1)) : null;
  const dest = wantOd ? new Float64Array(NS * 24 * (NC + 1)) : null;
  const st = { tripsAll: 0, tripsSameGantry: 0, tripsUnknownGantry: 0, tripsNoPath: 0, tripsRouted: 0, tripKmRouted: 0, odRows: rows.length, odPairsRouted: 0 };
  const unknown = {};
  const noPath = {};
  const pairSeen = new Set();
  for (const line of rows) {
    const [hs, o, d, ts] = line.split(',');
    const h = Number(hs);
    const t = Number(ts);
    st.tripsAll += t;
    seen.add(o);
    seen.add(d);
    if (o === d) { st.tripsSameGantry += t; continue; }
    const oi = gIdx.get(o);
    const di = gIdx.get(d);
    if (oi === undefined || di === undefined) {
      st.tripsUnknownGantry += t;
      for (const g of [o, d]) if (!gIdx.has(g)) unknown[g] = (unknown[g] ?? 0) + t;
      continue;
    }
    const p = pathOf(oi, di);
    if (!p) { st.tripsNoPath += t; noPath[`${o}>${d}`] = (noPath[`${o}>${d}`] ?? 0) + t; continue; }
    st.tripsRouted += t;
    pairSeen.add(`${o}>${d}`);
    const co = gCountyIdx[oi];
    const cd = gCountyIdx[di];
    for (const si of p) {
      const k = si * 24 + h;
      flow[k] += t;
      st.tripKmRouted += t * sections[si].distanceKm;
      if (wantOd) {
        orig[k * (NC + 1) + co] += t;
        dest[k * (NC + 1) + cd] += t;
      }
    }
  }
  st.odPairsRouted = pairSeen.size;
  const total = st.tripsAll - st.tripsSameGantry;
  st.shareUnknownGantry = Number((st.tripsUnknownGantry / total).toFixed(5));
  st.shareNoPath = Number((st.tripsNoPath / total).toFixed(5));
  st.shareRouted = Number((st.tripsRouted / total).toFixed(5));
  st.tripKmRouted = Math.round(st.tripKmRouted);
  const noPathTop = Object.entries(noPath).sort((p, q) => q[1] - p[1]).slice(0, 10);
  return { days, hoursPerDay: Number(hoursPerDay), seen, flow, orig, dest, stats: st, unknown, noPathTop, noPathPairs: Object.keys(noPath).length };
}
const Y24 = loadYear('2024-09', false);
lap('2024 loaded');
const Y26 = loadYear('2026-09', true);
lap('2026 loaded');
for (const y of [Y24, Y26]) {
  if (y.days.length !== 10 || y.hoursPerDay !== 240) throw new Error(`unexpected coverage ${y.days.length} days, ${y.hoursPerDay} day-hours`);
}

// --- 8. Hourly means per section ---
function hourly(Y, s, i) {
  // 01F3169N/S are placed by mileage and never appear in M08A in either year, but trips do pass them,
  // so their sections carry inferred pass-through flow instead of reading as blank.
  const known = (g) => Y.seen.has(g) || placedByMileage.includes(g);
  const exists = known(s.start) && known(s.end);
  if (!exists) return { exists, arr: new Array(24).fill(null) };
  const arr = [];
  for (let h = 0; h < 24; h++) {
    const m = Y.flow[i * 24 + h] / Y.days.length;
    arr.push(m < 10 ? null : Math.round(m));
  }
  return { exists, arr };
}
let withheld26 = 0;
let withheld24 = 0;
sections.forEach((s, i) => {
  const a = hourly(Y26, s, i);
  const b = hourly(Y24, s, i);
  s.hourly2026 = a.arr;
  s.hourly2024 = b.arr;
  s.inData = { 2024: b.exists, 2026: a.exists };
  if (a.exists) withheld26 += a.arr.filter((v) => v === null).length;
  if (b.exists) withheld24 += b.arr.filter((v) => v === null).length;
});

// --- 9. County mix per section (2026), cells under 10 merged into 其他 ---
const COUNTY_KEYS = [...countyNames, '其他'];
function mixCells(sum) {
  // sum: Float64Array(NC+1) of trip totals over the days; returns flat [idx, mean, ...] sorted by size
  const cells = [];
  let other = 0;
  for (let c = 0; c <= NC; c++) {
    const m = sum[c] / Y26.days.length;
    if (m <= 0) continue;
    if (c === OTHER || m < 10) other += m;
    else cells.push([c, Math.round(m)]);
  }
  cells.sort((p, q) => q[1] - p[1] || p[0] - q[0]);
  if (other >= 10) cells.push([OTHER, Math.round(other)]);
  return cells.flat();
}
const od = { year: 2026, days: Y26.days.length, unit: '車次／平日（該小時，所有車種）', minCell: 10, counties: COUNTY_KEYS, format: 'sections[id] = { o, d, O, D }；o／d 為 24 個小時、各是 [縣市索引, 平均, ...]，空陣列＝該小時沒有可顯示的格；O／D 為全日', sections: {} };
let cellsKept = 0;
let hoursEmpty = 0;
sections.forEach((s, i) => {
  if (!s.inData[2026]) return; // a section whose gantries are absent from the 2026 data has no 2026 figures, same as hourly2026
  const ent = { o: [], d: [], O: null, D: null };
  const dayO = new Float64Array(NC + 1);
  const dayD = new Float64Array(NC + 1);
  for (let h = 0; h < 24; h++) {
    const base = (i * 24 + h) * (NC + 1);
    const so = Y26.orig.subarray(base, base + NC + 1);
    const sd = Y26.dest.subarray(base, base + NC + 1);
    for (let c = 0; c <= NC; c++) { dayO[c] += so[c]; dayD[c] += sd[c]; }
    const co = mixCells(so);
    const cd = mixCells(sd);
    ent.o.push(co);
    ent.d.push(cd);
    cellsKept += (co.length + cd.length) / 2;
    if (!co.length) hoursEmpty++;
  }
  ent.O = mixCells(dayO);
  ent.D = mixCells(dayD);
  if (ent.o.every((x) => !x.length) && !ent.O.length) return; // no flow at all
  od.sections[s.id] = ent;
});

// --- 10. Top 3 per hour for the 車流 lens ---
function top3(key) {
  return Array.from({ length: 24 }, (_, h) => sections
    .filter((s) => s[key][h] !== null)
    .sort((p, q) => q[key][h] - p[key][h] || (p.id < q.id ? -1 : 1))
    .slice(0, 3)
    .map((s) => ({ id: s.id, name: s.name, road: s.road, dir: s.dir, v: s[key][h] })));
}
const top3_2026 = top3('hourly2026');
const top3_2024 = top3('hourly2024');

// --- 11. Write ---
const fmtList = (o) => Object.entries(o).sort((p, q) => q[1] - p[1]).slice(0, 8);
const noFlowSections = sections.filter((s) => s.hourly2026.every((v) => v === null)).length;
const limits = [
  '路線是用門架對距離在門架路網上推算的最短路徑，不是每輛車的實際行駛路線；一趟旅次的每一段都算進去',
  '每趟旅次整筆算在 M08A 記錄的那個小時，沒有依行駛時間往後遞移，所以長途旅次的後段會落在錯的小時',
  '這是車次的量，沒有車速；車多不等於塞車，也不代表壅塞',
  '國 2、國 4、國 6、國 8、國 10 沒有電子收費門架，所以沒有流量，只畫路線',
  '起訖是同一個門架的旅次不計；起訖門架不在路網的旅次不計，另有少數起訖查不到路徑；各年數字見 stats',
  '每小時平均低於 10 的格子不顯示；縣市起訖低於 10 的格子併入「其他」，併完仍低於 10 就不顯示',
  ...(Y24.stats.tripsUnknownGantry ? [`2024 年有 ${Y24.stats.tripsUnknownGantry} 趟（${(Y24.stats.shareUnknownGantry * 100).toFixed(1)}%）的起點或終點門架 ${Object.keys(Y24.unknown).join('、')} 不在 2026 年的門架對路網裡，無法推算路線，所以 2024 年數字相對偏低，兩年比較時要記得`] : []),
  `兩年各只有 10 個平日（2024-09、2026-09），不能代表整年或假日；${Y24.days[0]} 起與 ${Y26.days[0]} 起各 10 天`,
  `路段線形由路網找出，長度對官方距離的比值要在 0.8～1.25 才採用；${sections.filter((s) => s.geometry !== 'routed').length} 段找不到合格路徑，畫成門架間直線；${placedByMileage.length} 個門架沒有座標，依里程放置`,
];
const stats = {
  sections: NS,
  sectionsSameRoad: sections.filter((s) => !s.link).length,
  sectionsCrossRoad: sections.filter((s) => s.link).length,
  gantriesInGraph: NG,
  gantriesPlacedByMileage: placedByMileage,
  geometry: {
    routed: sections.filter((s) => s.geometry === 'routed').length,
    straightFallback: sections.filter((s) => s.geometry !== 'routed').length,
    straightFallbackIds: sections.filter((s) => s.geometry !== 'routed').map((s) => s.id),
    lengthRatioMin: Math.min(...sections.map((s) => s.lengthRatio)),
    lengthRatioMax: Math.max(...sections.map((s) => s.lengthRatio)),
    lengthRatioMedian: [...sections.map((s) => s.lengthRatio)].sort((p, q) => p - q)[NS >> 1],
  },
  sectionsWithNoFlow2026: noFlowSections,
  hourCellsWithheld: { 2024: withheld24, 2026: withheld26 },
  year2024: { days: Y24.days, ...Y24.stats, unknownGantries: fmtList(Y24.unknown), noPathPairs: Y24.noPathPairs, noPathTop: Y24.noPathTop },
  year2026: { days: Y26.days, ...Y26.stats, unknownGantries: fmtList(Y26.unknown), noPathPairs: Y26.noPathPairs, noPathTop: Y26.noPathTop },
  od: { cellsKept, emptyOriginHours: hoursEmpty, sectionsWithOd: Object.keys(od.sections).length },
};
const gantries = gantryList.map((g) => ({ id: g, x: Math.round(gantryPos[g][0]), y: Math.round(gantryPos[g][1]), county: gCounty.get(g) ?? null, placedByMileage: placedByMileage.includes(g), seen: { 2024: Y24.seen.has(g), 2026: Y26.seen.has(g) } }));
mkdirSync(outdir, { recursive: true });
writeFileSync(join(outdir, 'network.json'), JSON.stringify({
  source: '交通部高速公路局 TDCS M08A（旅次起訖，每小時）；eTag 門架對與線形（ETagPair、ETag、SectionShape，2026-10-30 版）',
  crs: 'EPSG:3826',
  periods: { 2024: '2024 年 9 月 10 個平日的每小時平均', 2026: '2026 年 9 月 10 個平日的每小時平均' },
  unit: '車次／小時（所有車種）',
  limits,
  stats,
  top3: { 2026: top3_2026, 2024: top3_2024 },
  gantries,
  sections: sections.map(({ exactLength, ...s }) => s),
}));
writeFileSync(join(outdir, 'od.json'), JSON.stringify(od));

// --- 12. Independent spot check: the first 01F section is the only way out of gantry 01F0005S ---
{
  const s0 = sections.find((s) => s.id === '01F0005S-01F0017S');
  const i0 = sections.indexOf(s0);
  const outgoing = sections.filter((s) => s.start === '01F0005S').length;
  const raw = Number(sql(`select sum(旅次) from tdcs_od_hour where substr(日期,1,7)='2026-09' and 小時=8 and 起點門架='01F0005S' and 終點門架<>'01F0005S'`));
  const unreachable = Number(sql(`select coalesce(sum(旅次),0) from tdcs_od_hour where substr(日期,1,7)='2026-09' and 小時=8 and 起點門架='01F0005S' and 終點門架 in ('03F0394N','03F0394S')`));
  console.log('spot check 01F0005S-01F0017S hour 8 2026: outgoing edges', outgoing, 'SQL mean', ((raw - unreachable) / 10).toFixed(2), 'network flow', (Y26.flow[i0 * 24 + 8] / 10).toFixed(2));
}

// --- Report ---
const bytes = (f) => readFileSync(join(outdir, f)).length;
console.log('\n=== build_network report ===');
console.log('sections', NS, '(same-road', stats.sectionsSameRoad, ', cross-road', stats.sectionsCrossRoad, ') gantries', NG);
console.log('geometry', stats.geometry);
for (const y of ['year2024', 'year2026']) {
  const { days, unknownGantries, noPathTop, ...rest } = stats[y];
  console.log(y, rest);
  console.log('  unknown gantries (not in ETagPair graph):', unknownGantries);
  console.log('  top no-path pairs:', noPathTop.slice(0, 5));
}
console.log('hour cells withheld (<10)', stats.hourCellsWithheld, '; sections with no 2026 flow', noFlowSections);
console.log('od', stats.od);
console.log('top 3 per hour, 2026:');
top3_2026.forEach((t, h) => console.log(String(h).padStart(2), t.map((x) => `${x.name}(${x.road}${x.dir}) ${x.v}`).join(' | ')));
console.log('network.json bytes', bytes('network.json'), 'od.json bytes', bytes('od.json'));
lap('done');
