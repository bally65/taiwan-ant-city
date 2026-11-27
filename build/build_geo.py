"""Geometry that needs geopandas/shapely: county lookup, lines.json, counties.json, per-county DSM clips.

Run with <家目錄>/.local/share/light-skills/venv/bin/python -I build_geo.py <mode> [realestate_lvr root]
  mode locate : read a JSON list of [x, y] (EPSG:3826 metres) on stdin, print the county name of each (or null).
                build_network.mjs calls this, so there is one set of county polygons.
  mode all    : write data/lines.json, data/county/*, data/counties.json.
                Needs data/network.json (run `node build_network.mjs` first) for the sections and the facts.
  mode stations : B2a. Add a `town` field (county+town, e.g. 臺北市中正區) to every station of the existing data/lines.json,
                using the full official town boundary (town_1140318, not simplified) plus build_metro.py's TOWN_MANUAL;
                everything else in lines.json is written back unchanged. `all` does the same step inside build_lines.
  mode dsm    : write only data/county/* (the per-county DSM clips). T10 uses this after build_patch.py,
                so lines.json and counties.json are left alone.
Both all and dsm need the T10 fill patch (realestate_lvr/data/terrain/copernicus_glo30/derived/hole_patch_20m.*,
written by build_patch.py) and stop if it is missing: NoData source cells that have a patch value are replaced
before the block mean, exactly as build_terrain.mjs does.
Outputs go to ./data next to this file.
"""
import base64
import hashlib
import json
import math
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import linemerge, unary_union

HERE = Path(__file__).resolve().parent
MODE = sys.argv[1] if len(sys.argv) > 1 else "all"
ROOT = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE.parent.parent
OUT = HERE / "data"
TR = ROOT / "data" / "transport"
TOWN = f"zip://{ROOT / 'data' / 'boundary' / 'town_1140318.zip'}!TOWN_MOI_1140318.shp"
DSM = ROOT / "data" / "terrain" / "dsm_taiwan" / "extracted" / "DSM_tawiwan_V2025.tif"
PATCH_JSON = ROOT / "data" / "terrain" / "copernicus_glo30" / "derived" / "hole_patch_20m.json"
MAIN_CLIP = (140000, 2400000, 360000, 2810000)  # same frame as taiwan_map/projection.json: drops 東沙, 南沙, 彭佳嶼
OFF_ISLAND = ["澎湖縣", "金門縣", "連江縣"]
NO_TERRAIN = ["澎湖縣", "金門縣", "連江縣"]
T_LL = Transformer.from_crs(4326, 3826, always_xy=True)
REPORT = []


def rep(*a):
    s = " ".join(str(x) for x in a)
    REPORT.append(s)
    print(s, flush=True)


# ------------------------------------------------------------------ counties
def load_counties():
    g = gpd.read_file(TOWN)[["COUNTYNAME", "geometry"]].to_crs(3826)
    m = ~g.COUNTYNAME.isin(OFF_ISLAND)
    g.loc[m, "geometry"] = g.loc[m, "geometry"].clip_by_rect(*MAIN_CLIP)
    g = g[~g.geometry.is_empty]
    county = g.dissolve("COUNTYNAME")
    county["geometry"] = shapely.make_valid(county.geometry.values)
    return county


def locate(points, county):
    """County name of each point; a point outside every polygon takes the nearest county within 3 km."""
    names = list(county.index)
    geoms = list(county.geometry.values)
    tree = shapely.STRtree(geoms)
    pts = shapely.points(np.asarray(points, dtype=float))
    out = [None] * len(pts)
    qi, gi = tree.query(pts, predicate="within")
    for q, k in zip(qi, gi):
        out[q] = names[k]
    for q in range(len(pts)):
        if out[q] is None:
            k = tree.nearest(pts[q])
            if shapely.distance(pts[q], geoms[k]) <= 3000:
                out[q] = names[k]
    return out


if MODE == "locate":
    pts = json.load(sys.stdin)
    json.dump(locate(pts, load_counties()), sys.stdout, ensure_ascii=False)
    sys.exit(0)


