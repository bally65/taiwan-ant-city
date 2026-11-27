"""T18：OSM 公車路線 → 每個縣市一個 data/bus/<縣市>.json，加一份很小的總覽 data/bus/index.json。

輸入（都在本機，不下載）：
  realestate_lvr/data/osm/taiwan-latest.osm.pbf（Geofabrik 台灣檔，ODbL 1.0，資料日期 2026-11-07，約 313 MB）
    - multilinestrings 圖層裡 other_tags 有 "route"=>"bus" 的關聯（GDAL 把關聯的 way 成員合成一個 MultiLineString；
      關聯的成員清單、站序讀不到，所以站牌和路線的對應只能在頁面上用距離估）
    - points 圖層裡 highway=bus_stop，或 public_transport=platform／stop_position 而且 bus=yes 的點
  realestate_lvr/data/boundary/town_1140318.zip（內政部鄉鎮市區界 1140318 版）
  TW/data/county/<縣市>.json（只拿來知道哪些縣市有地圖檔：本島 19 個；澎湖、金門、連江沒有地圖檔，只進總覽）

「一條路線」：同一個 network＋ref 的關聯合成一條（去程、回程、副線變體常是不同的關聯）；network 沒寫的用
  operator＋ref＋長度最多的縣市（同一家客運在不同縣市可能用同一個編號）；沒有 ref 的用 name＋network＋長度最多的縣市；
  name 也沒有的各自一條。名稱去掉結尾的（往程）（返程）。欄位沒寫時 pandas 給 nan，用 sv() 判斷，不用 `if x:`
  （2026-11-20 驗收找到：舊寫法把 nan 當成有寫，2,067 條被併成 2,020 條）。
縣市檔：
  - 路線在縣市界裡的部分先在 1 公尺格點上對齊，切成「經過的路線組合一樣」的一段段（edges），每段只存一次，
    再用 Douglas-Peucker 簡化（容許值從 TOL 起，檔案超過 TARGET 才加大，最多到 2.5 倍）；
  - 每條路線記：ref、name、operator、network、OSM 裡有幾個關聯、最長一個關聯的長度（公里，整條，不只縣市裡那段）、
    經過的鄉鎮（整條路線和鄉鎮界相交超過 200 公尺的鄉鎮，照路線順序不保證）、在這個縣市裡用到哪幾段；
  - 站牌：名稱表＋索引＋座標（照 x 排序後差分）。
座標：EPSG:3826 整數公尺；線是 [x0, y0, dx1, dy1, ...]（和 build_roads.py 相同）。
用法：nice -n 10 <家目錄>/.local/share/light-skills/venv/bin/python -I build_bus.py
  每次重跑都整份重寫 data/bus/ 與 build_bus_log.txt（結果固定；輸入不變就是同一份）。
  2026-11-20 跑一次：約 4 分鐘（M 系列 Mac、nice 10），峰值記憶體約 1.9 GB；同日修 gkey 後重跑 298 秒、最大常駐 2.08 GB。
輸出（2026-11-20 修 gkey 後這一版，bytes）：全島 2,067 條路線；index.json 3,805；縣市檔 19 個合計 2,629,343（約 2.6 MB），
  最大臺中市 456,940、新北市 366,271、臺北市 343,469，最小雲林縣 26,568；各縣市路線數、段數、頂點、站牌、大小寫在 build_bus_log.txt 與 index.json。
"""
import json, os, re, sys, time
from collections import defaultdict
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely
from shapely.ops import linemerge

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TOWN = f'zip://{ROOT}/data/boundary/town_1140318.zip!TOWN_MOI_1140318.shp'
TW = f'{ROOT}/game_proto/taiwan_3d'
OUT = f'{TW}/data/bus'
TOL, TARGET, MINTOUCH, TOWN_MIN = 15.0, 700_000, 200.0, 200.0
os.makedirs(OUT, exist_ok=True)
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


KV = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')


def tags(s):
    return dict(KV.findall(s)) if isinstance(s, str) else {}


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


# ------------------------------------------------------------------ read routes
ml = pyogrio.read_dataframe(PBF, layer='multilinestrings', columns=['osm_id', 'name', 'other_tags'],
                            where="other_tags LIKE '%\"route\"=>\"bus\"%'")
tg = ml.other_tags.map(tags)
ml = ml[tg.map(lambda d: d.get('route')) == 'bus'].copy()
tg = ml.other_tags.map(tags)
for k in ['ref', 'network', 'operator']:
    ml[k] = tg.map(lambda d, k=k: (d.get(k) or '').strip() or None)
