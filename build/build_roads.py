"""T11：OSM 平面道路 → 全島檔 roads.json、每個縣市一個 roads/<縣市>.json、交流道周圍接得上的路 roads/ic.json。

輸入：data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，資料日期 2026-11-07）、鄉鎮界線 town_1140318、
      data/transport/freeway_ic/國道*.csv（高公局交流道清單，build_geo.py 也用它）。
只取 highway＝trunk、primary、secondary、tertiary 與它們的 _link；motorway 不取（國道已經有了）。
施工中、計畫中（other_tags 有 construction、proposed）的不取。隧道、橋照樣取。
T17：帶 abandoned:highway 標籤的、access 是 no 或 private 的也不取；落在沒有地形格子上的部分不畫（用 terrain_200m.bin 判斷）：綠島沒有地形，整島不畫；蘭嶼有地形，有地形的路段照畫。
motorway_link 不畫，只用來找「交流道的匝道接到哪條平面道路」。

座標：EPSG:3826 整數公尺；每條線存成 [x0, y0, dx1, dy1, dx2, dy2, ...]（第一點絕對座標，之後是和前一點的差）。
用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_roads.py [--shift-test]
  --shift-test：負控制用，把全島檔裡最長的一條省道層級線整條往東移 20 公里（只改 roads.json，不改縣市檔）。
"""
import csv, glob, heapq, json, math, os, re, sys, time
from collections import defaultdict
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely, shapely.affinity
from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import linemerge, unary_union, substring

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TOWN = f'zip://{ROOT}/data/boundary/town_1140318.zip!TOWN_MOI_1140318.shp'
ICDIR = f'{ROOT}/data/transport/freeway_ic'
OUT = f'{ROOT}/game_proto/taiwan_3d/data'
OUTC = f'{OUT}/roads'
MAIN_CLIP = (140000, 2400000, 360000, 2810000)   # 和 build_geo.py 相同
OFF_ISLAND = ['澎湖縣', '金門縣', '連江縣']
GRADES = ['trunk', 'primary', 'secondary', 'tertiary']
GRADE_ZH = {'trunk': '快速公路與部分省道（OSM trunk）', 'primary': '省道層級（OSM primary）', 'secondary': '縣道層級（OSM secondary）', 'tertiary': '鄉道與市區主要道路（OSM tertiary）'}
ISL_GRADES = ['trunk', 'primary', 'secondary']
ISL_TOL, ISL_MINLEN, ISL_TARGET = 60.0, 300.0, 700_000
CTY_TOL, CTY_MINLEN, CTY_TARGET = 15.0, 60.0, 500_000
IC_RADIUS, IC_TOL = 1500.0, 25.0   # T17：沿路網的距離 3 公里 → 1.5 公里
SHIFT_TEST = '--shift-test' in sys.argv
os.makedirs(OUTC, exist_ok=True)
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


# ------------------------------------------------------------------ read
want = GRADES + [g + '_link' for g in GRADES] + ['motorway_link']
where = 'highway IN (%s)' % ','.join("'%s'" % w for w in want)
raw = pyogrio.read_dataframe(PBF, layer='lines', columns=['highway', 'other_tags'], where=where)
log('讀 OSM lines 圖層：', len(raw), '條', f'{time.time()-T0:.1f}s')
ot = raw.other_tags.fillna('')
bad = ot.str.contains('"construction"=>') | ot.str.contains('"proposed"=>')
log('施工中／計畫中標籤，不取：', int(bad.sum()), '條')
# T17：廢棄（abandoned:highway）與禁止通行、私人道路（access=no、private）也不取
bad_ab = ot.str.contains('"abandoned:highway"=>')
bad_ac = ot.str.contains('"access"=>"no"', regex=False) | ot.str.contains('"access"=>"private"', regex=False)
log('T17 abandoned:highway 標籤，不取：', int((bad_ab & ~bad).sum()), '條；access=no／private，不取：', int((bad_ac & ~bad & ~bad_ab).sum()), '條')
bad = bad | bad_ab | bad_ac
raw = raw[~bad].copy()
raw['grade'] = raw.highway.str.replace('_link', '', regex=False)
raw = raw.drop(columns='other_tags').to_crs(3826)
raw['geometry'] = raw.geometry.clip_by_rect(*MAIN_CLIP)
raw = raw[raw.geometry.notna()].copy()
raw = raw[~raw.geometry.is_empty].copy()
ramps = raw[raw.highway == 'motorway_link'].copy()
roads = raw[raw.grade.isin(GRADES)].copy()
log('裁到本島範圍後：平面道路', len(roads), '條、國道匝道（只用來接交流道）', len(ramps), '條')