# ------------------------------------------------------------------ helpers
def thin(coords, spacing=150.0):
    """Keep vertices at least `spacing` metres apart; always keep both ends."""
    out = [coords[0]]
    for p in coords[1:-1]:
        if math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= spacing:
            out.append(p)
    if len(coords) > 1:
        out.append(coords[-1])
    return [[int(round(x)), int(round(y))] for x, y in out]


def paths_of(geom, simp=30, spacing=150.0):
    if geom is None or geom.is_empty:
        return []
    g = geom.simplify(simp, preserve_topology=True)
    parts = list(g.geoms) if g.geom_type in ("MultiLineString", "GeometryCollection") else [g]
    out = []
    for p in parts:
        if p.geom_type != "LineString" or len(p.coords) < 2:
            continue
        t = thin([(x, y) for x, y, *_ in p.coords], spacing)
        if len(t) >= 2:
            out.append(t)
    return out


def merge_lines(geoms):
    u = unary_union(geoms)
    return u if u.geom_type == "LineString" else linemerge(u)


def parse_wkt(w):
    if not w or "(" not in w:
        return None
    body = re.search(r"\((.*)\)", w, re.S).group(1).replace("\n", " ")
    try:
        pts = [tuple(map(float, p.split())) for p in body.split(",")]
    except ValueError:
        return None
    return pts if len(pts) >= 2 else None


def ll_line(pts):
    xs, ys = T_LL.transform([p[0] for p in pts], [p[1] for p in pts])
    return LineString(list(zip(xs, ys)))


def load_zip(name):
    return gpd.read_file(f"zip://{TR / 'nlsc_rail' / name}")


# ------------------------------------------------------------------ B2a：每一站屬於哪個鄉鎮（建置時指定一次，頁面不再用簡化界線歸站）
STATION_TOWN_RULE = ("每一站的鄉鎮在建置時指定：用內政部鄉鎮界 town_1140318 原檔（不簡化）判斷站點落在哪個鄉鎮；"
                     "臺北捷運、新北捷運的站若在 build_metro.py 的 TOWN_MANUAL 人工對照表裡（離區界不到 10 公尺、依車站地址查過），"
                     "照對照表，和總覽卡「捷運進出站人次」同一套；落在所有鄉鎮界外的站取最近的鄉鎮。")


def metro_town_manual():
    """讀 build_metro.py 的 TOWN_MANUAL（只解析字面值，不執行那支腳本），讓兩行用同一份人工對照表。"""
    import ast
    src = (HERE / "build_metro.py").read_text(encoding="utf-8")
    for n in ast.parse(src).body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TOWN_MANUAL":
            return ast.literal_eval(n.value)
    sys.exit("build_metro.py 裡找不到 TOWN_MANUAL")


def assign_station_towns(stations):
    """每站寫一個 town（縣市名＋鄉鎮名，例：臺北市中正區）。每站只屬一個鄉鎮；縣市要和 county 欄相同，否則停下。"""
    tg = gpd.read_file(TOWN)[["COUNTYNAME", "TOWNNAME", "geometry"]].to_crs(3826).reset_index(drop=True)
    man = metro_town_manual()
    pts = gpd.GeoDataFrame(geometry=[Point(s["x"], s["y"]) for s in stations], crs=3826)
    hit = gpd.sjoin(pts, tg, how="left", predicate="within")
    if hit.index.duplicated().any():
        sys.exit("有站同時落在兩個鄉鎮界裡：" + str([stations[i]["name"] for i in hit.index[hit.index.duplicated()]]))
    n_near = n_man = 0
    for i, s in enumerate(stations):
        r = hit.loc[i]
        if isinstance(r.COUNTYNAME, str):
            c, t = r.COUNTYNAME, r.TOWNNAME
        else:
            d = tg.geometry.distance(pts.geometry[i])
            k = int(d.idxmin())
            c, t = tg.COUNTYNAME[k], tg.TOWNNAME[k]
            n_near += 1
            rep("  不在任何鄉鎮界裡，取最近的：", s["name"], c + t, f"{d.min():.1f} 公尺")
        base = s["name"][:-1] if s["name"].endswith("站") else s["name"]
        if s["sys"] == "MRT" and s["operator"] in ("臺北捷運", "新北捷運") and base in man:
            c1, t1 = man[base][0], man[base][1]
            if (c1, t1) != (c, t):
                rep("  人工對照：", s["name"], c + t, "→", c1 + t1)
                n_man += 1
            c, t = c1, t1
        if s.get("county") and s["county"] != c:
            sys.exit(f"{s['name']} 的縣市 {s['county']} 和鄉鎮 {c}{t} 對不上")
        s["town"] = c + t
    rep("車站的鄉鎮：", len(stations), "站；取最近鄉鎮", n_near, "站；人工對照改了", n_man, "站")
    return stations


