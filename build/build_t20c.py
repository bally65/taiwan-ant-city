"""T20c：車站、機場、港口（示意）／河川與水庫／公共地標 → data/t20c/ 下三個檔（頁面打開開關才讀）。

輸出（EPSG:3826 整數公尺；線與環的座標都是「第一點絕對、之後和前一點的差」）：
  data/t20c/hubs.json       車站（lines.json 的站點＋OSM 判斷地上或地下＋軌道方向）、機場（跑道、航廈）、港口（港區輪廓、碼頭與防波堤線）
  data/t20c/water.json      主要河川（OSM waterway=river、有名字、連起來夠長的）、水庫與湖（OSM natural=water、面積夠大的）
  data/t20c/landmarks.json  公共地標（OSM 有名字的公共設施，挑選規則見 LM_RULES）

輸入（都是本機既有檔，不下載）：
  realestate_lvr/data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，資料日期 2026-11-07；讀法和 build_rail3d.py、build_airports.py 相同：pyogrio＋GDAL 的 OSM 驅動）
  game_proto/taiwan_3d/data/lines.json（頁面原本的車站點，國土測繪中心）
只讀本島（MAIN_CLIP，和 build_geo.py、build_roads.py 相同）；離島沒有地圖檔，不收。

用法：nice -n 10 <家目錄>/.local/share/light-skills/venv/bin/python -I build_t20c.py
  另可加環境變數 T20C_CACHE=<資料夾>：把讀 OSM 的結果存成 pickle，重跑時直接用（開發用；正式輸出用不加的那一次）。
可重跑：同一份輸入跑兩次，輸出逐位元組相同（排序都是固定的、數字都四捨五入成整數）。
"""
import json, math, os, pickle, re, sys, time
from collections import defaultdict, Counter
import numpy as np, pyogrio, shapely
from shapely.geometry import LineString, Point, Polygon, MultiPolygon, MultiLineString
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TW = f'{ROOT}/game_proto/taiwan_3d'
OUT = f'{TW}/data/t20c'
LOGF = f'{ROOT}/game_proto/theory_layer/reports/T20c_shots/build_log.txt'
CACHE = os.environ.get('T20C_CACHE')
MAIN_CLIP = shapely.box(140000, 2400000, 360000, 2810000)
SRC = 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07'
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(f'[{time.time()-T0:6.1f}s]', s, flush=True)


def tags(s):
    return dict(re.findall(r'"([^"]+)"=>"([^"]*)"', s)) if isinstance(s, str) else {}


def read(key, layer, cols, where):
    if CACHE:
        fn = os.path.join(CACHE, key + '.pkl')
        if os.path.exists(fn):
            return pickle.load(open(fn, 'rb'))
    t = time.time()
    df = pyogrio.read_dataframe(PBF, layer=layer, columns=cols, where=where).to_crs(3826)
    df = df[df.geometry.notna() & df.geometry.intersects(MAIN_CLIP)].copy()
    df['tg'] = df['other_tags'].map(tags)
    df['name'] = df['name'].fillna('')
    df = df.sort_values('osm_id' if 'osm_id' in df.columns else df.columns[0], kind='stable').reset_index(drop=True)
    log(f'讀 OSM {key}（{layer}）：{len(df)} 筆'); print(f'  （{time.time()-t:.1f} 秒）', flush=True)
    if CACHE:
        os.makedirs(CACHE, exist_ok=True)
        pickle.dump(df, open(fn, 'wb'))
    return df


def col(r, k):
    v = r.get(k)
    if isinstance(v, str) and v:
        return v
    return r['tg'].get(k, '')


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == 'LineString':
        return [g]
    return [q for p in getattr(g, 'geoms', []) for q in lines_of(p)]


def polys_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == 'Polygon':
        return [g]
    return [q for p in getattr(g, 'geoms', []) for q in polys_of(p)]


def enc(coords):
    """座標 → 整數差分（第一點絕對）。連續重複的點拿掉。"""
    out, px, py = [], None, None
    for x, y in coords:
        x, y = int(round(x)), int(round(y))
        if px is None:
            out += [x, y]
        elif (x, y) != (px, py):
            out += [x - px, y - py]
        else:
            continue
        px, py = x, y
    return out