# T17：地形網格（和頁面同一份 terrain_200m.bin）；沒有地形的格子上的線不畫，避免浮在海上
TER = json.load(open(f'{OUT}/terrain_200m.json'))
TER_A = np.fromfile(f'{OUT}/terrain_200m.bin', dtype='<i2').reshape(TER['rows'], TER['cols'])


def ter_ok(xy):
    c = np.floor((xy[:, 0] - TER['originX']) / TER['cellMetres']).astype(np.int64)
    r = np.floor((TER['originY'] - xy[:, 1]) / TER['cellMetres']).astype(np.int64)
    ok = (c >= 0) & (c < TER['cols']) & (r >= 0) & (r < TER['rows'])
    out = np.zeros(len(xy), bool)
    out[ok] = TER_A[r[ok], c[ok]] != TER['nodata']
    return out


def keep_on_terrain(parts_by_grade):
    """每條線每 100 公尺取一點，連續落在有地形的格子上的部分才留下。回傳新的分組與每個等級少掉的公里數。"""
    out, lost = {}, {}
    for g, ps in parts_by_grade.items():
        res, before = [], 0.0
        for p in ps:
            before += p.length
            seg = shapely.segmentize(p, 100.0)
            xy = np.asarray(seg.coords)[:, :2]
            ok = ter_ok(xy)
            if ok.all():
                res.append(p)
                continue
            st = None
            for i in range(len(xy) + 1):
                if i < len(xy) and ok[i]:
                    if st is None:
                        st = i
                elif st is not None:
                    if i - st >= 2:
                        res.append(LineString(xy[st:i]))
                    st = None
        out[g] = res
        lost[g] = round((before - sum(q.length for q in res)) / 1000, 2)
    return out, lost


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == 'LineString':
        return [g]
    if hasattr(g, 'geoms'):
        out = []
        for p in g.geoms:
            out += lines_of(p)
        return out
    return []


def lmerge(u):
    return linemerge(u) if u.geom_type in ('MultiLineString', 'GeometryCollection') else u


def merged_parts(geoms):
    """同一等級相接的線段合併成最長的鏈。"""
    ls = []
    for g in geoms:
        ls += lines_of(g)
    if not ls:
        return []
    return lines_of(lmerge(unary_union(ls)))


# ------------------------------------------------------------------ counties
t = gpd.read_file(TOWN)[['COUNTYNAME', 'geometry']].to_crs(3826)
t = t[~t.COUNTYNAME.isin(OFF_ISLAND)].copy()
t['geometry'] = t.geometry.clip_by_rect(*MAIN_CLIP)
t = t[~t.geometry.is_empty]
county = t.dissolve('COUNTYNAME')
county['geometry'] = shapely.make_valid(county.geometry.values)
log('本島縣市：', len(county))


# ------------------------------------------------------------------ encode / write
def enc(line, tol):
    g = line.simplify(tol, preserve_topology=False) if tol > 0 else line
    c = np.rint(np.asarray(g.coords)[:, :2]).astype(np.int64)
    # 相鄰重複點去掉
    keep = np.ones(len(c), bool)
    keep[1:] = np.any(c[1:] != c[:-1], axis=1)
    c = c[keep]
    if len(c) < 2:
        return None
    d = c.copy()
    d[1:] = c[1:] - c[:-1]
    return d.ravel().tolist()


