"""T12：OSM 機場與跑道 → data/airports.json（本島有定期航班的民用機場；跑道畫成地面上的短線加名稱）。

狀態：2026-11-16 寫好、還沒跑（要讀 313 MB 的 OSM 檔）。第一次跑的人要看印出來的檢查表，對不上就停下來回報，不要調到對上。

輸入：realestate_lvr/data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，資料日期 2026-11-07；build_roads.py 用同一個檔）。
  - 機場範圍：multipolygons 圖層 aeroway='aerodrome'，用 other_tags 的 icao 對白名單。
  - 跑道：lines 圖層 other_tags 含 "aeroway"=>"runway"（OSM 跑道通常是一條從頭到尾的中心線）；
    也有人把跑道畫成面，所以 multipolygons 圖層 aeroway='runway' 也取，面取最小外接矩形的長軸當中心線。
  - 只留落在白名單機場範圍裡（外擴 300 公尺）的跑道。直升機坪（helipad）、滑行道不取。
輸出：data/airports.json，EPSG:3826 整數公尺（和 roads.json 同一套座標），格式：
  {"about": {...}, "crs": "EPSG:3826",
   "airports": [{"icao": "RCTP", "iata": "TPE", "name": "桃園國際機場", "label": [x, y], "elev_m": 33 或 null,
                 "runways": [{"ref": "05L/23R", "a": [x, y], "b": [x, y], "len_m": 3660, "width_m": 60 或 null,
                              "heading_deg": 53.4}]}],
   "missing": [...沒找到的機場...]}
  heading_deg 是從 a 指向 b 的方位角（正北 0、順時針），用格網北，和真北在台灣差不到 1 度。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_airports.py
檢查（會印出來）：每個機場有沒有找到、幾條跑道、跑道長度是否在 800–4200 公尺之間；
  桃園應該有兩條約 3,660 與 3,800 公尺的跑道、松山一條約 2,600 公尺（【文獻】民航局公開資料的約略值，原文未讀，只當合理範圍）。
"""
import json, math, os, re, sys, time

import pyogrio
import shapely
from shapely.geometry import LineString, MultiLineString

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
OUT = f'{ROOT}/game_proto/taiwan_3d/data/airports.json'
MAIN_CLIP = (140000, 2400000, 360000, 2810000)   # 和 build_geo.py、build_roads.py 相同（本島）
BUFFER_M = 300

# 本島有定期航班的民用機場（依卡 4.2 第 4 點；恆春是資料裡有的其他本島機場，班次很少）
WANT = [
    ('RCTP', 'TPE', '桃園國際機場'),
    ('RCSS', 'TSA', '臺北松山機場'),
    ('RCMQ', 'RMQ', '臺中國際機場'),
    ('RCKH', 'KHH', '高雄國際機場'),
    ('RCNN', 'TNN', '臺南機場'),
    ('RCKU', 'CYI', '嘉義機場'),
    ('RCYU', 'HUN', '花蓮機場'),
    ('RCFN', 'TTT', '臺東豐年機場'),
    ('RCKW', 'HCN', '恆春機場'),
]
REQUIRED = {'RCTP', 'RCSS', 'RCMQ', 'RCKH', 'RCNN', 'RCKU', 'RCYU', 'RCFN'}
EXPECT_LEN = {'RCTP': [3660, 3800], 'RCSS': [2600]}   # 約略值，容許 ±10%


def log(*a):
    print(*a, flush=True)


def tag(other, key):
    # other_tags 沒有值時 pandas 給 NaN（float），當成空字串（2026-11-16 第一次跑撞到）
    m = re.search(r'"%s"=>"([^"]*)"' % re.escape(key), other if isinstance(other, str) else '')
    return m.group(1) if m else None


def centerline(geom):
    """跑道幾何 → (a, b) 兩端點。線：取最遠的兩端；面：最小外接矩形的長軸。"""
    if geom.geom_type in ('Polygon', 'MultiPolygon'):
        rect = geom.minimum_rotated_rectangle
        pts = list(rect.exterior.coords)[:4]
        e = [(pts[i], pts[(i + 1) % 4]) for i in range(4)]
        short = sorted(e, key=lambda s: math.dist(*s))[:2]       # 兩條短邊＝跑道的兩頭
        mid = [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in short]
        return mid[0], mid[1], round(math.dist(*short[0]))      # 短邊長＝寬度
    if isinstance(geom, MultiLineString):
        geom = shapely.line_merge(geom)
    coords = list(geom.coords) if isinstance(geom, LineString) else [c for g in geom.geoms for c in g.coords]
    best = max(((p, q) for p in (coords[0], coords[-1]) for q in coords), key=lambda s: math.dist(*s))
    return best[0], best[1], None


def heading(a, b):
    return round((math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) + 360) % 360, 1)


# ------------------------------------------------------------------ read
aero = pyogrio.read_dataframe(PBF, layer='multipolygons', columns=['name', 'aeroway', 'other_tags'],
                              where="aeroway IN ('aerodrome', 'runway')").to_crs(3826)
log('讀 multipolygons（aerodrome、runway）：', len(aero), '筆', f'{time.time()-T0:.1f}s')
rw_lines = pyogrio.read_dataframe(PBF, layer='lines', columns=['name', 'other_tags'],
                                  where="other_tags LIKE '%\"aeroway\"=>\"runway\"%'").to_crs(3826)