def rect_of(poly):
    """面 → 等面積的旋轉矩形：中心、長、寬、長邊方位角（度，0–180，格網北順時針）。"""
    r = poly.minimum_rotated_rectangle
    p = list(r.exterior.coords)[:4]
    e1, e2 = math.dist(p[0], p[1]), math.dist(p[1], p[2])
    if e1 >= e2:
        L, W, a, b = e1, e2, p[0], p[1]
    else:
        L, W, a, b = e2, e1, p[1], p[2]
    k = math.sqrt(poly.area / max(1.0, L * W))   # 縮成和原輪廓等面積
    c = r.centroid
    brg = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 180
    return int(round(c.x)), int(round(c.y)), int(round(L * k)), int(round(W * k)), int(round(brg))


# ================================================================== 讀 OSM（一次一個）
rails = read('rails', 'lines', ['osm_id', 'name', 'railway', 'other_tags'], "railway IN ('rail','subway','light_rail','monorail')")
rivers = read('river', 'lines', ['osm_id', 'name', 'waterway', 'other_tags'], "waterway='river'")
lines2 = read('lines2', 'lines', ['osm_id', 'name', 'man_made', 'other_tags'],
              "man_made IN ('pier','breakwater','quay') OR other_tags LIKE '%\"aeroway\"=>\"runway\"%'")
mpoly = read('mpoly', 'multipolygons', ['osm_id', 'osm_way_id', 'name', 'aeroway', 'amenity', 'landuse', 'leisure', 'man_made', 'natural', 'tourism', 'building', 'other_tags'],
             "\"natural\"='water' OR aeroway IN ('aerodrome','runway','terminal') OR landuse IN ('port','harbour') OR other_tags LIKE '%\"harbour\"=>%' "
             "OR amenity IN ('townhall','university') OR tourism='museum' OR leisure='stadium' OR man_made='lighthouse' "
             "OR name LIKE '%遊客中心%' OR name LIKE '%遊客服務中心%' OR name LIKE '%站前廣場%'")
mpoly['osm_id'] = mpoly['osm_id'].fillna('')
mpoly['osm_way_id'] = mpoly['osm_way_id'].fillna('')
mpoly = mpoly.sort_values(['osm_id', 'osm_way_id'], kind='stable').reset_index(drop=True)
pts = read('pts', 'points', ['osm_id', 'name', 'man_made', 'other_tags'],
           "man_made='lighthouse' OR other_tags LIKE '%\"amenity\"=>\"townhall\"%' OR other_tags LIKE '%\"amenity\"=>\"university\"%' "
           "OR other_tags LIKE '%\"tourism\"=>\"museum\"%' OR other_tags LIKE '%\"leisure\"=>\"stadium\"%' OR name LIKE '%遊客中心%' "
           "OR name LIKE '%遊客服務中心%' OR name LIKE '%站前廣場%' OR other_tags LIKE '%\"aeroway\"=>\"terminal\"%'")
os.makedirs(OUT, exist_ok=True)
lines_json = json.load(open(f'{TW}/data/lines.json', encoding='utf-8'))
summary = {}