def dec(a):
    c = np.asarray(a, dtype=np.int64).reshape(-1, 2)
    return np.cumsum(c, axis=0)


def drop_isolated_short(parts_by_grade, minlen):
    """短於 minlen 而且沒有碰到任何其他線的孤立段丟掉；碰得到別的線的短段（路口之間的短鏈）留著。"""
    allp = [(g, i, p) for g, ps in parts_by_grade.items() for i, p in enumerate(ps)]
    geoms = [p for _, _, p in allp]
    tree = shapely.STRtree(geoms)
    out = {g: [] for g in parts_by_grade}
    dropped = defaultdict(int)
    dropped_km = defaultdict(float)
    for k, (g, i, p) in enumerate(allp):
        if p.length < minlen:
            near = tree.query(p.buffer(2.0), predicate='intersects')
            if not any(j != k for j in near):
                dropped[g] += 1
                dropped_km[g] += p.length / 1000
                continue
        out[g].append(p)
    return out, dict(dropped), {g: round(v, 1) for g, v in dropped_km.items()}


def write_file(path, parts_by_grade, grades, tol, minlen, target, scope, extra=None):
    """依目標大小調整：先加大簡化容許值（最多到 2.5 倍），再從最低的等級開始拿掉；不安靜截斷。"""
    km_raw = {g: round(sum(p.length for p in parts_by_grade.get(g, [])) / 1000, 1) for g in grades}
    kept, dropped_n, dropped_km = drop_isolated_short({g: parts_by_grade.get(g, []) for g in grades}, minlen)
    steps = []
    gr = list(grades)
    tol_now = tol
    while True:
        paths = {g: [e for e in (enc(p, tol_now) for p in kept[g]) if e] for g in gr}
        km_drawn = {g: round(sum(float(np.hypot(*np.diff(dec(a), axis=0).T).sum()) for a in paths[g]) / 1000, 1) for g in gr}
        nseg = {g: len(paths[g]) for g in gr}
        about = {
            '說明': f'平面道路（{scope}），只畫位置，沒有車次資料；線的粗細是道路等級，不是車多車少。',
            '來源': 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07',
            '取的等級': [GRADE_ZH[g] for g in gr] + ['以及各等級的 _link 匝道'],
            '不取': 'motorway 與 motorway_link（國道另有圖層）；other_tags 有 construction 或 proposed 的線；帶 abandoned:highway 標籤的線；access 是 no 或 private 的線；落在沒有地形資料的格子上的部分（避免浮在海上；綠島沒有地形，整島不畫；蘭嶼有地形，有地形的路段照畫）',
            '處理': f'轉 EPSG:3826、裁到本島範圍 {MAIN_CLIP}；同一等級相接的線段合併；Douglas-Peucker 簡化容許值 {tol_now:g} 公尺；短於 {minlen:g} 公尺而且沒有接到任何其他線的孤立段丟掉',
            '座標格式': '每條線是 [x0, y0, dx1, dy1, ...]，EPSG:3826 整數公尺；第一點絕對座標，之後是和前一點的差',
            '線段數': nseg,
            '總長度公里_簡化前': {g: km_raw[g] for g in gr},
            '總長度公里_畫出': km_drawn,
            '丟掉的孤立短段': {'條數': dropped_n, '公里': dropped_km},
            '雙向分隔的路在 OSM 是兩條線，長度會算兩次': True,
            '調整紀錄': steps or ['沒有調整，第一次就在目標大小以內'],
        }
        doc = {'about': about, 'crs': 'EPSG:3826', 'grades': gr, 'paths': [paths[g] for g in gr]}
        if extra:
            doc.update(extra)
        s = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
        size = len(s.encode('utf-8'))
        if size <= target:
            break
        if tol_now < tol * 2.5 - 1e-9:
            nt = min(tol * 2.5, tol_now * 1.5)
            steps.append(f'{size} bytes 超過目標 {target}：簡化容許值 {tol_now:g} → {nt:g} 公尺')
            tol_now = nt
            continue
        if len(gr) > 1:
            steps.append(f'{size} bytes 超過目標 {target}（容許值已到 {tol_now:g} 公尺）：拿掉最低的等級 {gr[-1]}（{GRADE_ZH[gr[-1]]}）')
            gr = gr[:-1]
            tol_now = tol
            continue
        steps.append(f'只剩一個等級仍有 {size} bytes，超過目標；照樣寫出，請看報告')
        break
    with open(path, 'w', encoding='utf-8') as f:
        f.write(s)
    return dict(path=path, size=size, grades=gr, tol=tol_now, nseg=nseg, km_raw={g: km_raw[g] for g in gr}, km=km_drawn, steps=steps, dropped=dropped_n)


