"""T20b：鐵路、高鐵、捷運立體的小樣資料 → data/rail3d.json。

小樣範圍（只有這些，不是全島）：
  高鐵：臺北（南港）到臺中站這一段
  臺鐵：臺北市與新北市境內的路線、宜蘭線全線（八堵—蘇澳）
  捷運：臺北捷運文湖線、淡水信義線

做法照 T16 國道立體（build_freeway3d.py）的先例，但中心線直接用 OSM 的軌道（頁面原本的鐵道線是國土測繪中心的，點很疏）：
  1. 本機 OSM 的 railway=rail／subway（排除 service＝yard、siding、crossover、spur，排除施工中、廢線）；
     依名稱與營運者挑出上面三種系統的路線；並排的兩條軌道（相距 18 公尺內、重疊七成以上）只留一條當中心線。
  2. 沿中心線每 10 公尺取一點，型態照 OSM：tunnel（yes、covered、avalanche_protector）或 layer<0 或 location=underground → 地下／隧道；
     bridge（yes、viaduct）→ 高架／橋；其他 → 一般路段。
  3. 軌道面高程（推算）：
     一般路段：中心點 DSM 先 90 公尺中位數去尖點、再 300 公尺平均。
     橋（1 公里內）：兩端之間直線內插；長的高架：中心點 DSM 先 150 公尺中位數再 600 公尺平均（DSM 含地表物，高架的橋面多半在裡面）。
     所有橋：不低於「橋下地面＋最小淨空」，也不高於「橋下地面＋最大高度」；橋下地面＝左右 0–80 公尺斷面上 DSM 的最低值再 100 公尺中位數（避開兩旁的房子）。
     地下與隧道：兩端洞口之間直線內插（頁面不畫，只畫洞口）。
     坡度：先量（平滑後、限坡前）超過系統上限的段數與最大值，再前後來回掃到不超過上限（橋仍守最小淨空）。
  4. 車站：國土測繪中心的公共車站點（lines.json，排除調車場），離同系統小樣中心線 120 公尺內的才畫；月臺長度、寬度是示意。
  5. 平面的線：頁面原本的鐵道線（lines.json）在小樣中心線旁邊的部分要藏起來，這裡算好每條線「剩下來要畫的那幾截」。

輸入（都是本機既有檔，不下載）：
  data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，2026-11-07）
  data/terrain/dsm_taiwan/extracted/DSM_tawiwan_V2025.tif（內政部 20 公尺 DSM，含地表物）
  game_proto/taiwan_3d/data/lines.json（頁面的鐵道線與車站）、counties.json（臺北市、新北市的界）
座標：EPSG:3826 整數公尺；高程整數分米。
用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_rail3d.py
"""
import json, math, os, re, struct, sys, time
from collections import defaultdict, Counter
import numpy as np, pyogrio, shapely
from shapely.geometry import LineString, Point, Polygon, MultiPolygon
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TIF = f'{ROOT}/data/terrain/dsm_taiwan/extracted/DSM_tawiwan_V2025.tif'
OUT = f'{ROOT}/game_proto/taiwan_3d/data'
LOGF = f'{ROOT}/game_proto/theory_layer/reports/T20b_shots/build_log.txt'
STEP = 10.0
OUT_MAX = 80.0          # 輸出點最大間距（直線）
SMOOTH_MED, SMOOTH_WIN = 90.0, 300.0
LONG_BRIDGE = 1000.0
DEDUP_M, DEDUP_SHARE = 18.0, 0.7
# 系統：坡度上限【判斷】、最小淨空與最大高度【判斷】、月臺長度（示意）、軌道寬（每個方向一條，兩條並排＋側邊；示意）
SYS = {
    'hsr': {'name': '高鐵', 'grade': 0.035, 'clear': 8.0, 'hmax': 45.0, 'plat': 300, 'w': 13.0},
    'tra': {'name': '臺鐵', 'grade': 0.025, 'clear': 5.0, 'hmax': 35.0, 'plat': 220, 'w': 11.0},
    'mrt': {'name': '捷運', 'grade': 0.06, 'clear': 6.0, 'hmax': 35.0, 'plat': 130, 'w': 9.0},
}
MRT_PLAT = {'文湖線': 85, '淡水信義線': 140}
TCODE = {'ground': 0, 'bridge': 1, 'tunnel': 2}
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(f'[{time.time()-T0:5.1f}s]', s, flush=True)