# ================================================================== 一、車站、機場、港口
# --- 車站：頁面原本的站點（國土測繪中心），用 OSM 的軌道判斷方向、地上或地下
SYSI = {'HSR': 0, 'TRA': 1, 'MRT': 2}
TR = rails[~rails['tg'].map(lambda t: t.get('service', '') in ('yard', 'siding', 'crossover', 'spur') or 'construction' in t.get('railway', '') or t.get('disused') == 'yes')].copy()
TR['under'] = TR['tg'].map(lambda t: (t.get('tunnel', 'no') not in ('no', '')) or t.get('location') == 'underground' or (t.get('layer', '0').lstrip('-').isdigit() and int(t.get('layer', '0')) < 0))
tr_geoms = list(TR.geometry)
tr_tree = STRtree(tr_geoms)
# T20c 驗收後補修：OSM 判斷錯的站，照一般知道的車站結構人工指定（沒有拿外部資料逐站查；拿不準的不列，照 OSM 判斷）
#   鍵＝(系統, lines.json 站名)；值＝1 地下、0 地上
UNDER_FIX = {
    ('TRA', '基隆（北站）站'): 0, ('TRA', '基隆（南站）站'): 0,   # 月臺在地面；旁邊有隧道口
    ('TRA', '楊梅站'): 0, ('TRA', '路竹站'): 0, ('TRA', '牡丹站'): 0, ('TRA', '林榮新光站'): 0,   # 地面站；附近有地下道或隧道口
    ('TRA', '新左營站'): 1,   # 高雄鐵路地下化後的地下站
    ('MRT', '高鐵桃園站'): 1,   # 機場捷運 A18，地下站
}
stations = []
nU = Counter()
nFix = []
for s in sorted(lines_json['stations'], key=lambda s: (SYSI[s['sys']], s['name'], s['x'], s['y'])):
    p = Point(s['x'], s['y'])
    idx = tr_tree.query(p.buffer(150))
    best = None
    for i in idx:
        g = tr_geoms[i]
        d = g.distance(p)
        if best is None or d < best[0]:
            best = (d, i)
    if best is None:
        brg, u, dm = 0, 0, None
    else:
        g = tr_geoms[best[1]]
        f = g.project(p)
        a, b = g.interpolate(max(0, f - 40)), g.interpolate(min(g.length, f + 40))
        brg = int(round(math.degrees(math.atan2(b.x - a.x, b.y - a.y)) % 180))
        # 地下：最近的軌道（150 公尺內）標了隧道或地下；離 60 公尺以上的不判斷（當地上）
        u = 1 if (best[0] <= 60 and bool(TR['under'].iloc[best[1]])) else 0
        dm = round(best[0])
    fk = (s['sys'], s['name'])
    if fk in UNDER_FIX:
        nFix.append(f"{s['name']}（{s['sys']}）{u}→{UNDER_FIX[fk]}")
        u = UNDER_FIX[fk]
    nU[(s['sys'], u)] += 1
    stations.append([s['name'], SYSI[s['sys']], int(s['x']), int(s['y']), brg, u])
assert len(nFix) == len(UNDER_FIX), ('人工指定的站名沒全部對到', nFix)
log('車站人工指定地上／地下', len(nFix), '、'.join(sorted(nFix)))
log('車站', len(stations), dict(sorted((f'{k[0]}{"地下" if k[1] else "地上"}', v) for k, v in nU.items())))
summary['stations'] = {'n': len(stations), 'byKind': {f'{k[0]}{"地下" if k[1] else "地上"}': v for k, v in sorted(nU.items())}}

# --- 機場：本島有定期航班的民用機場（和 build_airports.py 同一份白名單）；軍用基地不收
WANT = [('RCTP', '桃園國際機場'), ('RCSS', '臺北松山機場'), ('RCMQ', '臺中國際機場'), ('RCKH', '高雄國際機場'), ('RCNN', '臺南機場'),
        ('RCKU', '嘉義機場'), ('RCYU', '花蓮機場'), ('RCFN', '臺東豐年機場'), ('RCKW', '恆春機場')]
AD = mpoly[mpoly['aeroway'] == 'aerodrome']
airports = []
rw_lines = lines2[lines2['tg'].map(lambda t: t.get('aeroway') == 'runway')]
term = mpoly[mpoly['aeroway'] == 'terminal']
for icao, nm in WANT:
    a = AD[AD['tg'].map(lambda t: t.get('icao') == icao)]
    if not len(a):
        log('機場沒找到', icao, nm)
        continue
    area = unary_union(list(a.geometry)).buffer(300)
    rws = []
    for _, r in rw_lines.iterrows():
        g = r.geometry
        if not area.contains(g.centroid):
            continue
        if r['tg'].get('disused') == 'yes' or r['tg'].get('abandoned') == 'yes':
            continue
        cs = [c for ls in lines_of(shapely.line_merge(g) if g.geom_type == 'MultiLineString' else g) for c in ls.coords]
        pa, pb = max(((p, q) for p in (cs[0], cs[-1]) for q in cs), key=lambda s: math.dist(*s))
        L = math.dist(pa, pb)
        if L < 600:   # 短的（直升機坪旁、模型機場）不畫
            continue
        w = r['tg'].get('width', '')
        try:
            w = float(re.sub('[^0-9.]', '', w)) if w else 45.0
        except ValueError:
            w = 45.0
        w = max(30.0, min(70.0, w))
        rws.append([int(round(pa[0])), int(round(pa[1])), int(round(pb[0])), int(round(pb[1])), int(round(w))])
    rws.sort()
    tms = []
    for _, r in term.iterrows():
        g = r.geometry
        if not area.contains(g.representative_point()):
            continue
        n = r['name']
        if any(k in n for k in ('貨運', '觀景')):
            continue
        for pg in polys_of(g):
            if pg.area < 800:
                continue
            tms.append([n] + list(rect_of(pg)))
    tms.sort(key=lambda t: (t[1], t[2]))
    airports.append({'icao': icao, 'name': nm, 'runways': rws, 'terminals': tms})
    log('機場', icao, nm, '跑道', len(rws), '航廈', len(tms))