# ------------------------------------------------------------------ interchanges
T_LL = Transformer.from_crs(4326, 3826, always_xy=True)
ics = []
for f in sorted(glob.glob(f'{ICDIR}/國道*.csv')):
    road = re.sub(r'\(.*\)', '', os.path.basename(f)[:-4])
    rows = list(csv.reader(open(f, encoding='big5', errors='replace')))[1:]
    for r in rows:
        if len(r) < 4 or not r[0].strip():
            continue
        n = r[0].strip()
        if '系統' in n or '轉接道' in n:   # 國道接國道，不接平面道路
            continue
        try:
            x, y = T_LL.transform(float(r[2]), float(r[3]))
        except ValueError:
            continue
        ics.append(dict(name=n, road=road, x=float(x), y=float(y)))
# 同名同路（國 1 平面與高架的端點）只留一個
seen = set()
ics = [d for d in ics if not ((d['name'], d['road']) in seen or seen.add((d['name'], d['road'])))]
log('交流道（去掉系統交流道與轉接道）：', len(ics), '個')


# ------------------------------------------------------------------ build: island
t1 = time.time()
isl_parts = {g: merged_parts(roads[roads.grade == g].geometry.values) for g in GRADES}
log('全島合併：', {g: len(v) for g, v in isl_parts.items()}, f'{time.time()-t1:.1f}s')
isl_parts, isl_lost = keep_on_terrain(isl_parts)
log('T17 全島檔：沒有地形而不畫的公里', isl_lost)
isl_km_all = {g: round(sum(p.length for p in isl_parts[g]) / 1000, 1) for g in GRADES}
log('全島各等級總長度（合併後、簡化前，公里）：', isl_km_all)

ic_list = [[d['name'], d['road'], int(round(d['x'])), int(round(d['y']))] for d in ics]
isl_extra = {'ics': ic_list, 'icsAbout': '高公局交流道清單（data/transport/freeway_ic，國道*.csv）去掉系統交流道與轉接道；[名稱, 國道, x, y]，EPSG:3826 公尺'}
if SHIFT_TEST:
    p = max(isl_parts['primary'], key=lambda q: q.length)
    log('負控制：最長的省道層級線（', round(p.length / 1000, 1), '公里）往東移 20 公里')
    i = isl_parts['primary'].index(p)
    isl_parts['primary'][i] = shapely.affinity.translate(p, xoff=20000)
    isl_extra['shiftTest'] = '負控制：最長的一條 primary 線整條往東移 20 公里，測完要用建置腳本重跑還原'
r_isl = write_file(f'{OUT}/roads.json', isl_parts, ISL_GRADES, ISL_TOL, ISL_MINLEN, ISL_TARGET, '全島', isl_extra)
log('roads.json：', r_isl)
if SHIFT_TEST:
    print(json.dumps(LOG, ensure_ascii=False))
    sys.exit(0)

