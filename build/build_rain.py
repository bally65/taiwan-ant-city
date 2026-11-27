"""現在的雨：氣象署雷達合成回波＋衛星雲圖 → data/rain/（T13 卡 4.1、4.2b 第 1–2 項）。

每跑一次做三件事：
  1. 雷達回波 O-A0059-001.json（921×881 格，0.0125 度，TWD67 經緯度，單位 dBZ）。
     先只讀檔案開頭 4 KB 取觀測時間；這個時間已經存過就不下載整份（約 8.9 MB）。
     新的才下載整份，裁到東經 119.0–122.5、北緯 21.5–25.8（281×345 格），
     把 dBZ 壓成 0–255 的整數，寫成 data/rain/frames/<觀測時間>.json（base64）。
     原始檔處理完搬到 ~/.Trash，不留在專案裡。
  2. 衛星雲圖 O-C0042-004.jpg（高解析台灣紅外線黑白衛星雲圖）。先讀同名 .json 取觀測時間，
     新的才下載圖檔，原樣存成 data/rain/clouds/<觀測時間>.jpg，不改內容。
  3. 更新 data/rain/index.json（依時間排序的清單，雷達與雲圖各最多 24 張＝4 小時），
     超過的舊檔搬到 ~/.Trash。第一次跑時另寫 data/rain/grid.json（裁切範圍的 EPSG:3826 座標）。

壓縮碼（每格 1 個位元組）：
  0       ＝ 原始值 −999（雷達觀測範圍外，或經品管流程移除）
  1       ＝ 原始值 −99（資料無效值）
  2..255  ＝ dBZ = DBZ_MIN + (碼 − 2) × DBZ_STEP；DBZ_MIN = −20，DBZ_STEP = 0.5，
            可表示 −20.0 到 106.5 dBZ，量化誤差最多 0.25 dBZ；超出範圍的值夾到兩端並計數。
列的順序：第 0 列是最北（北緯 25.8），由北往南；每列由西往東。

任何一步失敗（連線、格式、格數不是 921×881、數值不是有限數）：印出原因、以非零結束碼退出，
不寫那一份的檔。雷達與雲圖互不影響：一邊失敗，另一邊照常存。

資料來源與顯名（政府資料開放授權條款第 1 版，附件「顯名聲明」）：
  提供機關／交通部中央氣象署 雷達合成回波（O-A0059-001）、高解析台灣紅外線黑白衛星雲圖（O-C0042-004）
  此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，
  使用者於遵守本條款各項規定之前提下，得利用之。https://data.gov.tw/license

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_rain.py
      加 --no-clouds 只收雷達；加 --no-radar 只收雲圖。
需要 numpy 與 pyproj（pyproj 只在第一次寫 grid.json 時用；沒有 pyproj 就停下來，不猜座標）。
"""
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "rain"
FRAMES = OUT / "frames"
CLOUDS = OUT / "clouds"
TMP = OUT / ".tmp"
INDEX = OUT / "index.json"
GRID = OUT / "grid.json"
TRASH = Path.home() / ".Trash"

BUCKET = "https://cwaopendata.s3.ap-northeast-1.amazonaws.com/Observation/"
RADAR_ID = "O-A0059-001"
CLOUD_ID = "O-C0042-004"
CLOUD_DESC = "高解析台灣紅外線黑白衛星雲圖"
# 雲圖控制點：2026-11-16 從 clouds/20261116T0220.jpg 追白色經緯線、二次式擬合後求交點（800×800 像素）。
# [經度, 緯度, 像素 x, 像素 y]；經緯線的大地基準圖上沒寫。產品換版面時要重量。
CLOUD_GCP = [
    [118, 26, 164.2, 197.2], [118, 24, 160.5, 371.0], [118, 22, 156.8, 544.4], [118, 20, 153.3, 718.3],
    [120, 26, 320.5, 199.1], [120, 24, 319.3, 373.0], [120, 22, 318.2, 546.7], [120, 20, 317.1, 720.1],
    [122, 26, 477.5, 199.1], [122, 24, 478.7, 372.9], [122, 22, 479.8, 546.7], [122, 20, 480.7, 720.1],
    [124, 26, 633.8, 197.1], [124, 24, 637.6, 370.9], [124, 22, 641.2, 544.5], [124, 20, 644.7, 718.2],
]
UA = "tw3d-rain-builder/1.0"
TIMEOUT = 60