summary['airports'] = {a['name']: {'runways': len(a['runways']), 'terminals': len(a['terminals'])} for a in airports}

# --- 港口：OSM 港區的面（landuse=harbour／port 或 harbour 標籤），有名字、名字裡有「港」的才收；
#     軍事、海巡、工業專用港不收；商港照名字對白名單，名字有「漁港」的算漁港，其他寫「港口」
COMM = ['基隆港', '臺北港', '臺中港', '高雄港', '花蓮港', '蘇澳港', '安平港', '安平商港', '布袋港']
PT = mpoly[(mpoly['landuse'].isin(['port', 'harbour'])) | (mpoly['tg'].map(lambda t: 'harbour' in t))]
ports = []
skipped_ports = []
for _, r in PT.iterrows():
    n = r['name'].strip()
    if not n or '港' not in n:
        continue
    if any(k in n for k in ('海巡', '軍', '專用港', '營區')):
        skipped_ports.append(n)
        continue
    if r['natural'] == 'water' and r['tg'].get('water') not in ('harbour', 'harbor', None, ''):
        pass
    kind = 0 if n in COMM else (1 if '漁港' in n else 2)
    for pg in polys_of(r.geometry):
        if pg.area < 3000:
            continue
        ports.append({'n': n, 'k': kind, 'ring': pg.simplify(10).exterior, 'poly': pg})
# 同名同位置（面積重疊八成以上）只留大的
ports.sort(key=lambda p: (-p['poly'].area, p['n']))
keep = []
for p in ports:
    if any(q['n'] == p['n'] and q['poly'].intersection(p['poly']).area > 0.8 * p['poly'].area for q in keep):
        continue
    keep.append(p)
ports = keep
piers = lines2[lines2['man_made'].isin(['pier', 'breakwater', 'quay'])]
pier_geoms = list(piers.geometry)
pier_tree = STRtree(pier_geoms)
port_out = []
for p in sorted(ports, key=lambda p: (p['k'], p['n'], round(p['poly'].centroid.x))):
    zone = p['poly'].buffer(200)
    pl = []
    for i in sorted(pier_tree.query(zone)):
        g = pier_geoms[i]
        if not zone.intersects(g):
            continue
        for ls in lines_of(g.intersection(zone)):
            if ls.length < 30:
                continue
            pl.append(enc(ls.simplify(5).coords))
    pl.sort()
    c = p['poly'].representative_point()
    port_out.append({'n': p['n'], 'k': p['k'], 'c': [int(round(c.x)), int(round(c.y))], 'r': enc(p['ring'].coords), 'p': pl})
log('港口', len(port_out), Counter(['商港', '漁港', '港口'][p['k']] for p in port_out), '碼頭與防波堤線', sum(len(p['p']) for p in port_out), '沒收', sorted(set(skipped_ports)))
summary['ports'] = {'n': len(port_out), 'byKind': dict(Counter(['商港', '漁港', '港口'][p['k']] for p in port_out)), 'pierLines': sum(len(p['p']) for p in port_out), 'skipped': sorted(set(skipped_ports))}