# ------------------------------------------------------------------ build: counties
cty_res = {}
geoms_r = roads.geometry.values
tree_r = shapely.STRtree(geoms_r)
for name, row in county.iterrows():
    t1 = time.time()
    poly = row.geometry
    idx = tree_r.query(poly, predicate='intersects')
    sub = roads.iloc[idx].copy()
    sub['geometry'] = shapely.intersection(sub.geometry.values, poly)
    sub = sub[~sub.geometry.is_empty]
    parts = {g: merged_parts(sub[sub.grade == g].geometry.values) for g in GRADES}
    parts, lost = keep_on_terrain(parts)
    if any(v > 0 for v in lost.values()):
        log(f'T17 {name}：沒有地形而不畫的公里', lost)
    r = write_file(f'{OUTC}/{name}.json', parts, GRADES, CTY_TOL, CTY_MINLEN, CTY_TARGET, name)
    cty_res[name] = r
    log(f'{name}：{r["size"]} bytes，等級 {r["grades"]}，容許值 {r["tol"]:g}，線段 {r["nseg"]}，公里 {r["km"]}，{time.time()-t1:.1f}s', r['steps'] or '')

# ------------------------------------------------------------------ build: interchange neighbourhoods
t1 = time.time()
all_lines = []
all_grade = []
for g in GRADES:
    for p in isl_parts[g]:
        all_lines.append(p)
        all_grade.append(GRADES.index(g))
tree_a = shapely.STRtree(all_lines)
ramp_geoms = [g for g in ramps.geometry.values]
tree_ramp = shapely.STRtree(ramp_geoms)


def ic_paths(d):
    """交流道周圍：從匝道接到平面道路的點出發，沿路網走 1.5 公里以內的路（Dijkstra）。"""
    P = Point(d['x'], d['y'])
    disk = P.buffer(IC_RADIUS + 200)
    cand = tree_a.query(disk, predicate='intersects')
    if not len(cand):
        return None, 'no-road'
    segs, sgrade = [], []
    for k in cand:
        c = shapely.intersection(all_lines[k], disk)
        for l in lines_of(c):
            segs.append(l)
            sgrade.append(all_grade[k])
    # 國道匝道也一起切節點（grade -1）：只用來找起點，不走、不畫
    rk = tree_ramp.query(P.buffer(1500), predicate='intersects')
    for k in rk:
        for l in lines_of(shapely.intersection(ramp_geoms[k], disk)):
            segs.append(l)
            sgrade.append(-1)
    noded = lines_of(unary_union(segs))
    gtree = shapely.STRtree(segs)
    edges = []
    for e in noded:
        if e.length < 0.5:
            continue
        mid = e.interpolate(0.5, normalized=True)
        j = gtree.nearest(mid)
        edges.append((e, sgrade[j]))
    key = lambda c: (round(c[0], 1), round(c[1], 1))
    adj = defaultdict(list)
    has_ramp = set()
    for i, (e, g) in enumerate(edges):
        a, b = key(e.coords[0]), key(e.coords[-1])
        if g < 0:
            has_ramp.add(a); has_ramp.add(b)
            continue
        adj[a].append((b, e.length, i))
        adj[b].append((a, e.length, i))
    if not adj:
        return None, 'no-road'
    nodes = list(adj.keys())
    npts = shapely.points(np.array(nodes))
    # 起點：匝道和平面道路相接的節點（離交流道 1.5 公里內）；找不到就用離交流道最近、1.2 公里內的節點
    seeds = [n for n in nodes if n in has_ramp and math.hypot(n[0] - d['x'], n[1] - d['y']) <= 1500]
    how = 'ramp'
    if not seeds:
        dd = shapely.distance(npts, P)
        i = int(np.argmin(dd))
        if dd[i] > 1200:
            return None, 'far'
        # T17：找不到匝道接點、只能用最近節點當起點的交流道不亮路（小卡照樣寫那一句）
        return None, 'nearest'
    dist = {s: 0.0 for s in seeds}
    pq = [(0.0, s) for s in seeds]
    heapq.heapify(pq)
    while pq:
        dv, u = heapq.heappop(pq)
        if dv > dist.get(u, 1e18) or dv > IC_RADIUS:
            continue
        for v, w, _ in adj[u]:
            nd = dv + w
            if nd < dist.get(v, 1e18) and nd <= IC_RADIUS:
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    out = defaultdict(list)
    for e, g in edges:
        if g < 0:
            continue
        a, b = key(e.coords[0]), key(e.coords[-1])
        da, db = dist.get(a), dist.get(b)
        if da is None and db is None:
            continue
        L = e.length
        if da is not None and db is not None and (da + L <= IC_RADIUS + 1 or db + L <= IC_RADIUS + 1):
            piece = e
        else:
            # 只走得到一部分：從走得到的那一端截到 IC_RADIUS 為止
            if da is not None and (db is None or da <= db):
                piece = substring(e, 0, max(0.0, min(L, IC_RADIUS - da)))
            else:
                piece = substring(e, max(0.0, L - (IC_RADIUS - db)), L)
        if piece.length >= 5:
            out[g].append(piece)
    res = {}
    for g, ps in out.items():
        merged = lines_of(lmerge(unary_union(ps)))
        res[GRADES[g]] = [x for x in (enc(m, IC_TOL) for m in merged) if x]
    return res, how