log('讀 lines（runway）：', len(rw_lines), '條', f'{time.time()-T0:.1f}s')

dromes = aero[aero.aeroway == 'aerodrome'].copy()
dromes['icao'] = dromes.other_tags.map(lambda s: tag(s, 'icao'))
rw_areas = aero[aero.aeroway == 'runway'].copy()

runways = []
for src, df in (('line', rw_lines), ('area', rw_areas)):
    for _, r in df.iterrows():
        if tag(r.other_tags, 'disused') == 'yes' or tag(r.other_tags, 'abandoned') == 'yes':
            continue
        runways.append((src, r.geometry, tag(r.other_tags, 'ref'), tag(r.other_tags, 'width')))

airports, missing, checks = [], [], []
for icao, iata, name in WANT:
    d = dromes[dromes.icao == icao]
    if d.empty:
        missing.append({'icao': icao, 'name': name, '原因': 'OSM 裡找不到 icao 標籤相符的 aerodrome 面'})
        checks.append(f'{icao} {name}：沒找到機場範圍')
        continue
    area = shapely.union_all(list(d.geometry))
    zone = area.buffer(BUFFER_M)
    mine, seen_refs = [], set()
    # 同一個 ref 的跑道線若被切成好幾段（2026-11-16 第一次跑：高雄 09/27 被切成 2544＋447＋157 公尺三段），
    # 先合成一條，取所有頂點裡最遠的兩點當兩端
    cand, by_ref = [], {}
    for src, g, ref, width in runways:
        if not zone.contains(g.centroid):
            continue
        if src == 'line' and ref:
            if ref in by_ref:
                by_ref[ref][1].append(g)
                continue
            by_ref[ref] = (len(cand), [g])
        cand.append((src, g, ref, width))
    for ref, (i, gs) in by_ref.items():
        if len(gs) > 1:
            src, _, _, width = cand[i]
            cand[i] = ('merged', gs, ref, width)
    for src, g, ref, width in cand:
        if src == 'merged':
            pts = [c for gg in g for c in gg.coords]
            a, b = max(((p, q) for p in pts for q in pts), key=lambda s: math.dist(*s))
            w_area = None
        else:
            a, b, w_area = centerline(g)
        L = round(math.dist(a, b))
        key = ref or f'{round(a[0])},{round(a[1])}'
        if src == 'area' and key in seen_refs:   # 同一條跑道線和面都有：留線
            continue
        seen_refs.add(key)
        try:
            w = float(width) if width else w_area
        except ValueError:
            w = w_area
        mine.append({'ref': ref, 'a': [round(a[0]), round(a[1])], 'b': [round(b[0]), round(b[1])],
                     'len_m': L, 'width_m': None if w is None else round(w), 'heading_deg': heading(a, b)})
    c = area.representative_point()
    if not (MAIN_CLIP[0] <= c.x <= MAIN_CLIP[2] and MAIN_CLIP[1] <= c.y <= MAIN_CLIP[3]):
        checks.append(f'{icao} {name}：機場範圍不在本島裁切框內，請查')
    ele = tag(d.iloc[0].other_tags, 'ele')
    try:
        ele = round(float(ele)) if ele else None
    except ValueError:
        ele = None
    zh = tag(d.iloc[0].other_tags, 'name:zh') or d.iloc[0]['name'] or name
    airports.append({'icao': icao, 'iata': iata, 'name': name, 'osm_name': zh, 'label': [round(c.x), round(c.y)],
                     'elev_m': ele, 'runways': sorted(mine, key=lambda r: -r['len_m'])})
    lens = [r['len_m'] for r in mine]
    bad = [L for L in lens if not 800 <= L <= 4200]
    line = f'{icao} {name}：{len(mine)} 條跑道，長度 {lens}'
    if not mine:
        line += '　⚠ 沒有跑道'
    if bad:
        line += f'　⚠ 長度超出 800–4200：{bad}'
    for exp in EXPECT_LEN.get(icao, []):
        if not any(abs(L - exp) <= exp * 0.1 for L in lens):
            line += f'　⚠ 找不到約 {exp} 公尺的跑道'
    checks.append(line)

log('— 檢查 —')
for c in checks:
    log(c)
need = [m['icao'] for m in missing if m['icao'] in REQUIRED]
about = {
    '說明': '本島有定期航班的民用機場與跑道位置；只畫位置，沒有班次。跑道是 OSM 的中心線（或跑道面的長軸）。',
    '來源': 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07',
    '處理': f'轉 EPSG:3826；aerodrome 面用 icao 標籤對白名單；跑道取 aeroway=runway 的線與面，落在機場範圍外擴 {BUFFER_M} 公尺內才留；disused、abandoned 不取',
    '座標格式': 'EPSG:3826 整數公尺；heading_deg 為格網北方位角',
    '檢查': checks,
}
doc = {'about': about, 'crs': 'EPSG:3826', 'airports': airports, 'missing': missing}
s = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
with open(OUT, 'w', encoding='utf-8') as f:
    f.write(s)
log('寫出', OUT, len(s.encode('utf-8')), 'bytes', f'{time.time()-T0:.1f}s')
if need:
    log('⚠ 必要機場沒找到：', need, '——檔案照樣寫出（missing 欄有列），但請停下來回報，不要當成完成')
    sys.exit(2)