hubs = {
    'about': {'說明': 'T20c 車站、機場、港口的簡單模型（示意）。位置是量的（國土測繪中心車站點、OpenStreetMap），外形、高度、月臺長度都是示意。',
              '來源': '車站點：國土測繪中心（頁面 lines.json 同一份）；車站方向、地上或地下、跑道、航廈、港區、碼頭與防波堤：' + SRC,
              '車站': '每站 [名稱, 系統 0 高鐵 1 臺鐵 2 捷運, x, y, 軌道方向（度，0–180）, 1＝地下站]。方向與地上地下取 150 公尺內最近的 OSM 軌道（排除側線、調車場、施工與廢線）；最近的軌道在 60 公尺內而且標了隧道、地下或 layer<0 才算地下站。這樣判錯的 ' + str(len(UNDER_FIX)) + ' 站照一般知道的車站結構人工指定（' + '、'.join(k[1] for k in UNDER_FIX) + '）；其他站沒有逐站核對，可能還有判錯的。',
              '機場': '本島有定期航班的民用機場（白名單，和 build_airports.py 相同）；跑道＝OSM aeroway=runway 的線、600 公尺以上，寬度用 OSM 的 width（沒寫就 45 公尺，限 30–70）；航廈＝OSM aeroway=terminal 的面，畫成等面積的旋轉矩形（名稱含「貨運」「觀景」的不收）。軍用基地不收。',
              '港口': 'OSM 港區的面（landuse=harbour／port 或有 harbour 標籤），名字裡有「港」才收；名稱含海巡、軍、專用港、營區的不收。k：0 商港（名字在白名單：' + '、'.join(COMM) + '）、1 漁港（名字有「漁港」）、2 港口（OSM 沒寫是哪一種）。r＝港區外框（簡化 10 公尺）；p＝港區外擴 200 公尺內的碼頭、防波堤線（OSM man_made=pier、breakwater、quay）。',
              '座標': 'EPSG:3826 整數公尺；線與環是第一點絕對、之後和前一點的差'},
    'stations': stations, 'airports': airports, 'ports': port_out,
}

# ================================================================== 二、河川與水庫
RIV_MIN_KM = 8.0
RIV_TOL = 30.0
R = rivers[(rivers['name'] != '')].copy()
comp = []   # 同名、相連（50 公尺內）的線合成一條河
for nm in sorted(set(R['name'])):
    gs = [g for g in R[R['name'] == nm].geometry]
    u = unary_union(gs)
    merged = u if u.geom_type == "LineString" else shapely.line_merge(u)
    parts = lines_of(merged)
    blobs = polys_of(unary_union([p.buffer(50) for p in parts]))
    for bl in blobs:
        ps = [p for p in parts if bl.intersects(p)]
        L = sum(p.length for p in ps)
        comp.append((nm, L, ps))
riv = [c for c in comp if c[1] >= RIV_MIN_KM * 1000]
riv.sort(key=lambda c: (-round(c[1]), c[0]))
river_out = []
for nm, L, ps in riv:
    cls = 2 if L >= 60000 else (1 if L >= 25000 else 0)
    paths = []
    for p in sorted(ps, key=lambda p: (-p.length, p.coords[0])):
        s = p.simplify(RIV_TOL)
        if s.length < 60:
            continue
        paths.append(enc(s.coords))
    longest = max(ps, key=lambda p: p.length)
    m = longest.interpolate(0.5, normalized=True)
    river_out.append({'n': nm, 'c': cls, 'km': round(L / 1000, 1), 'lab': [int(round(m.x)), int(round(m.y))], 'p': paths})
log('河川（有名字、相連合併後 ≥', RIV_MIN_KM, '公里）', len(river_out), '條，總長 %.0f 公里' % (sum(r['km'] for r in river_out)),
    '；寬的（≥60 公里）', sum(1 for r in river_out if r['c'] == 2), '、中（25–60）', sum(1 for r in river_out if r['c'] == 1), '、其他', sum(1 for r in river_out if r['c'] == 0))