ml = ml[ml.geometry.notna() & ~ml.geometry.is_empty].drop(columns='other_tags').to_crs(3826).reset_index(drop=True)
ml['geometry'] = shapely.set_precision(ml.geometry.values, 1.0)
ml['len_m'] = ml.length
log('route=bus 關聯：', len(ml), f'{time.time()-T0:.1f}s')

# ------------------------------------------------------------------ boundaries
town = gpd.read_file(TOWN)[['COUNTYNAME', 'TOWNNAME', 'geometry']].to_crs(3826)
town['geometry'] = shapely.make_valid(town.geometry.values)
county = town.dissolve('COUNTYNAME')[['geometry']]
county['geometry'] = shapely.make_valid(county.geometry.values)
have_map = sorted(f[:-5] for f in os.listdir(f'{TW}/data/county') if f.endswith('.json'))
log('有地圖檔的縣市：', len(have_map))

# 每個關聯：各縣市裡的長度 → 主要縣市
ctree = shapely.STRtree(county.geometry.values)
ri, ci = ctree.query(ml.geometry.values, predicate='intersects')
clen = shapely.length(shapely.intersection(ml.geometry.values[ri], county.geometry.values[ci]))
cdf = pd.DataFrame({'r': ri, 'c': county.index.values[ci], 'l': clen})
main = cdf.loc[cdf.groupby('r').l.idxmax()].set_index('r').c
ml['main'] = ml.index.map(main)
log('落在所有縣市界外的關聯：', int(ml.main.isna().sum()))


# ------------------------------------------------------------------ group into routes
def sv(x):
    # 欄位沒寫時 iterrows 給的是 nan（bool(nan) 為真），不能用 `if x:` 判斷；只認非空字串。
    return x.strip() if isinstance(x, str) and x.strip() else ''


def gkey(r):
    # network 有寫：同一個 network＋ref 就是同一條（國道客運、公路客運可以跨縣市）。
    # network 沒寫：operator＋ref＋主要縣市（同一家客運在不同縣市可能用同一個編號，例如臺北與高雄都有「紅29」）。
    # ref 沒寫：name＋network＋主要縣市；name 也沒寫的用 osm 編號（自己一條）。
    ref, net, op, nm, mn = sv(r.ref), sv(r.network), sv(r.operator), sv(r['name']), sv(r.main)
    if ref:
        if net:
            return ('ref', net, '', ref, '')
        return ('ref', '', op, ref, mn)
    return ('name', nm or f'osm{r.osm_id}', net, mn)


DIR = re.compile(r'\s*[\(（]\s*(往程|返程|去程|回程|往|返)\s*[\)）]\s*$')


def clean_name(n):
    return DIR.sub('', n).strip() if isinstance(n, str) else n


ml['g'] = [gkey(r) for _, r in ml.iterrows()]
groups = []
for k, sub in ml.groupby('g', sort=False):
    names = list(dict.fromkeys(clean_name(n) for n in sub['name'].dropna().tolist()))
    ops = list(dict.fromkeys(x.strip() for o in sub.operator.dropna().tolist() for x in re.split(r'[;；]', o) if x.strip()))
    nets = [o for o in sub.network.dropna().unique().tolist()]
    groups.append(dict(ref=sub.ref.dropna().iloc[0] if sub.ref.notna().any() else None, names=names, ops=ops, nets=nets,
                       nrel=len(sub), km=round(float(sub.len_m.max()) / 1000, 1),
                       geom=shapely.union_all(sub.geometry.values), ids=sub.osm_id.tolist()))
log('合成路線（network＋ref）：', len(groups), f'{time.time()-T0:.1f}s')

# 經過的鄉鎮（整條路線）
ttree = shapely.STRtree(town.geometry.values)
gge = np.array([g['geom'] for g in groups], dtype=object)
gi, ti = ttree.query(gge, predicate='intersects')
tl = shapely.length(shapely.intersection(gge[gi], town.geometry.values[ti]))
tdf = pd.DataFrame({'g': gi, 't': ti, 'l': tl})
tdf = tdf[tdf.l > TOWN_MIN]
for g_, sub in tdf.groupby('g'):
    sub = sub.sort_values('l', ascending=False)
    groups[g_]['towns'] = [[town.COUNTYNAME.values[t], town.TOWNNAME.values[t]] for t in sub.t]
for g in groups:
    g.setdefault('towns', [])
log('鄉鎮相交完成', f'{time.time()-T0:.1f}s')

# ------------------------------------------------------------------ stops
pt = pyogrio.read_dataframe(PBF, layer='points', columns=['osm_id', 'name', 'highway', 'other_tags'],
                            where="highway = 'bus_stop' OR other_tags LIKE '%\"bus\"=>\"yes\"%'")