ic_out = []
how_n = defaultdict(int)
for d in ics:
    res, how = ic_paths(d)
    how_n[how] += 1
    if not res:
        ic_out.append(dict(name=d['name'], road=d['road'], x=int(round(d['x'])), y=int(round(d['y'])), how=how, paths={}))
        continue
    ic_out.append(dict(name=d['name'], road=d['road'], x=int(round(d['x'])), y=int(round(d['y'])), how=how, paths=res))
ic_km = [sum(float(np.hypot(*np.diff(dec(a), axis=0).T).sum()) for ps in o['paths'].values() for a in ps) / 1000 for o in ic_out]
ic_doc = {
    'about': {
        '說明': '每個交流道周圍、沿平面道路網走 1.5 公里以內接得上的路（點選國道路段或交流道時才亮）。只表示「從這裡下國道之後，附近接得上的平面道路」；下交流道之後實際走哪條路，沒有資料。',
        '來源': 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0，資料日期 2026-11-07；交流道位置：高公局交流道清單（data/transport/freeway_ic）',
        '做法': f'起點＝離交流道 1.5 公里內、國道匝道（motorway_link）和平面道路（四個等級）相接的節點；找不到這種節點的交流道不亮路（how＝nearest，paths 是空的）；沿路網最短距離走到 {IC_RADIUS:g} 公尺為止，走不完的線截斷；簡化容許值 {IC_TOL:g} 公尺',
        '起點方式': dict(how_n),
        '交流道數': len(ic_out),
        '每個交流道亮起來的路長度公里': {'中位數': round(float(np.median(ic_km)), 1), '最大': round(float(np.max(ic_km)), 1), '最小': round(float(np.min(ic_km)), 1)},
        '座標格式': '同 roads.json：[x0, y0, dx1, dy1, ...]，EPSG:3826 整數公尺',
    },
    'grades': GRADES,
    'ics': ic_out,
}
s = json.dumps(ic_doc, ensure_ascii=False, separators=(',', ':'))
with open(f'{OUTC}/ic.json', 'w', encoding='utf-8') as f:
    f.write(s)
log('ic.json：', len(s.encode('utf-8')), 'bytes；起點方式', dict(how_n), f'{time.time()-t1:.1f}s')
log('全部完成', f'{time.time()-T0:.1f}s')

summary = dict(island_lost_no_terrain_km=isl_lost, ic_km_max=round(float(np.max(ic_km)), 1), island=r_isl, counties=cty_res, island_km_all=isl_km_all, ic_bytes=len(s.encode('utf-8')), ic_how=dict(how_n), ic_km_median=round(float(np.median(ic_km)), 1), log=LOG)
os.makedirs(f'{ROOT}/game_proto/theory_layer/reports/T17_shots', exist_ok=True)
with open(f'{ROOT}/game_proto/theory_layer/reports/T17_shots/build_roads_out.json', 'w', encoding='utf-8') as f:
    json.dump(summary, f, ensure_ascii=False, indent=1)