CHECK_RIV = ['淡水河', '基隆河', '新店溪', '大漢溪', '頭前溪', '大甲溪', '烏溪', '濁水溪', '曾文溪', '高屏溪', '蘭陽溪', '秀姑巒溪', '卑南溪']
have = {r['n'] for r in river_out}
log('卡上點名的河：', '、'.join(n + ('' if n in have else '（沒有）') for n in CHECK_RIV))
summary['rivers'] = {'n': len(river_out), 'km': round(sum(r['km'] for r in river_out)), 'missingNamed': [n for n in CHECK_RIV if n not in have]}

LAKE_MIN = 1e5   # 0.1 平方公里
WKEEP = ('reservoir', 'lake', 'lagoon')
W = mpoly[mpoly['natural'] == 'water'].copy()
W['water'] = W['tg'].map(lambda t: t.get('water', ''))
W['A'] = W.geometry.area
cand = W[(W['A'] >= LAKE_MIN) & (W['water'].isin(WKEEP) | ((W['water'] == '') & W['name'].str.contains('水庫|湖|潭|埤')))]
lakes = []
for _, r in cand.iterrows():
    for pg in polys_of(r.geometry):
        if pg.area < LAKE_MIN:
            continue
        s = pg.simplify(20)
        if s.is_empty or s.geom_type != 'Polygon':
            continue
        lakes.append((r['name'], r['water'] or '', s))
lakes.sort(key=lambda t: (-round(t[2].area), t[0]))
lake_out = []
for nm, wt, s in lakes:
    c = s.representative_point()
    lake_out.append({'n': nm, 'k': {'reservoir': 0, 'lake': 1, 'lagoon': 2}.get(wt, 3), 'a': round(s.area / 1e6, 2), 'lab': [int(round(c.x)), int(round(c.y))], 'r': enc(s.exterior.coords[:-1])})
log('水庫與湖（≥ 0.1 平方公里）', len(lake_out), '個，有名字', sum(1 for l in lake_out if l['n']), '；總面積 %.1f 平方公里' % sum(l['a'] for l in lake_out))
summary['lakes'] = {'n': len(lake_out), 'named': sum(1 for l in lake_out if l['n']), 'km2': round(sum(l['a'] for l in lake_out), 1)}
water = {
    'about': {'說明': 'T20c 河川與水庫（示意）。位置是量的（OpenStreetMap），河寬是示意，水面不表示水位或水質。',
              '來源': SRC,
              '河川': f'OSM waterway=river、有名字的線；同名而且 50 公尺內相連的合成一條，合起來 {RIV_MIN_KM:g} 公里以上才收（不是重要性排名）。線簡化 {RIV_TOL:g} 公尺。c：畫的寬度級（示意）2＝60 公里以上、1＝25–60、0＝其他；km＝合起來的長度；lab＝最長那一段的中點（放名字）。支流、溝渠、排水不收。',
              '水庫與湖': 'OSM natural=water 的面，water 是 reservoir、lake、lagoon（或沒寫 water、但名字有水庫、湖、潭、埤），面積 0.1 平方公里以上；魚塭、池塘、河道的面、港內水面都不收。外框簡化 20 公尺。k：0 水庫 1 湖 2 潟湖 3 OSM 沒寫；a＝平方公里。',
              '座標': 'EPSG:3826 整數公尺；線與環是第一點絕對、之後和前一點的差'},
    'rivers': river_out, 'lakes': lake_out,
}

# ================================================================== 三、公共地標
# 挑選規則（照類別、照名字，不是重要性排名）：
LM_KINDS = ['縣市政府', '大學', '博物館與美術館', '體育場館', '燈塔', '遊客中心', '車站前廣場']
LM_RULES = [
    '縣市政府：amenity=townhall，名字以「縣政府」或「市政府」結尾（區公所、鄉鎮公所、議會不收）。',
    '大學：amenity=university，名字以「國立」開頭或含「市立」，而且含「大學」或「專科學校」；名字含中心、管理處、宿舍、實驗林、農場或英數代號的不收（不是校區）。私立學校不收。',
    '博物館與美術館：tourism=museum，名字含「國立」「市立」「縣立」或「國家」。',
    '體育場館：leisure=stadium，名字含體育場、體育館、棒球場、田徑場或運動場，而且含「市立」「縣立」「鄉立」「鎮立」或「國家」（名字看不出是公立的不收）。',
    '燈塔：man_made=lighthouse，名字含「燈塔」；停用的、只寫「燈塔」或顏色的不收。',
    '遊客中心：名字含「遊客中心」或「遊客服務中心」，而且名字或 operator 含國家公園、國家風景區、國家森林、風景區管理處、林業及自然保育署或林務局；名字含停車場、販賣、賣店、公廁的不收。',
    '車站前廣場：名字以「站前廣場」結尾、十個字以內（只寫「站前廣場」的不收）。',
    '不收：住宅、公司、商店、宗教場所，以及上面七類以外的東西；同名的面與點只留一個（面優先，用面內的一點）。',
]
NAT_OP = re.compile('國家公園|國家風景區|國家森林|風景區管理處|林業及自然保育署|林務局')