def tags(s):
    return dict(re.findall(r'"([^"]+)"=>"([^"]*)"', s)) if isinstance(s, str) else {}


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == 'LineString':
        return [g]
    return [q for p in getattr(g, 'geoms', []) for q in lines_of(p)]


def bearing(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


# ------------------------------------------------------------------ 範圍
cj = json.load(open(f'{OUT}/counties.json'))


def county_poly(name):
    c = [q for q in cj['counties'] if q['name'] == name][0]
    ps = [Polygon(p[0], p[1:]) for p in c['polygons']]
    return unary_union(ps).buffer(0)


TPNT = unary_union([county_poly('臺北市'), county_poly('新北市')]).buffer(30)   # 30 公尺：簡化過的界（200 公尺簡化）兩側的軌道不要被切掉一點點
lines = json.load(open(f'{OUT}/lines.json'))
hsr_tc = [s for s in lines['stations'] if s['sys'] == 'HSR' and '臺中' in s['name']][0]
HSR_YMIN = hsr_tc['y'] - 400   # 臺中站南端再過去一點
log('範圍：臺北市＋新北市（界外擴 30 公尺）；高鐵 y ≥', HSR_YMIN, '（高鐵臺中站', hsr_tc['x'], hsr_tc['y'], '）')

# ------------------------------------------------------------------ OSM
raw = pyogrio.read_dataframe(PBF, layer='lines', columns=['osm_id', 'name', 'railway', 'other_tags'], where="railway IN ('rail','subway')")
raw = raw.to_crs(3826)
raw['T'] = raw.other_tags.map(tags)
raw['name'] = raw['name'].fillna('')
log('OSM railway=rail／subway', len(raw), '條')


def g(r, k):
    return r['T'].get(k, '')


def excluded(r):
    T = r['T']
    if T.get('service'):
        return 'service'
    if any(k in T for k in ('construction', 'proposed', 'disused', 'abandoned')) or T.get('usage') in ('test', 'industrial', 'military'):
        return 'construction/usage'
    if re.search('側線|測試|袋狀軌|袋形軌|尾軌|機廠|基地|調車|貨場|東延段', r['name']):
        return 'name'
    return None


raw['excl'] = [excluded(r) for _, r in raw.iterrows()]
log('排除', dict(Counter(x for x in raw['excl'] if x)))
cand = raw[raw.excl.isna()].copy()
op = cand['T'].map(lambda t: t.get('operator', ''))
nm = cand['name']
is_hsr = (cand.railway == 'rail') & (nm.str.contains('高速鐵路') | op.str.contains('高速鐵路') | (cand['T'].map(lambda t: t.get('highspeed')) == 'yes'))
is_tra = (cand.railway == 'rail') & ~is_hsr & (cand['T'].map(lambda t: t.get('gauge')) == '1067') & ~nm.str.contains('捷運|輕軌')
is_wh = (cand.railway == 'subway') & nm.str.contains('文湖線')
is_ts = (cand.railway == 'subway') & nm.str.contains('淡水信義線') & ~nm.str.contains('新北投')

groups = {}
# 高鐵：臺中站以北
hs = cand[is_hsr].copy()
hs['geometry'] = hs.geometry.clip_by_rect(0, HSR_YMIN, 1e7, 1e8)
groups[('hsr', '高鐵')] = hs[~hs.geometry.is_empty]
# 臺鐵：臺北市與新北市境內＋宜蘭線
tr = cand[is_tra].copy()
yl = tr[tr.name.str.contains('宜蘭線')]
tin = tr[~tr.name.str.contains('宜蘭線')].copy()
tin['geometry'] = tin.geometry.intersection(TPNT)
tin = tin[~tin.geometry.is_empty]
groups[('tra', '臺鐵')] = tin._append(yl) if hasattr(tin, '_append') else __import__('pandas').concat([tin, yl])
groups[('mrt', '文湖線')] = cand[is_wh]
groups[('mrt', '淡水信義線')] = cand[is_ts]
for k, d in groups.items():
    log('選到', k, len(d), '條 way', round(float(d.geometry.length.sum()) / 1000, 1), 'km；名稱', dict(Counter(d.name).most_common(6)))

# ------------------------------------------------------------------ DSM
def open_dsm():
    with open(TIF, 'rb') as f:
        h = f.read(8)
        f.seek(struct.unpack('<I', h[4:8])[0])
        n = struct.unpack('<H', f.read(2))[0]
        tg = {}
        for _ in range(n):
            t, ty, c, v = struct.unpack('<HHII', f.read(12))
            tg[t] = (ty, c, v)
        W, H = tg[256][2], tg[257][2]
        if tg[258][2] != 32 or tg[259][2] != 1 or tg[339][2] != 3 or tg[278][2] != 1:
            raise SystemExit('DSM 格式和 T16 用的不同')
        f.seek(tg[42113][2])
        nod = float(f.read(tg[42113][1]).decode('latin1').strip('\x00'))
    tfw = [float(x) for x in open(TIF[:-4] + '.tfw').read().split()]
    return np.memmap(TIF, dtype='<f4', mode='r', offset=8, shape=(H, W)), tfw[4], tfw[5], tfw[0], nod


DSM, DOX, DOY, DCELL, DNOD = open_dsm()


def dsm_at(x, y):
    """和 build_freeway3d.py 補修版相同：PixelIsPoint，雙線性內插，略過 nodata"""
    gx = (np.asarray(x) - DOX) / DCELL
    gy = (DOY - np.asarray(y)) / DCELL
    c0, r0 = np.floor(gx).astype(int), np.floor(gy).astype(int)
    fx, fy = gx - c0, gy - r0
    s, w = np.zeros(len(gx)), np.zeros(len(gx))
    for j in (0, 1):
        for i in (0, 1):
            v = DSM[np.clip(r0 + j, 0, DSM.shape[0] - 1), np.clip(c0 + i, 0, DSM.shape[1] - 1)].astype(float)
            ww = (fx if i else 1 - fx) * (fy if j else 1 - fy)
            ok = v > DNOD + 1
            s += np.where(ok, v * ww, 0)
            w += np.where(ok, ww, 0)
    return np.where(w > 1e-9, s / np.maximum(w, 1e-9), np.nan)


def run_mean(v, win, ds=STEP):
    k = max(1, int(round(win / ds)) // 2)
    ok = ~np.isnan(v)
    a = np.where(ok, v, 0.0)
    c1 = np.concatenate([[0], np.cumsum(a)])
    c2 = np.concatenate([[0], np.cumsum(ok)])
    n = len(v)
    lo = np.clip(np.arange(n) - k, 0, n)
    hi = np.clip(np.arange(n) + k + 1, 0, n)
    cnt = c2[hi] - c2[lo]
    return np.where(cnt > 0, (c1[hi] - c1[lo]) / np.maximum(cnt, 1), np.nan)


def run_median(v, win, ds=STEP):
    k = max(1, int(round(win / ds)) // 2)
    n = len(v)
    out = np.full(n, np.nan)
    for i in range(n):
        w = v[max(0, i - k):i + k + 1]
        w = w[~np.isnan(w)]
        if len(w):
            out[i] = np.median(w)
    return out


def fill_lin(s, v):
    ok = ~np.isnan(v)
    if not ok.any():
        return np.zeros_like(v)
    return np.interp(s, s[ok], v[ok])


def runs_of(arr):
    out, i, n = [], 0, len(arr)
    while i < n:
        j = i
        while j + 1 < n and arr[j + 1] == arr[i]:
            j += 1
        out.append((arr[i], i, j))
        i = j + 1
    return out


def densify(coords, step=STEP):
    P = np.asarray(coords, float)
    out = [P[0]]
    for i in range(len(P) - 1):
        d = np.hypot(*(P[i + 1] - P[i]))
        n = max(1, int(math.ceil(d / step)))
        for j in range(1, n + 1):
            out.append(P[i] + (P[i + 1] - P[i]) * j / n)
    return np.asarray(out)


def kind_of(T):
    tu = T.get('tunnel', '')
    if tu in ('yes', 'covered', 'avalanche_protector') or T.get('location') == 'underground':
        return 'tunnel'
    try:
        if int(T.get('layer', '0')) < 0 and tu != 'building_passage':
            return 'tunnel'
    except ValueError:
        pass
    if T.get('bridge', '') in ('yes', 'viaduct'):
        return 'bridge'
    return 'ground'


# ------------------------------------------------------------------ 每一組：併線、去並排、取樣、高程
chains_out, stats_sys = [], defaultdict(lambda: defaultdict(float))
grade_pre, grade_post = defaultdict(list), defaultdict(list)
all_center = defaultdict(list)       # 系統 → 中心線（給車站與平面線用）
tag_count = defaultdict(Counter)
for (sk, line), df in groups.items():
    S = SYS[sk]
    segs, attr = [], []
    for _, r in df.iterrows():
        k = kind_of(r['T'])
        tag_count[sk][k] += 1
        if k == 'ground' and r['T'].get('layer', '') not in ('', '0'):
            tag_count[sk]['layer>0 沒標橋（當一般路段）'] += 1
        for ln in lines_of(r.geometry):
            cc = list(ln.coords)
            for i in range(len(cc) - 1):
                if cc[i] != cc[i + 1]:
                    segs.append(LineString([cc[i], cc[i + 1]]))
                    attr.append((k, r['T'].get('name', r['name']) or r['name'], str(r['osm_id'])))
    tree = STRtree(segs)
    merged = sorted(lines_of(linemerge(segs)), key=lambda c: -c.length)
    kept = []
    dropped_km = 0.0
    for c in merged:
        if c.length < 60:
            dropped_km += c.length
            continue
        if kept:
            d = densify(list(c.coords), 20)
            kt = STRtree(kept)
            near = 0
            for p in d:
                q = Point(p)
                if len(kt.query(q, predicate='dwithin', distance=DEDUP_M)):
                    near += 1
            if near / len(d) >= DEDUP_SHARE:
                dropped_km += c.length
                continue
        kept.append(c)
    log(sk, line, '併成', len(merged), '條，留', len(kept), '條中心線', round(sum(c.length for c in kept) / 1000, 1), 'km；並排或太短而略去', round(dropped_km / 1000, 1), 'km')
    for c in kept:
        P = densify(list(c.coords))
        n = len(P)
        if n < 3:
            continue
        sd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        kind = np.array(['ground'] * n, dtype=object)
        sname = np.array([''] * n, dtype=object)
        for i in range(n):
            q = Point(P[i])
            best, bk = None, None
            for j in tree.query(q, predicate='dwithin', distance=2.0):
                dd = segs[j].distance(q)
                if best is None or dd < best:
                    best, bk = dd, j
            if bk is not None:
                kind[i] = attr[bk][0]
                sname[i] = attr[bk][1]
        brg = np.array([bearing(P[max(0, i - 1)], P[min(n - 1, i + 1)]) for i in range(n)])
        th = np.radians(brg)
        nx_, ny_ = np.cos(th), -np.sin(th)
        gc = dsm_at(P[:, 0], P[:, 1])
        sect = [gc]
        for off in (12, 25, 40, 60, 80):
            for sg in (1, -1):
                sect.append(dsm_at(P[:, 0] + sg * off * nx_, P[:, 1] + sg * off * ny_))
        glow = run_median(np.nanmin(np.vstack(sect), axis=0), 100)      # 橋下地面：斷面最低（避開兩旁的房子），再 100 公尺中位數
        gc = np.where(np.isnan(gc), glow, gc)
        ground = kind == 'ground'
        tun = kind == 'tunnel'
        # 錨點：一般路段（平滑後的 DSM），以及「橋直接接隧道」那一個洞口（洞口在山壁上：取洞口外 0–30 公尺中心 DSM 的最低值）
        sm = run_mean(run_median(np.where(ground, gc, np.nan), SMOOTH_MED), SMOOTH_WIN)
        anc = np.where(ground, sm, np.nan)
        for i in range(n):
            if tun[i]:
                continue
            if (i > 0 and tun[i - 1]) or (i < n - 1 and tun[i + 1]):
                if not ground[i]:
                    step_out = 1 if (i > 0 and tun[i - 1]) else -1
                    js = [i + step_out * m for m in range(4) if 0 <= i + step_out * m < n and not tun[i + step_out * m]]
                    anc[i] = np.nanmin(gc[js])
        e = fill_lin(sd, anc)          # 短橋：兩端直線內插（隧道裡面之後再補）
        LB = np.full(n, -np.inf)
        UB = np.full(n, np.inf)
        for k, i0, i1 in runs_of(list(kind)):
            if k == 'bridge':
                if sd[i1] - sd[i0] > LONG_BRIDGE:
                    # 長的高架：只用這座橋自己的中心 DSM（不混進旁邊的山）
                    seg = gc[i0:i1 + 1]
                    e[i0:i1 + 1] = run_mean(run_median(seg, 150), 600)
                LB[i0:i1 + 1] = glow[i0:i1 + 1] + S['clear']
                UB[i0:i1 + 1] = glow[i0:i1 + 1] + S['hmax']
        e = np.minimum(np.maximum(e, LB), np.maximum(UB, LB))
        ds = np.diff(sd)
        G = S['grade']
        k5 = 5
        def g50(v):
            return np.abs(v[k5:] - v[:-k5]) / np.maximum(sd[k5:] - sd[:-k5], 1e-6) if len(v) > k5 else np.zeros(0)
        nt = ~tun
        m5 = nt[k5:] & nt[:-k5]
        grade_pre[sk].append(g50(e)[m5])
        e0 = e.copy()
        # 坡度：每一段「兩個隧道之間」各自前後來回掃（隧道不往外傳，免得山頂的洞口把整座橋抬起來）；下限本身先守坡度
        for k, i0, i1 in runs_of(list(nt)):
            if not k:
                continue
            sl = slice(i0, i1 + 1)
            lb, ee, dd = LB[sl].copy(), e[sl].copy(), ds[i0:i1]
            m = len(ee)
            for i in range(1, m):
                lb[i] = max(lb[i], lb[i - 1] - G * dd[i - 1])
            for i in range(m - 2, -1, -1):
                lb[i] = max(lb[i], lb[i + 1] - G * dd[i])
            ee = np.maximum(ee, lb)
            for it in range(300):
                prev = ee.copy()
                for i in range(1, m):
                    lim = G * dd[i - 1]
                    ee[i] = min(max(ee[i], ee[i - 1] - lim), ee[i - 1] + lim)
                for i in range(m - 2, -1, -1):
                    lim = G * dd[i]
                    ee[i] = min(max(ee[i], ee[i + 1] - lim), ee[i + 1] + lim)
                ee = np.maximum(ee, lb)
                if np.nanmax(np.abs(ee - prev)) < 0.005:
                    break
            e[sl] = ee
        # 隧道裡面：兩端洞口（掃完之後）之間直線內插；鏈的頭尾就在隧道裡的，照最近的洞口
        e = fill_lin(sd, np.where(tun, np.nan, e))
        pressed = (np.abs(e - e0) > 0.5) & nt
        tg = g50(e)
        mt5 = tun[k5:] & tun[:-k5]
        if mt5.any():
            stats_sys[sk]['tunnelGradeMaxPct'] = max(stats_sys[sk]['tunnelGradeMaxPct'], float(tg[mt5].max()) * 100)
        grade_post[sk].append(g50(e)[m5])
        h = np.where(kind == 'bridge', e - glow, np.where(kind == 'tunnel', np.minimum(0, e - gc), 0))
        st = stats_sys[sk]
        mk = lambda mask: float(np.sum(ds[mask[:-1] & mask[1:]])) / 1000
        for k in TCODE:
            st[k + 'Km'] += mk(kind == k)
        st['pressedKm'] += mk(pressed)
        st['lenKm'] += float(sd[-1]) / 1000
        all_center[sk].append((line, P))
        chains_out.append({'sys': sk, 'line': line, 'P': P, 'sd': sd, 'e': e, 'h': h, 't': kind, 'gc': gc, 'glow': glow, 'name': sname, 'brg': brg})
log('取樣完成；OSM 型態計數（way）', {k: dict(v) for k, v in tag_count.items()})

# ------------------------------------------------------------------ 坡度統計
grade = {}
for sk in SYS:
    if not grade_pre[sk]:
        continue
    a, b = np.concatenate(grade_pre[sk]), np.concatenate(grade_post[sk])
    G = SYS[sk]['grade']
    grade[sk] = {'limitPct': G * 100, 'segments50m': int(len(a)),
                 'before': {'overLimit': int(np.sum(a > G + 1e-9)), 'overShare': round(float(np.mean(a > G + 1e-9)), 4), 'maxPct': round(float(a.max()) * 100, 2), 'p99Pct': round(float(np.percentile(a, 99)) * 100, 2)},
                 'after': {'overLimit': int(np.sum(b > G + 1e-6)), 'maxPct': round(float(b.max()) * 100, 2), 'p99Pct': round(float(np.percentile(b, 99)) * 100, 2)},
                 'pressedKm': round(stats_sys[sk]['pressedKm'], 2)}
    log('坡度', sk, grade[sk])

# ------------------------------------------------------------------ 洞口與橋
portals, bridges = [], []
for ci, C in enumerate(chains_out):
    t = C['t']
    for k, i0, i1 in runs_of(list(t)):
        L = float(C['sd'][i1] - C['sd'][i0])
        nmz = [x for x in C['name'][i0:i1 + 1] if x]
        nm = Counter(nmz).most_common(1)[0][0] if nmz else ''
        if k == 'tunnel':
            for idx, out_idx in ((i0, i0 - 1), (i1, i1 + 1)):
                if 0 <= out_idx < len(t):
                    x, y = C['P'][out_idx]
                    portals.append({'sys': C['sys'], 'line': C['line'], 'x': int(round(x)), 'y': int(round(y)), 'eM': round(float(C['e'][out_idx]), 1),
                                    'dsmM': round(float(C['gc'][out_idx]), 1), 'tunnelM': round(L), 'name': nm})
        elif k == 'bridge':
            seg = slice(i0, i1 + 1)
            bridges.append({'sys': C['sys'], 'line': C['line'], 'm': round(L), 'maxClearM': round(float(np.max(C['e'][seg] - C['glow'][seg])), 1),
                            'minClearM': round(float(np.min(C['e'][seg] - C['glow'][seg])), 1), 'name': nm,
                            'x': int(round(C['P'][(i0 + i1) // 2][0])), 'y': int(round(C['P'][(i0 + i1) // 2][1]))})
bridges.sort(key=lambda r: -r['m'])
pd_ = [p['eM'] - p['dsmM'] for p in portals]
log('洞口', len(portals), '個；洞口軌道面減 DSM：最小', round(min(pd_), 1) if pd_ else None, '最大', round(max(pd_), 1) if pd_ else None)
for b in bridges[:8]:
    log('橋', b)

# ------------------------------------------------------------------ 輸出點
def pick_points(C):
    P, e, t, sd = C['P'], C['e'], C['t'], C['sd']
    n = len(P)
    keep = [0]
    i = 0
    while i < n - 1:
        j = i + 1
        best = j
        while j < n:
            if t[j] != t[i] and j > i + 1:
                break
            L = sd[j] - sd[i]
            if L > OUT_MAX:
                break
            v = P[j] - P[i]
            vn = v / max(1e-9, np.hypot(*v))
            ok = True
            for q in range(i + 1, j):
                w = P[q] - P[i]
                lat = abs(w[0] * vn[1] - w[1] * vn[0])
                f = (sd[q] - sd[i]) / max(L, 1e-9)
                if lat > 1.5 or abs(e[i] + (e[j] - e[i]) * f - e[q]) > 0.3:
                    ok = False
                    break
            if not ok:
                break
            best = j
            if t[j] != t[i]:
                break
            j += 1
        keep.append(best)
        i = best
    if keep[-1] != n - 1:
        keep.append(n - 1)
    return keep


SYSK = {'hsr': 0, 'tra': 1, 'mrt': 2}
out_ch = []
npts = 0
for C in chains_out:
    idx = pick_points(C)
    xy, last = [], None
    for q in idx:
        x, y = int(round(C['P'][q, 0])), int(round(C['P'][q, 1]))
        xy += [x, y] if last is None else [x - last[0], y - last[1]]
        last = (x, y)
    npts += len(idx)
    out_ch.append({'s': SYSK[C['sys']], 'ln': C['line'], 'xy': xy, 'e': [int(round(C['e'][q] * 10)) for q in idx],
                   't': [TCODE[C['t'][q]] for q in idx]})
log('輸出', len(out_ch), '條中心線、', npts, '點')

# ------------------------------------------------------------------ 車站
stations = []
cl_lines = {sk: [(ln, LineString(P)) for ln, P in v] for sk, v in all_center.items()}
SYS_OF = {'HSR': 'hsr', 'TRA': 'tra', 'MRT': 'mrt'}
seen = set()
for s in lines['stations']:
    sk = SYS_OF.get(s['sys'])
    if not sk or sk not in cl_lines or re.search('調車|貨場|基地', s['name']):
        continue
    if s['sys'] == 'MRT' and s['operator'] != '臺北捷運':
        continue
    q = Point(s['x'], s['y'])
    best = None
    for ci, C in enumerate(chains_out):
        if C['sys'] != sk:
            continue
        L = LineString(C['P'])
        d = L.distance(q)
        if d <= 120 and (best is None or d < best[0]):
            best = (d, ci, L.project(q))
    if not best:
        continue
    d, ci, sp = best
    C = chains_out[ci]
    i = int(np.clip(np.searchsorted(C['sd'], sp), 0, len(C['sd']) - 1))
    key = (s['name'], sk)
    if key in seen:
        continue
    seen.add(key)
    plat = MRT_PLAT.get(C['line'], SYS[sk]['plat']) if sk == 'mrt' else SYS[sk]['plat']
    stations.append({'n': s['name'], 's': SYSK[sk], 'x': int(round(C['P'][i, 0])), 'y': int(round(C['P'][i, 1])), 'b': int(round(C['brg'][i])) % 180,
                     'e': int(round(C['e'][i] * 10)), 'u': 1 if C['t'][i] == 'tunnel' else 0, 'L': plat, 'offM': round(d, 1)})
log('車站', len(stations), '個；', dict(Counter((x['s'], x['u']) for x in stations)), '（系統 0 高鐵 1 臺鐵 2 捷運；u＝地下）')

# ------------------------------------------------------------------ 平面的線要藏的部分
HIDE_M = {'hsr': 70.0, 'tra': 45.0, 'mrt': 45.0}
flat = {}
flat_stat = defaultdict(lambda: [0.0, 0.0])
center_trees = {}
for sk, v in all_center.items():
    center_trees[sk] = [(ln, LineString(P)) for ln, P in v]
for sk_key, L in (('tra', lines['tra']), ('hsr', lines['hsr']), ('mrt', lines['mrt'])):
    if sk_key not in center_trees:
        continue
    for li, l in enumerate(L):
        if sk_key == 'mrt' and not ('文湖線' in l['name'] or '淡水信義線' in l['name']):
            continue
        cls = [g_ for ln, g_ in center_trees[sk_key] if sk_key != 'mrt' or ln in l['name']]
        if not cls:
            continue
        ct = STRtree(cls)
        for pi, p in enumerate(l['paths']):
            if len(p) < 2:
                continue
            D = densify(p, 20)
            cov = np.array([len(ct.query(Point(q), predicate='dwithin', distance=HIDE_M[sk_key])) > 0 for q in D])
            seglen = np.hypot(*np.diff(D, axis=0).T)
            flat_stat[sk_key][1] += float(seglen.sum())
            flat_stat[sk_key][0] += float(seglen[cov[:-1] & cov[1:]].sum())
            if not cov.any():
                continue
            pieces = []
            for k, i0, i1 in runs_of(list(cov)):
                if k:
                    continue
                a, b = max(0, i0 - 1), min(len(D) - 1, i1 + 1)   # 接到被藏的那一點，平面線和立體的頭尾接得上
                piece = D[a:b + 1]
                if len(piece) >= 2:
                    # 只留原本的頂點與兩端（平面線本來就是疏的）
                    keepi = [0] + [m for m in range(1, len(piece) - 1) if any(np.allclose(piece[m], pp) for pp in p)] + [len(piece) - 1]
                    pieces.append([[int(round(piece[m][0])), int(round(piece[m][1]))] for m in keepi])
            flat[f'{sk_key}|{li}|{pi}'] = pieces
for sk, (c, tot) in flat_stat.items():
    log('平面線', sk, '在小樣中心線旁（藏起來）', round(c / 1000, 1), 'km／這些線共', round(tot / 1000, 1), 'km')

# 小樣範圍內但沒有立體中心線的平面線（＝ OSM 沒挑到，平面照舊畫）：臺鐵臺北市、新北市境內
gap = 0.0
ct = STRtree([g_ for _, g_ in center_trees['tra']])
for l in lines['tra']:
    for p in l['paths']:
        if len(p) < 2:
            continue
        ls = LineString(p).intersection(TPNT.buffer(-200))
        for part in lines_of(ls):
            D = densify(list(part.coords), 20)
            cov = np.array([len(ct.query(Point(q), predicate='dwithin', distance=HIDE_M['tra'])) > 0 for q in D])
            seglen = np.hypot(*np.diff(D, axis=0).T)
            gap += float(seglen[~(cov[:-1] & cov[1:])].sum())
log('臺北市、新北市境內（界內 200 公尺）平面臺鐵線沒有立體對上的', round(gap / 1000, 2), 'km（照舊畫平面）')

# ------------------------------------------------------------------ 寫出
st_out = {sk: {k: round(v, 2) for k, v in d.items()} for sk, d in stats_sys.items()}
doc = {
    'what': '鐵路、高鐵、捷運立體（T20b 小樣）：高鐵臺北—臺中、臺鐵臺北市與新北市境內＋宜蘭線、臺北捷運文湖線與淡水信義線',
    'source': 'OpenStreetMap（Geofabrik taiwan-latest，2026-11-07，ODbL）的 railway=rail／subway 與 bridge、tunnel、layer 標籤；地形＝內政部 20 公尺 DSM（2025，含地表物）；車站點＝國土測繪中心（lines.json，頁面原本的那一份）',
    'crs': 'EPSG:3826',
    'units': {'xy': '公尺，第一點絕對座標、之後是和前一點的差', 'e': '軌道面高程（推算），分米', 't': '型態 0 一般 1 橋或高架（OSM 標的）2 地下或隧道（OSM 標的；頁面不畫軌道）', 's': '系統 0 高鐵 1 臺鐵 2 捷運',
              'stations': 'n 名稱、s 系統、x y 位置（投到中心線上）、b 軌道方向（度，0–180）、e 軌道面高程（分米）、u 1＝地下站、L 月臺長度（公尺，示意）、offM 車站點離中心線幾公尺',
              'flat': '頁面原本的鐵道線（lines.json）：鍵＝系統|線的序號|路徑的序號，值＝藏掉小樣那一段後剩下要畫的幾截（座標）'},
    'rules': [
        'OSM railway=rail／subway，排除 service（yard、siding、crossover、spur）、施工中、計畫中、廢線、測試線與名稱是側線、機廠、袋狀軌的；高鐵＝名稱或營運者含「高速鐵路」或 highspeed=yes，臺鐵＝軌距 1067，捷運＝名稱含「文湖線」「淡水信義線」',
        f'並排的軌道：相連的 way 先併成長線，長的先留；一條線有 {DEDUP_SHARE*100:.0f}% 以上的點離已留的線 {DEDUP_M:.0f} 公尺內就略去（中心線一條代表上下行）',
        '型態：tunnel＝yes、covered、avalanche_protector，或 layer＜0，或 location=underground → 地下或隧道；bridge＝yes、viaduct → 橋或高架；其他是一般路段（layer＞0 但沒標橋的也算一般路段）',
        f'一般路段的軌道面：中心點 DSM 先 {SMOOTH_MED:.0f} 公尺中位數、再 {SMOOTH_WIN:.0f} 公尺平均；短橋（{LONG_BRIDGE:.0f} 公尺內）與地下段：兩端直線內插；長的高架：中心點 DSM 150 公尺中位數再 600 公尺平均',
        '橋下地面＝左右 0–80 公尺斷面上 DSM 的最低值再 100 公尺中位數；橋面不低於地面＋最小淨空（高鐵 8、臺鐵 5、捷運 6 公尺），不高於地面＋最大高度（高鐵 45、臺鐵 35、捷運 35 公尺）',
        '坡度上限（判斷）：高鐵 3.5%、臺鐵 2.5%、捷運 6%；平滑後先量，再前後來回掃到不超過上限（橋仍守最小淨空）',
        '車站：國土測繪中心的公共車站點（排除調車場），離同系統中心線 120 公尺內；捷運只取臺北捷運；月臺長度示意（高鐵 300、臺鐵 220、文湖線 85、淡水信義線 140 公尺）',
        '平面的線：頁面原本的鐵道線離同系統立體中心線在高鐵 70、臺鐵與捷運 45 公尺內的部分藏起來；其他照舊',
    ],
    'measured': '軌道的位置（OSM）、哪裡是橋與高架、哪裡是地下與隧道（OSM 標的）、車站的位置（國土測繪中心）',
    'inferred': '軌道面高程、橋離地的高度、地下段與隧道裡的高度、洞口的大小、月臺的長寬高（示意）、柱子位置（頁面上等距排的示意）、上下行合成一條中心線',
    'stats': {'bySys': st_out, 'grade50m': grade, 'portals': len(portals), 'stations': len(stations),
              'flatHiddenKm': {k: round(v[0] / 1000, 2) for k, v in flat_stat.items()}, 'flatGapInScopeTraKm': round(gap / 1000, 2),
              'hsrYMin': HSR_YMIN},
    'chains': out_ch,
    'stations': stations,
    'flat': flat,
    'portals': portals,
    'bridges': bridges[:12],
}
fp = f'{OUT}/rail3d.json'
txt = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
open(fp, 'w').write(txt)
log('寫出', fp, len(txt.encode('utf-8')), 'bytes')
os.makedirs(os.path.dirname(LOGF), exist_ok=True)
open(LOGF, 'w').write('\n'.join(LOG) + '\n')
