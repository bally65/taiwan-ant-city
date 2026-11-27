"""Fill patch for the one NoData hole in the 內政部 20 m DSM (新竹縣／苗栗縣 交界山區), from Copernicus GLO-30.

Run with <家目錄>/.local/share/light-skills/venv/bin/python -I build_patch.py [realestate_lvr root]

What it does
  1. Finds the NoData connected region (4-connected) of the 內政部 DSM that contains the hole centre recorded
     in data/nodata_hole.json (or, if that file has been moved, the fixed centre below). Sea, 綠島 and the
     other scattered NoData cells are never touched.
  2. For every 20 m cell of that region: the cell's ground position (EPSG:3826) -> WGS84 lon/lat with pyproj
     -> bilinear interpolation on the Copernicus tile. No constant shift, no feathering.
     Both files say GTRasterTypeGeoKey = 2 (pixel-is-point): the tie point is the centre of pixel (0, 0).
     So 內政部 cell (r, c) is sampled at (ox + c*20, oy - r*20), and Copernicus pixel j is centred on lon0 + j/3600.
     (build_terrain.mjs / build_geo.py place 內政部 cells at ox + (c + 0.5)*20; that is the 10 m shift the page's
     資料說明 already mentions. The patch is sampled where 內政部 says the cell is, then drawn with the same shift as
     its neighbours, so the seam compares the same ground points.)
  3. Measures the seam: the ring of 內政部 valid cells within 500 m outside the region, Copernicus minus 內政部.
  4. Writes, next to the Copernicus source:
       derived/hole_patch_20m.f32   float32 LE, rows north->south, NaN = do not fill
       derived/hole_patch_20m.json  where the patch sits on the 20 m grid, counts, stats, seam, sha256
     and writes data/terrain_patch.json for the page (source, licence line, area, outline rings, seam).
build_terrain.mjs and build_geo.py both read derived/hole_patch_20m.* and refuse to run without them.
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import Transformer
from scipy import ndimage

HERE = Path(__file__).resolve().parent
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent
DSM = ROOT / "data" / "terrain" / "dsm_taiwan" / "extracted" / "DSM_tawiwan_V2025.tif"
COP_DIR = ROOT / "data" / "terrain" / "copernicus_glo30"
COP = COP_DIR / "Copernicus_DSM_COG_10_N24_00_E121_00_DEM.tif"
COP_SHA = "cdd4e1dc60a0da87a556e07e20f7c20b5dad21eca69e80aadff498743ea3f82f"
DERIVED = COP_DIR / "derived"
HOLE = HERE / "data" / "nodata_hole.json"
HOLE_BACKUP = HERE.parent / "theory_layer" / "backup" / "nodata_hole.json"
OUT_PAGE = HERE / "data" / "terrain_patch.json"
HOLE_CENTRE = (257333, 2710857)          # nodata_hole.json "centre"
LONLAT_BOX = (121.008, 24.448, 121.133, 24.570)
PAD_M = 2000
SEAM_M = 500
CELL = 20
ATTRIBUTION = ("produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 "
               "provided under COPERNICUS by the European Union and ESA; all rights reserved")


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def open_moi():
    f = open(DSM, "rb")
    head = f.read(8)
    assert head[:2] == b"II" and struct.unpack("<H", head[2:4])[0] == 42
    f.seek(struct.unpack("<I", head[4:8])[0])
    n = struct.unpack("<H", f.read(2))[0]
    raw = f.read(n * 12)
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack("<HHI", raw[i * 12:i * 12 + 8])
        tags[tag] = (typ, cnt, raw[i * 12 + 8:i * 12 + 12])

    def val(t):
        typ, _, b = tags[t]
        return struct.unpack("<H", b[:2])[0] if typ == 3 else struct.unpack("<I", b)[0]

    width, height = val(256), val(257)
    assert (val(258), val(259), val(339), val(277), val(278)) == (32, 1, 3, 1, 1)
    f.seek(struct.unpack("<I", tags[34735][2])[0])
    gk = struct.unpack(f"<{tags[34735][1]}H", f.read(2 * tags[34735][1]))
    kd = {gk[i]: gk[i + 3] for i in range(4, len(gk), 4)}
    if kd.get(1025) != 2:
        sys.exit(f"內政部 DSM 的 GTRasterTypeGeoKey 不是 2（pixel-is-point）：{kd.get(1025)}")
    f.seek(struct.unpack("<I", tags[273][2])[0])
    offs = np.frombuffer(f.read(4 * height), dtype="<u4")
    assert (np.diff(offs.astype(np.int64)) == width * 4).all()
    f.seek(struct.unpack("<I", tags[33922][2])[0])
    tp = struct.unpack("<6d", f.read(48))
    f.seek(struct.unpack("<I", tags[42113][2])[0])
    nodata = float(f.read(tags[42113][1]).decode("latin1").replace("\0", ""))
    arr = np.memmap(DSM, dtype="<f4", mode="r", offset=int(offs[0]), shape=(height, width))
    return arr, width, height, tp[3], tp[4], nodata


def open_cop():
    if sha256(COP) != COP_SHA:
        sys.exit(f"Copernicus 檔的 sha256 和下載時記的不同：{COP}")
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(COP)
    t = im.tag_v2
    scale, tie, keys = t.get(33550), t.get(33922), t.get(34735)
    # GeoKeyDirectory entries are (key, location, count, value); key 1025 GTRasterTypeGeoKey = 2 is pixel-is-point
    kd = {keys[i]: keys[i + 3] for i in range(4, len(keys), 4)}
    if im.size != (3600, 3600) or im.mode != "F" or tuple(tie[3:5]) != (121.0, 25.0) or abs(scale[0] - 1 / 3600) > 1e-15 \
            or abs(scale[1] - 1 / 3600) > 1e-15 or kd.get(1025) != 2 or kd.get(2048) != 4326:
        sys.exit(f"Copernicus 檔的標籤和預期不同：size={im.size} mode={im.mode} tie={tie} scale={scale} keys={kd}")
    a = np.asarray(im, dtype=np.float32)
    if a.shape != (3600, 3600):
        sys.exit(f"PIL 讀出的陣列形狀 {a.shape} 和標籤不符")
    return a, tie[3], tie[4], scale[0]


def bilinear(a, lon0, lat0, step, lon, lat):
    fx = (lon - lon0) / step                # pixel-is-point: centre of pixel j is lon0 + j * step
    fy = (lat0 - lat) / step
    j0, i0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - j0, fy - i0
    if j0.min() < 0 or i0.min() < 0 or j0.max() + 1 >= a.shape[1] or i0.max() + 1 >= a.shape[0]:
        sys.exit("有補值點落在 Copernicus 圖幅外")
    v00, v01, v10, v11 = a[i0, j0], a[i0, j0 + 1], a[i0 + 1, j0], a[i0 + 1, j0 + 1]
    st = np.stack([v00, v01, v10, v11])
    if not np.isfinite(st).all() or st.min() < -1000 or st.max() > 9000:
        sys.exit("Copernicus 在補值範圍內有無效值")
    return ((1 - tx) * (1 - ty) * v00 + tx * (1 - ty) * v01 + (1 - tx) * ty * v10 + tx * ty * v11).astype(np.float64)


def main():
    moi, W, H, ox, oy, nodata = open_moi()
    to_tm = Transformer.from_crs(4326, 3826, always_xy=True)
    to_ll = Transformer.from_crs(3826, 4326, always_xy=True)
    xs, ys = to_tm.transform([LONLAT_BOX[0], LONLAT_BOX[2], LONLAT_BOX[0], LONLAT_BOX[2]], [LONLAT_BOX[1], LONLAT_BOX[1], LONLAT_BOX[3], LONLAT_BOX[3]])
    c0 = max(0, int((min(xs) - PAD_M - ox) // CELL)); c1 = min(W, int((max(xs) + PAD_M - ox) // CELL) + 1)
    r0 = max(0, int((oy - max(ys) - PAD_M) // CELL)); r1 = min(H, int((oy - min(ys) + PAD_M) // CELL) + 1)
    win = np.asarray(moi[r0:r1, c0:c1], dtype=np.float32)
    valid = (win != nodata) & np.isfinite(win) & (win >= -1000) & (win <= 5000)
    lab, nlab = ndimage.label(~valid)
    hc = int((HOLE_CENTRE[0] - ox) // CELL) - c0, int((oy - HOLE_CENTRE[1]) // CELL) - r0
    k = lab[hc[1], hc[0]]
    if k == 0:
        sys.exit("缺口中心那一格不是 NoData")
    comp = lab == k
    if comp[0].any() or comp[-1].any() or comp[:, 0].any() or comp[:, -1].any():
        sys.exit("缺口連通區碰到搜尋視窗邊緣，可能接到海或別的 NoData")
    n_fill = int(comp.sum())
    rr, cc = np.nonzero(comp)
    pr0, pr1, pc0, pc1 = rr.min(), rr.max() + 1, cc.min(), cc.max() + 1

    cop, lon0, lat0, step = open_cop()
    # fill values at the hole cells
    gx = ox + (c0 + cc) * CELL               # pixel-is-point ground position of the 內政部 cell
    gy = oy - (r0 + rr) * CELL
    lon, lat = to_ll.transform(gx, gy)
    fill = bilinear(cop, lon0, lat0, step, np.asarray(lon), np.asarray(lat))
    patch = np.full((pr1 - pr0, pc1 - pc0), np.nan, dtype=np.float32)
    patch[rr - pr0, cc - pc0] = fill.astype(np.float32)

    # seam: MOI-valid cells within SEAM_M outside the hole
    dist = ndimage.distance_transform_edt(~comp) * CELL
    seam = (dist > 0) & (dist <= SEAM_M) & valid
    sr, sc = np.nonzero(seam)
    slon, slat = to_ll.transform(ox + (c0 + sc) * CELL, oy - (r0 + sr) * CELL)
    d = bilinear(cop, lon0, lat0, step, np.asarray(slon), np.asarray(slat)) - win[sr, sc].astype(np.float64)
    q1, med, q3 = np.percentile(d, [25, 50, 75])
    seam_stats = dict(cells=int(d.size), widthMetres=SEAM_M, medianMetres=round(float(med), 2), iqrMetres=round(float(q3 - q1), 2),
                      q1Metres=round(float(q1), 2), q3Metres=round(float(q3), 2), maxAbsMetres=round(float(np.abs(d).max()), 2),
                      meanMetres=round(float(d.mean()), 2), sign="Copernicus minus 內政部")
    print("fill cells", n_fill, "km2", round(n_fill * CELL * CELL / 1e6, 2), "fill min/max/mean", round(float(fill.min()), 1), round(float(fill.max()), 1), round(float(fill.mean()), 1))
    print("seam", seam_stats)
    if abs(med) > 15:
        sys.exit(f"接縫中位數 {med:.1f} 公尺，超過 15 公尺：照 T10 卡第 7 節停下來，不輸出補片")

    DERIVED.mkdir(parents=True, exist_ok=True)
    binp = DERIVED / "hole_patch_20m.f32"
    binp.write_bytes(patch.astype("<f4").tobytes())
    meta = dict(
        what="內政部 20 m DSM 新竹縣／苗栗縣交界 NoData 連通區的補值，Copernicus GLO-30 雙線性內插到內政部 20 m 格心",
        grid="內政部 DSM 20 m 網格（EPSG:3826，原點同 terrain_<size>m.json）；row0/col0 是內政部原始格的列、行",
        sampling="兩個檔的 GTRasterTypeGeoKey 都是 2（pixel-is-point）：內政部格 (r, c) 取 (originX + c*20, originY - r*20) 的位置，Copernicus 像素 j 的中心在 121 + j/3600 度",
        dsmOriginX=ox, dsmOriginY=oy, cellMetres=CELL,
        row0=int(r0 + pr0), col0=int(c0 + pc0), rows=int(pr1 - pr0), cols=int(pc1 - pc0),
        originX=float(ox + (c0 + pc0) * CELL), originY=float(oy - (r0 + pr0) * CELL),
        rowOrder="north-to-south", dtype="float32 little-endian", fillValue="NaN = 不補（不在缺口連通區）",
        cellsFilled=n_fill, km2=round(n_fill * CELL * CELL / 1e6, 2),
        fillMinMetres=round(float(fill.min()), 1), fillMaxMetres=round(float(fill.max()), 1), fillMeanMetres=round(float(fill.mean()), 1),
        method="格心 EPSG:3826 → WGS84（pyproj）→ Copernicus 雙線性內插；不加常數、不羽化",
        seam=seam_stats,
        source=COP.name, sourceSha256=COP_SHA, sourceVerticalDatum="EGM2008",
        attribution=ATTRIBUTION,
        binFile=binp.name, binBytes=binp.stat().st_size, binSha256=sha256(binp),
    )
    (DERIVED / "hole_patch_20m.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    # page file: outline rings (x, y only) from nodata_hole.json
    hp = HOLE if HOLE.exists() else HOLE_BACKUP
    hole = json.load(open(hp, encoding="utf-8"))
    # the two county pieces share the county border inside the hole; the page draws only the outer outline of their union
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    u = unary_union([Polygon([(v[0], v[1]) for v in p["ring"]]) for p in hole["pieces"]])
    if u.geom_type != "Polygon":
        sys.exit(f"缺口外框合併後不是單一多邊形：{u.geom_type}")
    rings = [[[int(round(x)), int(round(y))] for x, y in r.coords] for r in [u.exterior] + list(u.interiors)]
    page = dict(
        what="新竹縣、苗栗縣交界山區，內政部 DSM 沒有資料的一塊，用 Copernicus GLO-30 補上",
        source="Copernicus GLO-30 DSM（30 m，" + COP.name + "）",
        attribution=ATTRIBUTION,
        km2=meta["km2"], cellsFilled=n_fill, fillMinMetres=meta["fillMinMetres"], fillMaxMetres=meta["fillMaxMetres"], fillMeanMetres=meta["fillMeanMetres"],
        seam=seam_stats,
        outline="內政部 NoData 連通區的外框：nodata_hole.json 兩個縣市片（邊界簡化 60 m）合併後的外環；第一個環是外框，其餘是洞",
        outlineKm2=round(u.area / 1e6, 2), centre=list(hole["centre"]), rings=rings,
    )
    OUT_PAGE.write_text(json.dumps(page, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("wrote", binp, meta["binBytes"], "bytes;", OUT_PAGE)


main()