pg = pt.other_tags.map(tags)
isbus = (pt.highway == 'bus_stop') | (pg.map(lambda d: d.get('public_transport')).isin(['platform', 'stop_position']) & (pg.map(lambda d: d.get('bus')) == 'yes'))
stops = pt[isbus].drop(columns=['other_tags', 'highway']).to_crs(3826).reset_index(drop=True)
log('站牌點：', len(stops), '有名稱', int(stops.name.notna().sum()), f'{time.time()-T0:.1f}s')
sj = gpd.sjoin(stops, county.reset_index()[['COUNTYNAME', 'geometry']], predicate='within', how='left')
sj = sj[~sj.index.duplicated()]
stops['county'] = sj.COUNTYNAME


# ------------------------------------------------------------------ encode
def enc(line, tol):
    g = line.simplify(tol, preserve_topology=False) if tol > 0 else line
    c = np.rint(np.asarray(g.coords)[:, :2]).astype(np.int64)
    keep = np.ones(len(c), bool)
    keep[1:] = np.any(c[1:] != c[:-1], axis=1)
    c = c[keep]
    if len(c) < 2:
        return None
    d = c.copy()
    d[1:] = c[1:] - c[:-1]
    return d.ravel().tolist()


def county_edges(poly, gidx):
    """gidx 這些路線在 poly 裡的部分 → [(LineString, frozenset(路線在 gidx 裡的位置))]"""
    clipped = shapely.intersection(np.array([groups[i]['geom'] for i in gidx], dtype=object), poly)
    clipped = shapely.set_precision(clipped, 1.0)
    allp = []
    for c in clipped:
        allp += lines_of(c)
    if not allp:
        return [], clipped
    noded = lines_of(shapely.union_all(allp))
    mids = shapely.line_interpolate_point(np.array(noded, dtype=object), 0.5, normalized=True)
    tree = shapely.STRtree(clipped)
    pi, gj = tree.query(mids, predicate='dwithin', distance=1.5)
    sig = defaultdict(set)
    for a, b in zip(pi, gj):
        sig[a].add(b)
    bysig = defaultdict(list)
    for k, seg in enumerate(noded):
        s = frozenset(sig.get(k, ()))
        if s:
            bysig[s].append(seg)
    edges = []
    for s, segs in bysig.items():
        m = linemerge(segs) if len(segs) > 1 else segs[0]
        for l in lines_of(m):
            edges.append((l, s))
    return edges, clipped