# ------------------------------------------------------------------ lines.json
def build_lines(county):
    import csv
    import gzip
    from lxml import etree

    NS = {"t": "http://traffic.transportdata.tw/standard/traffic/schema/"}
    # --- freeways with no gantries: classify SectionShape by distance to the interchange chain / gantry pairs, as taiwan_map does
    ics = defaultdict(list)
    for f in sorted((TR / "freeway_ic").glob("國道*.csv")):
        road = re.sub(r"\(.*\)", "", f.stem)
        rows = list(csv.reader(open(f, encoding="big5", errors="replace")))[1:]
        for r in rows:
            if len(r) >= 4 and r[0].strip():
                try:
                    ics[road].append((float(r[2]), float(r[3])))
                except ValueError:
                    pass
    root = etree.fromstring(gzip.open(TR / "freeway" / "SectionShape_0000_20261030.xml.gz").read())
    secs = {}
    for e in root.iterfind(".//t:SectionShape", NS):
        pts = parse_wkt(e.find("t:Geometry", NS).text)
        if pts:
            secs[e.find("t:SectionID", NS).text] = ll_line(pts)
    pref = {"01F": "國道1號", "01H": "國道1號", "03F": "國道3號", "03A": "國道3甲", "05F": "國道5號"}
    refs = defaultdict(list)
    pr = etree.fromstring(gzip.open(TR / "freeway" / "ETagPair_0000_20261030.xml.gz").read())
    for e in pr.iterfind(".//t:ETagPair", NS):
        pts = parse_wkt(e.find("t:Geometry", NS).text)
        a = e.find("t:StartETagGantryID", NS).text[:3]
        b = e.find("t:EndETagGantryID", NS).text[:3]
        if pts and pref[a] == pref[b]:
            refs[pref[a]].append(ll_line(pts))
    refset = {k: unary_union(v) for k, v in refs.items()}
    for road, lst in ics.items():
        if road not in ("國道1號", "國道3號", "國道3甲", "國道5號") and "高架" not in road and "平面" not in road:
            refset[road] = ll_line(lst)
    want = {"國道2號": "國2", "國道4號": "國4", "國道6號": "國6", "國道8號": "國8", "國道10號": "國10", "國道2甲": "國2甲"}
    kept = defaultdict(list)
    n_total = dict.fromkeys(want, 0)
    for sid, g in sorted(secs.items()):
        samp = [g.interpolate(f, normalized=True) for f in np.linspace(0.05, 0.95, 12)]
        d = {k: float(np.median([r.distance(p) for p in samp])) for k, r in refset.items()}
        best = min(d, key=d.get)
        if int(sid) < 1000 and d[best] < 3000 and best in want:
            n_total[best] += 1
            # the two directions are drawn once: skip a line whose shape is within 150 m of one already kept
            if any(g.hausdorff_distance(k) < 150 for k in kept[best]):
                continue
            kept[best].append(g)
    rep("國2/4/6/8/10 路段（SectionShape，兩方向各一條）：", n_total, "；去除反方向重複後保留", {k: len(v) for k, v in kept.items()})
    freeways = []
    for road, label in want.items():
        if not kept[road]:
            rep("  找不到", road)
            continue
        paths = []
        for g in kept[road]:
            paths += paths_of(g)
        freeways.append(dict(road=label, name=road.replace("國道", "國道 "), paths=paths))

    # --- TRA (operating, not forest railway)
    r = load_zip("臺灣鐵路_1150409.zip")
    forest = r.RAILNAME.fillna("").str.startswith("阿里山林業鐵路")
    off = int(((r.STATUS != 0) & ~forest).sum())
    rep("臺灣鐵路線段", len(r), "；STATUS≠0（非營運）且非林鐵", off, "段不畫；林鐵", int(forest.sum()), "段不畫")
    r = r[(r.STATUS == 0) & ~forest].copy()
    tra_norm = {"臺鐵縱貫線(北段)": "縱貫線北段", "臺鐵縱貫線南段": "縱貫線南段", "臺鐵縱貫線(南段)": "縱貫線南段", "臺鐵縱貫線(海線)": "海線",
                "臺鐵海岸線(海線)": "海線", "臺鐵臺中線(山線)": "山線", "臺鐵舊山線": "舊山線"}
    r["line"] = r.RAILNAME.fillna("未標路線名之線段").map(lambda n: tra_norm.get(n, re.sub(r"^臺鐵", "", n)))
    tra = []
    for line, grp in r.groupby("line"):
        m = merge_lines(list(grp.geometry))
        tra.append(dict(name=line, paths=paths_of(m)))

    # --- HSR
    h = load_zip("HSRAIL_1130417.zip")
    hmain = h[h.HSNAME == "台灣高速鐵路"]
    rep("高鐵線段", len(h), "；基地側線", len(h) - len(hmain), "段不畫")
    hsr = [dict(name="高鐵", paths=paths_of(merge_lines(list(hmain.geometry))))]

    # --- MRT (operating only, no cable car)
    m = load_zip("捷運_1150409.zip")
    n_all = len(m)
    m = m[(m.MRTCODE != "貓空纜車") & (m.STATUS == 0)]
    rep("捷運線段", n_all, "；只畫營運中、不含貓空纜車：", len(m))
    sysname = {"臺北捷運": "臺北捷運", "新北捷運": "新北捷運", "臺灣桃園國際機場捷運": "桃園機場捷運", "桃園捷運": "桃園捷運", "臺中捷運": "臺中捷運", "高雄捷運": "高雄捷運"}
    mrt = []
    for (sysn, code), grp in m.groupby(["MRTSYS", "MRTCODE"]):
        mg = merge_lines(list(grp.geometry))
        mrt.append(dict(name=f"{sysname.get(sysn, sysn)} {code}", operator=sysname.get(sysn, sysn), paths=paths_of(mg, simp=20, spacing=100)))

    # --- stations (airports are not included)
    stations = []
    ms = load_zip("捷運車站_1150409.zip")
    n_ms = len(ms)
    ms = ms[~ms.MARKNAME1.str.contains("出入口") & ~ms.MARKNAME1.str.contains("貓空纜車")]
    skipped = 0
    for _, row in ms.iterrows():
        n = row.MARKNAME1
        mm = re.match(r"^(臺北捷運|新北捷運|桃園機場捷運|臺中捷運|高雄捷運)(.*)$", n)
        if "興建中" in n or not mm:
            skipped += 1
            continue
        sysn, rest = mm.groups()
        base = rest.partition("_")[0]
        stations.append(dict(name=base if base.endswith("站") else base + "站", sys="MRT", operator=sysn, x=row.geometry.x, y=row.geometry.y))
    rep("捷運車站點", n_ms, "筆；扣除出入口、纜車、興建中、名稱不合後", len(stations), "（略過", skipped, "）")
    hs = load_zip("MARK_高鐵車站_1101208_.zip")
    for _, row in hs.iterrows():
        short = re.sub(r"(臺灣高鐵|台灣高鐵|高鐵|車站|站)", "", row.MARKNAME1)
        stations.append(dict(name=f"高鐵{short}站", sys="HSR", operator="高鐵", x=row.geometry.x, y=row.geometry.y))
    ts = load_zip("MARK_臺鐵車站_1150109.zip")
    tra_st = []
    for _, row in ts.iterrows():
        n = row.MARKNAME1
        if not n.startswith("臺鐵") or "興建中" in n:
            continue
        nm = re.sub(r"^臺鐵", "", n)
        nm = re.sub(r"(車站)(?=$|\()", "", nm) if "車站" in nm else nm
        nm = nm.replace("(", "（").replace(")", "）")
        tra_st.append(dict(name=nm if nm.endswith("站") else nm + "站", sys="TRA", operator="臺鐵", x=row.geometry.x, y=row.geometry.y))
    n_nlsc = len(tra_st)
    js = json.load(open(TR / "tra" / "車站基本資料集.json", encoding="utf-8"))
    added = 0
    for j in js:
        la, lo = j["gps"].split()
        x, y = T_LL.transform(float(lo), float(la))
        if min(math.hypot(x - s["x"], y - s["y"]) for s in tra_st) > 300:
            tra_st.append(dict(name=j["stationName"] + "站", sys="TRA", operator="臺鐵", x=x, y=y))
            added += 1
    rep("臺鐵車站：國土測繪中心", n_nlsc, "＋車站基本資料集補上（離最近站超過 300 m）", added)
    stations += tra_st
    cn = locate([[s["x"], s["y"]] for s in stations], county)
    for s, c in zip(stations, cn):
        s["county"] = c
        s["x"], s["y"] = int(round(s["x"])), int(round(s["y"]))
    rep("車站共", len(stations), "；找不到縣市的", sum(1 for s in stations if not s["county"]))
    assign_station_towns(stations)   # B2a
    by = defaultdict(int)
    for s in stations:
        by[s["sys"]] += 1
    rep("車站數", dict(by))
    npts = sum(len(p) for grp in (freeways, tra, hsr, mrt) for ln in grp for p in ln["paths"])
    rep("線形頂點數", npts)
    doc = dict(
        source="交通部高速公路局 SectionShape 與交流道清單；國土測繪中心 臺灣鐵路、高鐵、捷運線與車站；交通部臺鐵車站基本資料集",
        crs="EPSG:3826",
        limits=[
            "國 2、4、6、8、10 與國 2 甲沒有電子收費門架，只畫路線，沒有流量",
            "臺鐵、高鐵、捷運只畫營運中的線與車站，只有位置，沒有人流",
            "線形已簡化，頂點約相隔 100～150 公尺，不能量距離",
            "路線與車站位置來自不同資料集，個別車站離線可能有數十公尺落差",
            "機場不在車站清單；機場捷運的捷運站照列",
        ],
        freeways=freeways, tra=tra, hsr=hsr, mrt=mrt, stations=stations, stationTown=STATION_TOWN_RULE,
    )
    (OUT / "lines.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return stations


# ------------------------------------------------------------------ DSM
PATCH = None


def load_patch(ox, oy, width, height):
    """T10 fill patch: (meta, float32 array rows x cols, NaN = do not fill). Stops the build if it is missing or inconsistent."""
    if not PATCH_JSON.exists():
        sys.exit(f"缺補片檔：{PATCH_JSON}\n先跑 build_patch.py；沒有補片不輸出地形。")
    meta = json.load(open(PATCH_JSON, encoding="utf-8"))
    binp = PATCH_JSON.parent / meta["binFile"]
    if not binp.exists():
        sys.exit(f"缺補片檔：{binp}\n先跑 build_patch.py；沒有補片不輸出地形。")
    raw = binp.read_bytes()
    if len(raw) != meta["rows"] * meta["cols"] * 4 or hashlib.sha256(raw).hexdigest() != meta["binSha256"]:
        sys.exit(f"補片檔和它的 json 對不上：{binp}")
    if (meta["dsmOriginX"], meta["dsmOriginY"], meta["cellMetres"]) != (ox, oy, 20) or meta["row0"] + meta["rows"] > height or meta["col0"] + meta["cols"] > width:
        sys.exit("補片的網格和 DSM 對不上")
    return meta, np.frombuffer(raw, dtype="<f4").reshape(meta["rows"], meta["cols"])


def apply_patch(src, y0, x0, nodata):
    """Replace NoData cells of src (a copy of DSM rows y0.., cols x0..) that have a patch value. Returns cells replaced."""
    meta, pv = PATCH
    a0, a1 = max(y0, meta["row0"]), min(y0 + src.shape[0], meta["row0"] + meta["rows"])
    b0, b1 = max(x0, meta["col0"]), min(x0 + src.shape[1], meta["col0"] + meta["cols"])
    if a0 >= a1 or b0 >= b1:
        return 0
    sub = src[a0 - y0:a1 - y0, b0 - x0:b1 - x0]
    p = pv[a0 - meta["row0"]:a1 - meta["row0"], b0 - meta["col0"]:b1 - meta["col0"]]
    m = (sub == nodata) & ~np.isnan(p)
    sub[m] = p[m]
    return int(m.sum())


def open_dsm():
    f = open(DSM, "rb")
    head = f.read(8)
    assert head[:2] == b"II" and struct.unpack("<H", head[2:4])[0] == 42
    ifd = struct.unpack("<I", head[4:8])[0]
    f.seek(ifd)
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
    f.seek(struct.unpack("<I", tags[273][2])[0])
    offs = np.frombuffer(f.read(4 * height), dtype="<u4")
    assert (np.diff(offs.astype(np.int64)) == width * 4).all(), "strips are not contiguous"
    f.seek(struct.unpack("<I", tags[33922][2])[0])
    tp = struct.unpack("<6d", f.read(48))
    f.seek(struct.unpack("<I", tags[42113][2])[0])
    nodata = float(f.read(tags[42113][1]).decode("latin1").replace("\0", ""))
    arr = np.memmap(DSM, dtype="<f4", mode="r", offset=int(offs[0]), shape=(height, width))
    global PATCH
    PATCH = load_patch(tp[3], tp[4], width, height)
    return arr, width, height, tp[3], tp[4], nodata


def clip_county(name, geom, dsm, width, height, ox, oy, nodata, limit=160000):
    arr = dsm
    ext = box(ox, oy - height * 20, ox + width * 20, oy)
    g = geom.intersection(ext)
    if g.is_empty:
        return None
    minx, miny, maxx, maxy = g.bounds
    shapely.prepare(g)
    tried = []
    for cell in (40, 60, 100, 200):
        est = g.area / (cell * cell)
        if est > limit * 1.5 and cell != 200:
            tried.append((cell, int(est), "skipped by area estimate"))
            continue
        f = cell // 20
        bw, bh = math.ceil(width / f), math.ceil(height / f)
        c0, c1 = max(0, int((minx - ox) // cell)), min(bw, int(math.ceil((maxx - ox) / cell)))
        r0, r1 = max(0, int((oy - maxy) // cell)), min(bh, int(math.ceil((oy - miny) / cell)))
        out = np.full((r1 - r0, c1 - c0), -32768, dtype=np.int16)
        land = 0
        filled = 0
        step = max(1, 2_000_000 // max(1, (c1 - c0) * f * f))  # block-rows per chunk, keeps chunks near 2M source cells
        for rs in range(r0, r1, step):
            re_ = min(r1, rs + step)
            y0, y1 = rs * f, min(height, re_ * f)
            x0, x1 = c0 * f, min(width, c1 * f)
            src = np.array(arr[y0:y1, x0:x1], dtype=np.float32)
            filled += apply_patch(src, y0, x0, nodata)
            ph, pw = (re_ - rs) * f - src.shape[0], (c1 - c0) * f - src.shape[1]
            valid = (src != nodata) & np.isfinite(src) & (src >= -1000) & (src <= 5000)
            if ph or pw:
                valid = np.pad(valid, ((0, ph), (0, pw)))
                src = np.pad(src, ((0, ph), (0, pw)))
            nb, mb = (re_ - rs), (c1 - c0)
            s = np.where(valid, src, 0).reshape(nb, f, mb, f).sum(axis=(1, 3), dtype=np.float64)
            n = valid.reshape(nb, f, mb, f).sum(axis=(1, 3))
            mean = np.floor(s / np.maximum(n, 1) + 0.5)
            cx = ox + (np.arange(c0, c1) + 0.5) * cell
            cy = oy - (np.arange(rs, re_) + 0.5) * cell
            xx, yy = np.meshgrid(cx, cy)
            inside = shapely.contains_xy(g, xx, yy)
            ok = inside & (n > 0)
            blk = out[rs - r0:re_ - r0]
            blk[ok] = mean[ok].astype(np.int16)
            land += int(ok.sum())
        tried.append((cell, land, "exact"))
        if land <= limit or cell == 200:
            have = out != -32768
            rows = np.where(have.any(axis=1))[0]
            cols = np.where(have.any(axis=0))[0]
            if len(rows) == 0:
                return None
            out = out[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
            have = out != -32768
            return dict(grid=out, cell=cell, land=int(have.sum()), originX=int(ox + (c0 + cols[0]) * cell), originY=int(oy - (r0 + rows[0]) * cell),
                        min=int(out[have].min()), max=int(out[have].max()), tried=tried, filled=filled)
    return None


def build_county_dsm(county):
    (OUT / "county").mkdir(parents=True, exist_ok=True)
    dsm, width, height, ox, oy, nodata = open_dsm()
    ref = json.load(open(OUT / "terrain_400m.json"))
    assert (ref["originX"], ref["originY"], ref["cols"], ref["rows"]) == (ox, oy, math.ceil(width / 20), math.ceil(height / 20)), "DSM grid differs from terrain_400m"
    rep("DSM", width, "x", height, "origin", ox, oy, "nodata", nodata)
    info = {}
    total_bin = total_b64 = 0
    for name, row in county.iterrows():
        if name in NO_TERRAIN:
            continue
        r = clip_county(name, row.geometry, dsm, width, height, ox, oy, nodata)
        if r is None:
            rep("  DSM 沒有資料：", name)
            continue
        grid = r["grid"]
        raw = grid.astype("<i2").tobytes()
        b64 = base64.b64encode(raw).decode("ascii")
        (OUT / "county" / f"{name}.bin").write_bytes(raw)
        (OUT / "county" / f"{name}.b64.txt").write_text(b64)
        meta = dict(
            source="內政部 全臺灣20公尺網格數值地形模型 DSM（2025）不分幅_台灣", crs="EPSG:3826", county=name,
            cellMetres=r["cell"], cols=int(grid.shape[1]), rows=int(grid.shape[0]), originX=r["originX"], originY=r["originY"],
            rowOrder="north-to-south", value="block mean of valid source cells, rounded to metres; cells whose centre is outside the county polygon are nodata",
            nodata=-32768, landCells=r["land"], min=r["min"], max=r["max"], gridAnchor="DSM origin, same as terrain_<size>m",
        )
        if r["filled"]:
            pm = PATCH[0]
            meta["patch"] = dict(
                what="新竹縣／苗栗縣交界的內政部 NoData 連通區，取區塊平均之前用 Copernicus GLO-30 補值；cellsFilled20m 是這個縣市切片外接框內補值的 20 m 原始格數（還沒依縣界裁切）",
                source=pm["source"], file="realestate_lvr/data/terrain/copernicus_glo30/derived/" + pm["binFile"], binSha256=pm["binSha256"],
                cellsFilled20m=r["filled"], seam=pm["seam"], attribution=pm["attribution"],
            )
        (OUT / "county" / f"{name}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        total_bin += len(raw)
        total_b64 += len(b64)
        info[name] = dict(cell=r["cell"], cols=meta["cols"], rows=meta["rows"], land=r["land"], bin=len(raw), b64=len(b64), min=r["min"], max=r["max"])
        rep(f"  {name}: {r['cell']} m {meta['cols']}x{meta['rows']} 陸地格 {r['land']} bin {len(raw)} b64 {len(b64)} 高程 {r['min']}～{r['max']}"
            + (f" 補片 20 m 格 {r['filled']}" if r["filled"] else ""), [t for t in r["tried"] if t[0] != r["cell"]])
    rep("縣市高程切片：", len(info), "個；bin 合計", total_bin, "bytes；b64.txt 合計", total_b64, "bytes", f"({total_b64 / 1e6:.2f} MB)")
    if total_b64 >= 25_000_000:
        rep("!! b64.txt 合計超過 25 MB")
    return info, total_bin, total_b64


# ------------------------------------------------------------------ counties.json
def build_counties(county, stations, dsm_info):
    net = json.load(open(OUT / "network.json", encoding="utf-8"))
    secs = net["sections"]
    names = list(county.index)
    simp = shapely.coverage_simplify(list(county.geometry.values), 200)
    rep("縣市多邊形", len(names), "；涵蓋有效", bool(np.all(shapely.coverage_is_valid(list(county.geometry.values)))))
    st_count = defaultdict(lambda: defaultdict(int))
    for s in stations:
        if s["county"]:
            st_count[s["county"]][s["sys"]] += 1
    out = []
    npts = 0
    for name, full, sg in zip(names, county.geometry.values, simp):
        polys = list(sg.geoms) if sg.geom_type == "MultiPolygon" else [sg]
        polys = [p for p in polys if p.geom_type == "Polygon" and p.area >= 0.1e6]
        poly_out = []
        for p in sorted(polys, key=lambda p: -p.area):
            rings = [[[int(round(x)), int(round(y))] for x, y in p.exterior.coords]] + [[[int(round(x)), int(round(y))] for x, y in r.coords] for r in p.interiors if Polygon(r).area >= 0.1e6]
            poly_out.append(rings)
            npts += sum(len(r) for r in rings)
        mine = [s for s in secs if s["county"] == name]
        flow = [s for s in mine if any(v is not None for v in s["hourly2026"])]
        facts = None
        note = None
        if not flow:
            note = "這個縣市境內沒有國道電子收費門架的路段資料，所以沒有車流可猜"
            if name in ("花蓮縣", "臺東縣"):
                note = "東部沿海沒有國道，這個縣市境內沒有國道電子收費門架的路段資料，所以沒有車流可猜"
        else:
            vk = {"N": 0.0, "S": 0.0}
            used = mixed = 0
            for s in flow:
                v = s["hourly2026"][8]
                if s["dir"] != s["dirEnd"]:
                    mixed += 1
                    continue
                if v is None:
                    continue
                vk[s["dir"]] += v * s["distanceKm"]
                used += 1
            if vk["N"] + vk["S"] > 0:
                ratio = vk["N"] / vk["S"] if vk["S"] else None
                if abs(vk["N"] - vk["S"]) / (vk["N"] + vk["S"]) < 0.05:
                    ans = "差不多（相差不到 5%）"
                else:
                    ans = "往北較多" if vk["N"] > vk["S"] else "往南較多"
                facts = dict(year=2026, hour=8, northVehKm=round(vk["N"]), southVehKm=round(vk["S"]), northOverSouth=None if ratio is None else round(ratio, 3),
                             answer=ans, sectionsUsed=used, sectionsMixedDirectionExcluded=mixed,
                             unit="車公里＝該小時平均車次乘路段公里；路段整段算在中點所在縣市；低於 10 的小時格不計；起訖方向不同的連絡段不計")
            else:
                note = "這個縣市有門架路段，但 8 時的量都低於 10，不顯示"
        minx, miny, maxx, maxy = sg.bounds
        out.append(dict(
            name=name, polygons=poly_out, bbox=[int(minx), int(miny), int(maxx), int(maxy)], areaKm2=round(full.area / 1e6, 1),
            hasTerrain=name not in NO_TERRAIN, terrain=dsm_info.get(name),
            stations=dict(st_count[name]), stationsTotal=sum(st_count[name].values()),
            sectionIds=[s["id"] for s in mine], sectionsWithFlow=len(flow), note=note, guess=facts,
        ))
    rep("縣市輪廓頂點", npts, "；有流量路段的縣市", sum(1 for c in out if c["sectionsWithFlow"]), "；沒有的", [c["name"] for c in out if not c["sectionsWithFlow"]])
    rep("猜題答案：", {c["name"]: c["guess"]["answer"] for c in out if c["guess"]})
    doc = dict(crs="EPSG:3826", simplification="coverage_simplify 200 m（相鄰縣市共用邊界一起簡化）；碎於 0.1 平方公里的小島略去",
               polygons="每個縣市是多個多邊形；每個多邊形第一個環是外框，其餘是洞",
               limits=["縣市的路段以路段中點所在縣市為準，不依實際跨縣市長度切分", "車站依位置落在哪個縣市計"], counties=out)
    (OUT / "counties.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


# ------------------------------------------------------------------ main
if MODE == "stations":
    # B2a：只替現有的 data/lines.json 每一站補上 town（不重算線形、縣市、地形）；其他欄位逐字不變
    p = OUT / "lines.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    for s in doc["stations"]:
        s.pop("town", None)
    assign_station_towns(doc["stations"])
    doc["stationTown"] = STATION_TOWN_RULE
    p.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    rep("lines.json", p.stat().st_size, "bytes")
    sys.exit(0)

if MODE == "dsm":
    OUT.mkdir(parents=True, exist_ok=True)
    build_county_dsm(load_counties())
    sys.exit(0)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    county = load_counties()
    rep("縣市", len(county), list(county.index))
    stations = build_lines(county)
    dsm_info, tb, tb64 = build_county_dsm(county)
    build_counties(county, stations, dsm_info)
    for f in ("lines.json", "counties.json"):
        rep(f, (OUT / f).stat().st_size, "bytes")


main()