NX, NY = 921, 881
LON0, LAT0, RES = 115.0, 18.0, 0.0125
CROP_LON = (119.0, 122.5)
CROP_LAT = (21.5, 25.8)
I0 = round((CROP_LON[0] - LON0) / RES)  # 320
I1 = round((CROP_LON[1] - LON0) / RES)  # 600（含）
J0 = round((CROP_LAT[0] - LAT0) / RES)  # 280
J1 = round((CROP_LAT[1] - LAT0) / RES)  # 624（含）
CW, CH = I1 - I0 + 1, J1 - J0 + 1       # 281 × 345

DBZ_MIN, DBZ_STEP = -20.0, 0.5
CODE_OUT, CODE_INVALID = 0, 1
MAX_KEEP = 24
STALE_MIN = 30

ATTRIBUTION = ("提供機關／交通部中央氣象署 雷達合成回波（O-A0059-001）、"
               f"{CLOUD_DESC}（{CLOUD_ID}）。此開放資料依政府資料開放授權條款 "
               "(Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，"
               "得利用之。https://data.gov.tw/license")
TZ8 = dt.timezone(dt.timedelta(hours=8))


class BuildError(Exception):
    pass


def http_get(url, rng=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if rng:
        req.add_header("Range", rng)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read()
            return body, dict(r.headers)
    except Exception as e:  # 連線、逾時、HTTP 錯誤
        raise BuildError(f"抓 {url} 失敗：{e}") from e


def parse_time(s):
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError as e:
        raise BuildError(f"觀測時間格式不對：{s!r}") from e
    if t.tzinfo is None:
        raise BuildError(f"觀測時間沒有時區：{s!r}")
    return t.astimezone(TZ8)


def stamp(t):
    return t.strftime("%Y%m%dT%H%M")  # 台灣時間，檔名用


def move_to_trash(p):
    p = Path(p)
    if not p.exists():
        return None
    TRASH.mkdir(exist_ok=True)
    dest = TRASH / p.name
    k = 1
    while dest.exists():
        dest = TRASH / f"{p.stem}_{k}{p.suffix}"
        k += 1
    shutil.move(str(p), str(dest))
    return dest


def write_atomic(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".part")
    mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
    with open(tmp, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
        f.write(data)
    os.replace(tmp, path)


def load_index():
    if INDEX.exists():
        try:
            d = json.loads(INDEX.read_text(encoding="utf-8"))
            d.setdefault("radar", [])
            d.setdefault("clouds", [])
            return d
        except json.JSONDecodeError as e:
            raise BuildError(f"{INDEX} 不是合法的 JSON，先手動檢查，不覆寫：{e}") from e
    return {"radar": [], "clouds": []}


# ---------- 座標 ----------

# pyproj 3.8 內建的 EPSG 資料庫沒有 TWD67→TWD97 的轉換參數，EPSG:3821→3826 只給
# 「Ballpark geographic offset」（等於不位移，實測 0 公尺）。所以這裡明確寫出 TWD67 的橢球
# （GRS 1967 Modified，proj 名稱 aust_SA）與三參數平移。參數 −752, −358, −179 公尺是常見引用值
# 【文獻，原文未讀】；七參數版的旋轉與尺度對水平位置的影響約 10 公尺以內，比一格回波（約 1.3 公里）小得多。
TWD67_PROJ = "+proj=longlat +ellps=aust_SA +towgs84=-752,-358,-179,0,0,0,0 +no_defs +type=crs"
MESH_STEP = 8  # 位置網格每 8 格一個節點


def build_grid():
    """裁切範圍在 EPSG:3826 的位置網格（格子外緣的節點）與誤差。只在 grid.json 不存在時寫。"""
    try:
        import pyproj
        from pyproj import CRS, Transformer
    except ImportError as e:
        raise BuildError("沒有 pyproj，不猜 TWD67→TWD97 的位移，停下來") from e
    t67 = Transformer.from_crs(CRS.from_proj4(TWD67_PROJ), CRS.from_epsg(3826), always_xy=True)
    t84 = Transformer.from_crs("EPSG:4326", "EPSG:3826", always_xy=True)
    h = RES / 2
    W, E = CROP_LON[0] - h, CROP_LON[1] + h
    S, N = CROP_LAT[0] - h, CROP_LAT[1] + h
    # 節點：格子外緣，欄 0..CW、列 0..CH（列 0 是北緣）
    ui = sorted(set(list(range(0, CW + 1, MESH_STEP)) + [CW]))
    vj = sorted(set(list(range(0, CH + 1, MESH_STEP)) + [CH]))
    nlon = W + np.array(ui) * RES
    nlat = N - np.array(vj) * RES
    NLON, NLAT = np.meshgrid(nlon, nlat)
    NX3, NY3 = t67.transform(NLON, NLAT)
    # 格心：精確轉換 vs 由網格節點雙線性內插
    lon = CROP_LON[0] + np.arange(CW) * RES
    lat = CROP_LAT[1] - np.arange(CH) * RES  # 北到南
    LON, LAT = np.meshgrid(lon, lat)
    X, Y = t67.transform(LON, LAT)
    fu = np.arange(CW) + 0.5
    fv = np.arange(CH) + 0.5
    a = np.searchsorted(ui, fu, side="right") - 1
    b = np.searchsorted(vj, fv, side="right") - 1
    ua = np.array(ui)
    va = np.array(vj)
    tu = (fu - ua[a]) / (ua[a + 1] - ua[a])
    tv = (fv - va[b]) / (va[b + 1] - va[b])
    B, A = np.meshgrid(b, a, indexing="ij")
    TV, TU = np.meshgrid(tv, tu, indexing="ij")

    def interp(G):
        return ((1 - TU) * (1 - TV) * G[B, A] + TU * (1 - TV) * G[B, A + 1]
                + TU * TV * G[B + 1, A + 1] + (1 - TU) * TV * G[B + 1, A])

    err = np.hypot(interp(NX3) - X, interp(NY3) - Y)
    # 只用四個角的誤差（給頁面判斷能不能偷懶用一張四角貼圖）
    c4 = {k: np.array(t67.transform(*ll)) for k, ll in
          {"nw": (W, N), "ne": (E, N), "se": (E, S), "sw": (W, S)}.items()}
    u = (LON - W) / (E - W)
    v = (N - LAT) / (N - S)
    Q = ((1 - u) * (1 - v))[..., None] * c4["nw"] + (u * (1 - v))[..., None] * c4["ne"] \
        + (u * v)[..., None] * c4["se"] + ((1 - u) * v)[..., None] * c4["sw"]
    err4 = np.hypot(Q[..., 0] - X, Q[..., 1] - Y)
    X84, Y84 = t84.transform(LON, LAT)
    shift = np.hypot(X84 - X, Y84 - Y)
    return {
        "what": "雷達回波裁切範圍在 EPSG:3826 的位置網格。frames/*.json 的格子是經緯度等間距；"
                "頁面把它當貼圖，貼到 mesh 的節點上（貼圖座標 u = meshU / cols、v = meshV / rows，v 由北往南）。",
        "sourceCrs": "TWD67 經緯度（氣象署檔案的 contentDescription 寫「使用之座標系統為TWD67」）",
        "sourceProj": TWD67_PROJ,
        "sourceProjNote": "pyproj 內建資料庫沒有 TWD67→TWD97 的參數（EPSG:3821→3826 只給不位移的 ballpark），"
                          "所以用三參數平移 −752, −358, −179 公尺【文獻，原文未讀】。",
        "targetCrs": "EPSG:3826（TWD97 / TM2 121，與 terrain_*.json 相同）",
        "pyproj": pyproj.__version__,
        "cols": CW, "rows": CH, "rowOrder": "north-to-south", "colOrder": "west-to-east",
        "cellDeg": RES,
        "cellCentreLon": [CROP_LON[0], CROP_LON[1]],
        "cellCentreLat": [CROP_LAT[0], CROP_LAT[1]],
        "edgeLonLat67": {"west": W, "east": E, "south": S, "north": N},
        "mesh": {
            "meshU": ui, "meshV": vj,
            "x3826": np.round(NX3, 1).tolist(), "y3826": np.round(NY3, 1).tolist(),
            "layout": "x3826[k][m]、y3826[k][m] 是 meshV[k] 列、meshU[m] 欄那個格子外緣節點的位置（公尺）",
            "maxErrMetres": round(float(err.max()), 1),
            "meanErrMetres": round(float(err.mean()), 1),
            "errNote": "格心的精確轉換和由節點雙線性內插的差",
        },
        "corners3826": {k: np.round(c, 1).tolist() for k, c in c4.items()},
        "cornersOnlyMaxErrMetres": round(float(err4.max()), 1),
        "cornersOnlyNote": "只用四個角貼一張圖時，格心最多差這麼多公尺；超過一格，所以不建議只用四角。",
        "twd67VsWgs84ShiftMetres": {"min": round(float(shift.min()), 1), "max": round(float(shift.max()), 1),
                                    "note": "若把檔案當成 WGS84（≈TWD97）經緯度、不做平移，位置會差這麼多"},
        "sourceGrid": {"nx": NX, "ny": NY, "lon0": LON0, "lat0": LAT0,
                       "cropIndexX": [I0, I1], "cropIndexY": [J0, J1],
                       "order": "原始檔第一點在西南角，先由西向東、再由南往北"},
    }


# ---------- 雷達 ----------

def encode(vals):
    """vals: 二維 float（已裁切、北到南）。回傳 uint8 與統計。"""
    out = np.full(vals.shape, CODE_INVALID, dtype=np.uint8)
    m999 = np.isclose(vals, -999.0)
    m99 = np.isclose(vals, -99.0)
    good = ~(m999 | m99)
    q = np.rint((vals[good] - DBZ_MIN) / DBZ_STEP)
    clip_lo = int((q < 0).sum())
    clip_hi = int((q > 253).sum())
    out[good] = (np.clip(q, 0, 253) + 2).astype(np.uint8)
    out[m999] = CODE_OUT
    out[m99] = CODE_INVALID
    gv = vals[good]
    return out, {
        "cellsValid": int(good.sum()),
        "cellsInvalid99": int(m99.sum()),
        "cellsOutside999": int(m999.sum()),
        "dbzMin": round(float(gv.min()), 2) if gv.size else None,
        "dbzMax": round(float(gv.max()), 2) if gv.size else None,
        "cellsGe20": int((gv >= 20).sum()),
        "clippedLow": clip_lo, "clippedHigh": clip_hi,
    }


def decode(codes):
    """頁面要做的事，這裡也寫一份給自我檢查用。回傳 float，-99 / -999 照原碼還原。"""
    c = codes.astype(np.float64)
    d = DBZ_MIN + (c - 2) * DBZ_STEP
    d[codes == CODE_OUT] = -999.0
    d[codes == CODE_INVALID] = -99.0
    return d


def radar_head_time():
    body, _ = http_get(BUCKET + RADAR_ID + ".json", rng="bytes=0-4095")
    m = re.search(rb'"DateTime"\s*:\s*"([^"]+)"', body)
    if not m:
        raise BuildError("雷達檔開頭 4 KB 找不到 DateTime，格式可能變了")
    return parse_time(m.group(1).decode())


def _radar_full():
    TMP.mkdir(parents=True, exist_ok=True)
    body, hdr = http_get(BUCKET + RADAR_ID + ".json")
    cl = hdr.get("Content-Length")
    if cl and int(cl) != len(body):
        raise BuildError(f"下載不完整：{len(body)} / {cl} 位元組")
    raw_path = TMP / f"{RADAR_ID}_{dt.datetime.now(TZ8).strftime('%Y%m%dT%H%M%S')}.json"
    raw_path.write_bytes(body)
    sha = hashlib.sha256(body).hexdigest()
    try:
        d = json.loads(body)
        ds = d["cwaopendata"]["dataset"]
        ps = ds["datasetInfo"]["parameterSet"]
        content = ds["contents"]["content"]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise BuildError(f"雷達檔格式不對：{e}") from e
    del body, d
    checks = {
        "GridDimensionX": (int(ps.get("GridDimensionX", -1)), NX),
        "GridDimensionY": (int(ps.get("GridDimensionY", -1)), NY),
        "StartPointLongitude": (float(ps.get("StartPointLongitude", "nan")), LON0),
        "StartPointLatitude": (float(ps.get("StartPointLatitude", "nan")), LAT0),
        "GridResolution": (float(ps.get("GridResolution", "nan")), RES),
    }
    bad = [f"{k}={a}（應為 {b}）" for k, (a, b) in checks.items() if a != b]
    if ps.get("Reflectivity") != "dBZ":
        bad.append(f"Reflectivity={ps.get('Reflectivity')!r}（應為 dBZ）")
    if bad:
        raise BuildError("雷達檔參數不對：" + "；".join(bad))
    t = parse_time(ps["DateTime"])
    arr = np.array(content.split(","), dtype=np.float64)
    if arr.size != NX * NY:
        raise BuildError(f"格數是 {arr.size}，不是 {NX}×{NY}={NX * NY}")
    if not np.isfinite(arr).all():
        raise BuildError("格點裡有非有限數（NaN 或無限大）")
    g = arr.reshape(NY, NX)  # g[j, i]：j 由南往北，i 由西往東
    crop = g[J0:J1 + 1, I0:I1 + 1][::-1, :]  # 北到南
    return t, crop, raw_path, sha


def radar_full():
    """失敗時把已下載的原始檔搬到 ~/.Trash（不在專案裡留 8.9 MB），錯誤訊息寫出搬到哪裡。"""
    try:
        return _radar_full()
    except BuildError as e:
        moved = [str(move_to_trash(p)) for p in sorted(TMP.glob(RADAR_ID + "_*.json"))]
        if moved:
            raise BuildError(f"{e}；原始檔已搬到 {'、'.join(moved)}") from e
        raise


def do_radar(idx):
    t = radar_head_time()
    st = stamp(t)
    have = {r["t"] for r in idx["radar"]}
    if t.isoformat() in have:
        print(f"雷達：觀測時間 {t:%Y-%m-%d %H:%M}（台灣時間）已經存過，不下載、不重複存。")
        return False
    t_full, crop, raw_path, sha = radar_full()
    if t_full != t:
        # 開頭讀到的和整份不同：整份才算數，再查一次重複
        t, st = t_full, stamp(t_full)
        if t.isoformat() in have:
            print(f"雷達：整份的觀測時間 {t:%H:%M} 已存過，不重複存。")
            trashed = move_to_trash(raw_path)
            print(f"雷達：原始檔已搬到 {trashed}")
            return False
    codes, stats = encode(crop)
    back = decode(codes)
    good = codes >= 2
    qerr = float(np.abs(back[good] - np.clip(crop[good], DBZ_MIN, DBZ_MIN + 253 * DBZ_STEP)).max()) if good.any() else 0.0
    if qerr > DBZ_STEP / 2 + 1e-9:
        raise BuildError(f"壓縮後還原的誤差 {qerr} 超過 {DBZ_STEP / 2}，程式有錯")
    if not (np.array_equal(codes == CODE_OUT, np.isclose(crop, -999)) and
            np.array_equal(codes == CODE_INVALID, np.isclose(crop, -99))):
        raise BuildError("−99／−999 的代碼還原不一致，程式有錯")
    frame = {
        "t": t.isoformat(),
        "product": RADAR_ID,
        "what": "雷達合成回波（五分山、花蓮、七股、墾丁、樹林、南屯、林園雷達），裁到台灣本島附近",
        "unit": "dBZ",
        "cols": CW, "rows": CH, "rowOrder": "north-to-south", "colOrder": "west-to-east",
        "grid": "grid.json",
        "encoding": {
            "type": "uint8 base64，每格 1 個位元組，第 0 列最北",
            "codeOutside": CODE_OUT, "codeOutsideMeans": "原始值 −999：雷達觀測範圍外或經品管流程移除",
            "codeInvalid": CODE_INVALID, "codeInvalidMeans": "原始值 −99：資料無效值",
            "dbzFormula": "dBZ = dbzMin + (碼 − 2) × dbzStep（碼 ≥ 2）",
            "dbzMin": DBZ_MIN, "dbzStep": DBZ_STEP, "maxQuantErrDbz": DBZ_STEP / 2,
        },
        "stats": stats,
        "sourceSha256": sha,
        "b64": base64.b64encode(codes.tobytes()).decode("ascii"),
    }
    FRAMES.mkdir(parents=True, exist_ok=True)
    fname = f"{st}.json"
    write_atomic(FRAMES / fname, json.dumps(frame, ensure_ascii=False, separators=(",", ":")))
    size = (FRAMES / fname).stat().st_size
    idx["radar"].append({"t": t.isoformat(), "file": f"frames/{fname}", "bytes": size,
                         "dbzMax": stats["dbzMax"], "cellsGe20": stats["cellsGe20"]})
    trashed = move_to_trash(raw_path)
    print(f"雷達：新存一張 {t:%Y-%m-%d %H:%M}（台灣時間）→ frames/{fname}，{size} 位元組；"
          f"有效格 {stats['cellsValid']}、最大 {stats['dbzMax']} dBZ、≥20 dBZ 的格 {stats['cellsGe20']}；"
          f"量化誤差最多 {qerr:.3f} dBZ；原始檔已搬到 {trashed}")
    return True


# ---------- 雲圖 ----------

def cloud_meta():
    body, _ = http_get(BUCKET + CLOUD_ID + ".json")
    try:
        ds = json.loads(body)["cwaopendata"]["dataset"]
        t = parse_time(ds["ObsTime"]["Datetime"])
        lon = ds["GeoInfo"]["LongitudeRange"]
        lat = ds["GeoInfo"]["LatitudeRange"]
        desc = ds["Resource"]["ResourceDesc"]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise BuildError(f"雲圖說明檔格式不對：{e}") from e
    return t, lon, lat, desc


def jpeg_size(b):
    if b[:2] != b"\xff\xd8":
        raise BuildError("雲圖不是 JPEG")
    i = 2
    while i < len(b) - 9:
        if b[i] != 0xFF:
            i += 1
            continue
        mk = b[i + 1]
        if mk in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = int.from_bytes(b[i + 5:i + 7], "big")
            w = int.from_bytes(b[i + 7:i + 9], "big")
            return w, h, b[i + 9]
        if mk in (0xD8, 0x01) or 0xD0 <= mk <= 0xD7:
            i += 2
            continue
        i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
    raise BuildError("讀不到 JPEG 的尺寸")


def do_clouds(idx):
    t, lon, lat, desc = cloud_meta()
    st = stamp(t)
    if t.isoformat() in {c["t"] for c in idx["clouds"]}:
        print(f"雲圖：觀測時間 {t:%Y-%m-%d %H:%M}（台灣時間）已經存過，不下載、不重複存。")
        return False
    body, _ = http_get(BUCKET + CLOUD_ID + ".jpg")
    t2, *_ = cloud_meta()
    if t2 != t:
        print(f"雲圖：下載期間說明檔的時間從 {t:%H:%M} 變成 {t2:%H:%M}，圖和時間可能對不上，這次不存。")
        return False
    if len(body) > 500_000:
        raise BuildError(f"雲圖 {len(body)} 位元組，超過 500 KB，不存")
    w, h, ncomp = jpeg_size(body)
    CLOUDS.mkdir(parents=True, exist_ok=True)
    fname = f"{st}.jpg"
    write_atomic(CLOUDS / fname, body)
    lon0, lon1 = (float(x) for x in lon.split("-"))
    lat0, lat1 = (float(x) for x in lat.split("-"))
    idx["clouds"].append({"t": t.isoformat(), "file": f"clouds/{fname}", "bytes": len(body),
                          "width": w, "height": h, "channels": ncomp,
                          "lonRange": [lon0, lon1], "latRange": [lat0, lat1]})
    print(f"雲圖：新存一張 {t:%Y-%m-%d %H:%M}（台灣時間）→ clouds/{fname}，{len(body)} 位元組，"
          f"{w}×{h}，{ncomp} 個色版")
    return True


# ---------- 清單 ----------

def static_meta():
    """清單裡固定的說明欄。和現有 index.json 不同時，就算沒有新的一張也會重寫清單。"""
    cloud = {
        "id": CLOUD_ID, "desc": CLOUD_DESC,
        "note": "圖檔原樣存，沒有改內容。圖上燒進去的有：左上角白字標題（Himawari 紅外線雲圖與時間）、"
                "白色經緯線與經緯度文字、白色海岸線、左下角氣象署標誌；這些都是氣象署原圖的。"
                "圖是 3 個色版的 JPEG，但內容是灰階（2026-11-16 實測：彩度大於 40 的像素 0 個）。",
        "projectionNote": "lonRange／latRange 取自同名 .json 的 GeoInfo，只是大約的範圍。圖上的經線往北收斂、"
                          "緯線微彎，不是經緯度等間距。gcp 是從 2026-11-16 02:20 那張圖量白色經緯線交點得到的"
                          "控制點（經度、緯度、像素 x、像素 y，原點在左上角），頁面應該用它們做網格貼圖；"
                          "若只用 lonRange／latRange 當等間距，台灣本島附近差約 2 像素（約 2.5 公里），四角差到約 10 公里。",
        "gcp": CLOUD_GCP,
    }
    return {
        "maxFrames": MAX_KEEP,
        "staleAfterMinutes": STALE_MIN,
        "grid": "grid.json",
        "radarProduct": {"id": RADAR_ID, "desc": "雷達合成回波", "unit": "dBZ", "everyMinutes": 10},
        "cloudProduct": cloud,
        "attribution": ATTRIBUTION,
        "note": "清單只有這支程式跑過的時刻；中間有空檔代表那段時間沒有收資料，不代表沒有雨或沒有雲。"
                "回波強不等於地面一定在下雨。這是觀測，不是預報。",
    }



def prune(idx, key):
    lst = sorted(idx[key], key=lambda r: r["t"])
    # 同一時間只留一筆（保險）
    seen, uniq = set(), []
    for r in lst:
        if r["t"] not in seen:
            seen.add(r["t"])
            uniq.append(r)
    while len(uniq) > MAX_KEEP:
        old = uniq.pop(0)
        dest = move_to_trash(OUT / old["file"])
        print(f"{key}：超過 {MAX_KEEP} 張，最舊的 {old['file']} 搬到 {dest}")
    idx[key] = uniq


def main(argv):
    do_r = "--no-radar" not in argv
    do_c = "--no-clouds" not in argv
    OUT.mkdir(parents=True, exist_ok=True)
    errors = []
    try:
        idx = load_index()
    except BuildError as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 2
    if not GRID.exists():
        try:
            write_atomic(GRID, json.dumps(build_grid(), ensure_ascii=False, indent=1))
            print(f"座標：寫了 {GRID.relative_to(HERE)}")
        except BuildError as e:
            print(f"錯誤（座標）：{e}", file=sys.stderr)
            return 2
    changed = False
    for name, on, fn in (("雷達", do_r, do_radar), ("雲圖", do_c, do_clouds)):
        if not on:
            continue
        try:
            changed |= fn(idx)
        except BuildError as e:
            errors.append(f"{name}：{e}")
            print(f"錯誤（{name}）：{e}；這一份不寫檔。", file=sys.stderr)
    meta = static_meta()
    meta_stale = any(idx.get(k) != v for k, v in meta.items())
    if changed or meta_stale:
        if not changed:
            print("清單：沒有新的一張，但說明欄和程式裡的不同，重寫說明欄。")
        prune(idx, "radar")
        prune(idx, "clouds")
        idx.update(meta)
        idx["updated"] = dt.datetime.now(TZ8).isoformat(timespec="seconds")
        write_atomic(INDEX, json.dumps(idx, ensure_ascii=False, indent=1))
        print(f"清單：雷達 {len(idx['radar'])} 張、雲圖 {len(idx['clouds'])} 張 → {INDEX.relative_to(HERE)}")
    else:
        print("清單：沒有新的，index.json 不動。")
    try:
        TMP.rmdir()
    except OSError:
        pass
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