summary = {}
t_all = time.time()
for name in county.index:
    t1 = time.time()
    poly = county.loc[name, 'geometry']
    cand = [i for i in range(len(groups)) if groups[i]['geom'].intersects(poly)]
    inlen = shapely.length(shapely.intersection(np.array([groups[i]['geom'] for i in cand], dtype=object), poly)) if cand else []
    gidx = [cand[k] for k in range(len(cand)) if inlen[k] > MINTOUCH]
    nrel = int(sum(groups[i]['nrel'] for i in gidx))
    sc = stops[stops.county == name]
    rec = dict(routes=len(gidx), relations=nrel, stops=int(len(sc)), stopsNamed=int(sc.name.notna().sum()), map=name in have_map)
    if name not in have_map:
        summary[name] = rec
        log(f'{name}：沒有地圖檔，只進總覽', rec)
        continue
    edges, clipped = county_edges(poly, gidx)
    net_km = sum(l.length for l, _ in edges) / 1000
    tol = TOL
    steps = []
    while True:
        paths, keep = [], []
        for k, (l, s) in enumerate(edges):
            e = enc(l, tol)
            if e:
                paths.append(e)
                keep.append(k)
        r_edges = [[] for _ in gidx]
        for new, k in enumerate(keep):
            for j in edges[k][1]:
                r_edges[j].append(new)
        routes, ttab, tix_ = [], [], {}
        for j, gi_ in enumerate(gidx):
            g = groups[gi_]
            tw = []
            for ct in g['towns']:
                k_ = tuple(ct)
                if k_ not in tix_:
                    tix_[k_] = len(ttab)
                    ttab.append(list(ct))
                tw.append(tix_[k_])
            ee = sorted(r_edges[j])
            de = [ee[0]] + [ee[i] - ee[i - 1] for i in range(1, len(ee))] if ee else []
            routes.append([g['ref'] or '', g['names'][0] if g['names'] else '', '、'.join(g['ops']), '、'.join(g['nets']),
                           g['nrel'], g['km'], tw, de])
        so = sc.assign(x=np.rint(sc.geometry.x).astype(int), y=np.rint(sc.geometry.y).astype(int)).sort_values(['x', 'y'])
        nm = so.name.fillna('').tolist()
        table = sorted(set(nm))
        tix = {n: i for i, n in enumerate(table)}
        xy = np.c_[so.x.values, so.y.values].astype(np.int64)
        dxy = xy.copy()
        dxy[1:] = xy[1:] - xy[:-1]
        about = {
            '說明': f'{name}的公車路線（OpenStreetMap 志願者畫的 route=bus 關聯），不是官方路線表，不含班次與人次；各縣市完整度差很多。',
            '來源': 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07',
            '一條路線': '同一個 network＋ref 的關聯合成一條；network 沒寫的用 operator＋ref＋主要縣市；沒有 ref 的用 name＋network＋主要縣市；name 也沒有的各自一條；名稱去掉結尾的（往程）（返程）',
            '路線數': len(gidx), '關聯數': nrel, '門檻': f'路線在縣市界裡超過 {MINTOUCH:g} 公尺才算這個縣市的',
            '處理': f'EPSG:3826、1 公尺格點對齊；切成經過的路線組合一樣的段，每段只存一次；Douglas-Peucker 簡化容許值 {tol:g} 公尺',
            '段數': len(paths), '路網公里_合併後': round(net_km, 1),
            'routes 欄位': ['ref', 'name（第一個關聯的）', 'operator', 'network', 'OSM 關聯數', '最長一個關聯的公里數（整條）', '經過的鄉鎮：towns 表的位置（整條路線與鄉鎮界相交超過 200 公尺；照相交長度由長到短）', '在這個縣市裡用到的段：edges 的位置由小到大排、存成差分（第一個是位置，之後是和前一個的差）'],
            'stops 欄位': 'names 是名稱表，ni 是每個站牌的名稱位置，xy 是照 x 排序後的差分座標；站牌和路線的對應 OSM 檔讀不出來（GDAL 不輸出關聯成員）',
            '調整紀錄': steps or ['沒有調整'],
        }
        doc = {'about': about, 'crs': 'EPSG:3826', 'county': name, 'edges': paths, 'routes': routes, 'towns': ttab,
               'stops': {'names': table, 'ni': [tix[n] for n in nm], 'xy': dxy.ravel().tolist()}}
        s = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
        size = len(s.encode('utf-8'))
        if size <= TARGET or tol >= TOL * 2.5 - 1e-9:
            if size > TARGET:
                steps.append(f'容許值到 {tol:g} 公尺仍有 {size} bytes，超過目標 {TARGET}，照樣寫出')
                doc['about']['調整紀錄'] = steps
                s = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
                size = len(s.encode('utf-8'))
            break
        nt = min(TOL * 2.5, tol * 1.5)
        steps.append(f'{size} bytes 超過目標 {TARGET}：簡化容許值 {tol:g} → {nt:g} 公尺')
        tol = nt
    with open(f'{OUT}/{name}.json', 'w', encoding='utf-8') as f:
        f.write(s)
    nv = sum(len(p) // 2 for p in paths)
    rec.update(edges=len(paths), vertices=nv, netKm=round(net_km, 1), tol=tol, bytes=size)
    summary[name] = rec
    log(f'{name}：路線 {len(gidx)}（關聯 {nrel}）、段 {len(paths)}、頂點 {nv}、路網 {net_km:.0f} 公里、站牌 {len(sc)}、容許值 {tol:g}、{size} bytes、{time.time()-t1:.1f}s', steps or '')

idx = {
    'about': {
        '說明': '公車路線總覽：每個縣市 OSM 裡有幾條路線。只給圖例用，全島不畫線。',
        '來源': 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07',
        '一條路線': '同一個 network＋ref 的關聯合成一條（network 沒寫的用 operator＋ref＋主要縣市；沒有 ref 的用 name＋network＋主要縣市）；路線在縣市界裡超過 200 公尺才算這個縣市的；跨縣市的路線每個縣市都算',
        '全島': {'關聯': len(ml), '路線': len(groups), '站牌': int(len(stops))},
        'map': '這個縣市有沒有地圖檔（沒有地圖檔的縣市不畫線）',
    },
    'counties': summary,
}
with open(f'{OUT}/index.json', 'w', encoding='utf-8') as f:
    json.dump(idx, f, ensure_ascii=False, separators=(',', ':'))
log('index.json：', os.path.getsize(f'{OUT}/index.json'), 'bytes；全部', f'{time.time()-T0:.1f}s')
with open(f'{TW}/build_bus_log.txt', 'w', encoding='utf-8') as f:
    f.write('\n'.join(LOG) + '\n')