def lm_kind(nm, am, tu, le, mm, op):
    if am == 'townhall' and re.search('(縣政府|市政府)$', nm):
        return 0
    if am == 'university' and (nm.startswith('國立') or '市立' in nm) and ('大學' in nm or '專科學校' in nm) \
            and not re.search('中心|管理處|宿舍|實驗林|農場|[A-Za-z0-9]', nm):
        return 1
    if tu == 'museum' and re.search('國立|市立|縣立|國家', nm):
        return 2
    if le == 'stadium' and re.search('體育場|體育館|棒球場|田徑場|運動場', nm) and re.search('市立|縣立|鄉立|鎮立|國家', nm):
        return 3
    if mm == 'lighthouse' and '燈塔' in nm and '停用' not in nm and not re.fullmatch(r'燈塔\s*(\((紅|綠)\))?', nm):
        return 4
    if re.search('遊客中心|遊客服務中心', nm) and (NAT_OP.search(nm) or NAT_OP.search(op)) and not re.search('停車場|販賣|賣店|公廁', nm):
        return 5
    if nm.endswith('站前廣場') and nm != '站前廣場' and len(nm) <= 10:
        return 6
    return None


lm = {}
for src, D in (('poly', mpoly), ('pt', pts)):
    for _, r in D.iterrows():
        nm = r['name'].strip()
        if not nm:
            continue
        k = lm_kind(nm, col(r, 'amenity'), col(r, 'tourism'), col(r, 'leisure'), col(r, 'man_made'), r['tg'].get('operator', ''))
        if k is None:
            continue
        g = r.geometry
        c = g.representative_point() if src == 'poly' else g
        key = nm
        if key in lm and (lm[key]['src'] == 'poly' or src == 'pt'):
            continue
        lm[key] = {'src': src, 'k': k, 'x': int(round(c.x)), 'y': int(round(c.y))}
items = sorted([[nm, v['k'], v['x'], v['y']] for nm, v in lm.items()], key=lambda t: (t[1], t[0]))
cnt = Counter(LM_KINDS[t[1]] for t in items)
log('公共地標', len(items), '個', dict((k, cnt.get(k, 0)) for k in LM_KINDS))
summary['landmarks'] = {'n': len(items), 'byKind': {k: cnt.get(k, 0) for k in LM_KINDS}}
landmarks = {
    'about': {'說明': 'T20c 公共地標（示意記號）。只收 OSM 有名字的公共設施；不是重要性排名，挑選規則照下面寫的。',
              '來源': SRC, '挑選規則': LM_RULES, '座標': 'EPSG:3826 整數公尺'},
    'kinds': LM_KINDS, 'items': items,
}

# ================================================================== 寫檔
sizes = {}
for fn, obj in (('hubs.json', hubs), ('water.json', water), ('landmarks.json', landmarks)):
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
    with open(os.path.join(OUT, fn), 'w', encoding='utf-8') as f:
        f.write(s)
    sizes[fn] = len(s.encode('utf-8'))
log('檔案大小（位元組）', sizes, '合計', sum(sizes.values()))
summary['bytes'] = sizes
print('完成，%.1f 秒' % (time.time() - T0), flush=True)
os.makedirs(os.path.dirname(LOGF), exist_ok=True)
with open(LOGF, 'w', encoding='utf-8') as f:
    f.write('\n'.join(LOG) + '\n')
    f.write(json.dumps(summary, ensure_ascii=False, indent=1) + '\n')
