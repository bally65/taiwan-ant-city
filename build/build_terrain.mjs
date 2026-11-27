#!/usr/bin/env node
// Downsample the 20 m DSM GeoTIFF into coarse grids for the 3D prototype.
// Standard library only. Assumes an uncompressed little-endian Float32 strip TIFF,
// and checks that assumption against the file's tags before reading pixels.
//
// Usage: node build_terrain.mjs <input.tif> <outdir> [cellMetres ...]
// Output per size: terrain_<size>m.bin (Int16 LE, metres, row 0 = north, -32768 = no data)
//                  terrain_<size>m.json (grid geometry and statistics)
//
// T10: the one NoData hole on the 新竹縣／苗栗縣 border is filled from the patch that build_patch.py writes
// (realestate_lvr/data/terrain/copernicus_glo30/derived/hole_patch_20m.json + .f32). Only source cells that are
// NoData *and* have a non-NaN patch value are replaced, before the block mean. The script stops if the patch is
// missing or does not match its own json, so it can never quietly write an unpatched terrain.

import { openSync, readSync, writeFileSync, mkdirSync, fstatSync, existsSync, readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const [input, outdir, ...sizeArgs] = process.argv.slice(2);
if (!input || !outdir) {
  console.error('usage: build_terrain.mjs <input.tif> <outdir> [cellMetres ...]');
  process.exit(2);
}
const sizes = (sizeArgs.length ? sizeArgs : ['400', '800']).map(Number);
const SOURCE_CELL = 20;
const NODATA_OUT = -32768;

// --- Fill patch (required) ---
const HERE = dirname(fileURLToPath(import.meta.url));
const PATCH_JSON = join(HERE, '..', '..', 'data', 'terrain', 'copernicus_glo30', 'derived', 'hole_patch_20m.json');
if (!existsSync(PATCH_JSON)) {
  console.error(`缺補片檔：${PATCH_JSON}\n先跑 build_patch.py；沒有補片不輸出地形。`);
  process.exit(3);
}
const patch = JSON.parse(readFileSync(PATCH_JSON, 'utf8'));
const PATCH_BIN = join(dirname(PATCH_JSON), patch.binFile);
if (!existsSync(PATCH_BIN)) {
  console.error(`缺補片檔：${PATCH_BIN}\n先跑 build_patch.py；沒有補片不輸出地形。`);
  process.exit(3);
}
const patchBuf = readFileSync(PATCH_BIN);
const patchSha = createHash('sha256').update(patchBuf).digest('hex');
if (patchBuf.length !== patch.rows * patch.cols * 4 || patchSha !== patch.binSha256) {
  console.error(`補片檔和它的 json 對不上（大小 ${patchBuf.length}，sha256 ${patchSha}）：${PATCH_BIN}`);
  process.exit(3);
}
const patchVal = new Float32Array(patchBuf.buffer.slice(patchBuf.byteOffset, patchBuf.byteOffset + patchBuf.length));

const fd = openSync(input, 'r');
const fileSize = fstatSync(fd).size;

function readAt(pos, len) {
  const b = Buffer.alloc(len);
  const got = readSync(fd, b, 0, len, pos);
  if (got !== len) throw new Error(`short read at ${pos}: ${got}/${len}`);
  return b;
}

// --- Parse the classic TIFF header ---
const head = readAt(0, 8);
if (head.toString('latin1', 0, 2) !== 'II' || head.readUInt16LE(2) !== 42) {
  throw new Error('expected classic little-endian TIFF');
}
const ifd = head.readUInt32LE(4);
const count = readAt(ifd, 2).readUInt16LE(0);
const entries = readAt(ifd + 2, count * 12);
const tags = new Map();
for (let i = 0; i < count; i++) {
  const e = entries.subarray(i * 12, i * 12 + 12);
  tags.set(e.readUInt16LE(0), { type: e.readUInt16LE(2), n: e.readUInt32LE(4), raw: Buffer.from(e.subarray(8)) });
}
const short = (t) => {
  const e = tags.get(t);
  if (!e) throw new Error(`missing tag ${t}`);
  return e.type === 3 ? e.raw.readUInt16LE(0) : e.raw.readUInt32LE(0);
};
const width = short(256);
const height = short(257);
if (short(258) !== 32 || short(259) !== 1 || short(339) !== 3 || short(277) !== 1 || short(278) !== 1) {
  throw new Error('expected uncompressed, one-band Float32, one row per strip');
}
const rowBytes = width * 4;
const offsets = (() => {
  const e = tags.get(273);
  if (e.n !== height) throw new Error(`strip count ${e.n} != height ${height}`);
  return readAt(e.raw.readUInt32LE(0), e.n * 4);
})();
const tiepoint = (() => {
  const e = tags.get(33922);
  const b = readAt(e.raw.readUInt32LE(0), 48);
  return [0, 8, 16, 24, 32, 40].map((o) => b.readDoubleLE(o));
})();
const nodata = Number(readAt(tags.get(42113).raw.readUInt32LE(0), tags.get(42113).n).toString('latin1').replace(/\0/g, ''));
const originX = tiepoint[3];
const originY = tiepoint[4];
console.log({ width, height, originX, originY, nodata, fileSize });
if (patch.dsmOriginX !== originX || patch.dsmOriginY !== originY || patch.cellMetres !== SOURCE_CELL
    || patch.row0 < 0 || patch.col0 < 0 || patch.row0 + patch.rows > height || patch.col0 + patch.cols > width) {
  console.error('補片的網格和 DSM 對不上');
  process.exit(3);
}

// --- Block-mean every requested size in a single pass ---
const grids = sizes.map((cell) => {
  if (cell % SOURCE_CELL) throw new Error(`cell ${cell} must be a multiple of ${SOURCE_CELL}`);
  const factor = cell / SOURCE_CELL;
  const cols = Math.ceil(width / factor);
  const rows = Math.ceil(height / factor);
  return { cell, factor, cols, rows, sum: new Float64Array(cols * rows), n: new Uint32Array(cols * rows) };
});

let srcValid = 0;
let srcNodata = 0;
let srcOther = 0;
let srcMin = Infinity;
let srcMax = -Infinity;
let patched = 0;
let patchMin = Infinity;
let patchMax = -Infinity;
const rowBuf = Buffer.alloc(rowBytes);
const row = new Float32Array(rowBuf.buffer, rowBuf.byteOffset, width);
if (rowBuf.byteOffset % 4) throw new Error('unaligned row buffer');

for (let y = 0; y < height; y++) {
  const got = readSync(fd, rowBuf, 0, rowBytes, offsets.readUInt32LE(y * 4));
  if (got !== rowBytes) throw new Error(`short row ${y}`);
  const py = y - patch.row0;
  const inPatchRow = py >= 0 && py < patch.rows;
  for (let x = 0; x < width; x++) {
    let v = row[x];
    if (v === nodata) {
      srcNodata++;
      const px = x - patch.col0;
      if (!inPatchRow || px < 0 || px >= patch.cols) continue;
      const p = patchVal[py * patch.cols + px];
      if (Number.isNaN(p)) continue;
      v = p;
      patched++;
      if (v < patchMin) patchMin = v;
      if (v > patchMax) patchMax = v;
    } else {
      if (!Number.isFinite(v) || v < -1000 || v > 5000) { srcOther++; continue; }
      srcValid++;
      if (v < srcMin) srcMin = v;
      if (v > srcMax) srcMax = v;
    }
    for (const g of grids) {
      const i = Math.floor(y / g.factor) * g.cols + Math.floor(x / g.factor);
      g.sum[i] += v;
      g.n[i]++;
    }
  }
}
console.log({ srcValid, srcNodata, srcOther, srcMin, srcMax, patched, patchMin, patchMax });
if (srcValid + srcNodata + srcOther !== width * height) throw new Error('pixel count mismatch');
if (patched !== patch.cellsFilled) throw new Error(`patched ${patched} cells, patch json says ${patch.cellsFilled}`);

// --- Write outputs ---
mkdirSync(outdir, { recursive: true });
for (const g of grids) {
  const out = new Int16Array(g.cols * g.rows);
  let land = 0;
  let min = Infinity;
  let max = -Infinity;
  for (let i = 0; i < out.length; i++) {
    if (g.n[i] === 0) { out[i] = NODATA_OUT; continue; }
    const m = Math.round(g.sum[i] / g.n[i]);
    out[i] = m;
    land++;
    if (m < min) min = m;
    if (m > max) max = m;
  }
  const name = `terrain_${g.cell}m`;
  writeFileSync(join(outdir, `${name}.bin`), Buffer.from(out.buffer));
  writeFileSync(join(outdir, `${name}.json`), JSON.stringify({
    source: '內政部 全臺灣20公尺網格數值地形模型 DSM（2025）不分幅_台灣',
    crs: 'EPSG:3826',
    cellMetres: g.cell,
    cols: g.cols,
    rows: g.rows,
    originX,
    originY,
    rowOrder: 'north-to-south',
    value: 'block mean of valid source cells, rounded to metres',
    nodata: NODATA_OUT,
    landCells: land,
    min,
    max,
    sourceStats: { srcValid, srcNodata, srcOther, srcMin, srcMax },
    patch: {
      what: '新竹縣／苗栗縣交界的內政部 NoData 連通區，取區塊平均之前用 Copernicus GLO-30 補值（srcNodata 仍計原始 NoData 格數）',
      source: patch.source,
      file: 'realestate_lvr/data/terrain/copernicus_glo30/derived/' + patch.binFile,
      binSha256: patch.binSha256,
      cellsFilled20m: patched,
      km2: patch.km2,
      seam: patch.seam,
      attribution: patch.attribution,
    },
  }, null, 1));
  console.log(`${name}: ${g.cols}x${g.rows} land=${land} min=${min} max=${max}`);
}
