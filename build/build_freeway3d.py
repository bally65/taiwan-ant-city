"""T16／T16c：國道立體模型的資料（路面高程、型態、寬度、匝道）→ data/fw3d/（一個索引檔＋每個縣市一個檔）。

T16 只做國道 5 號小樣（舊輸出 data/freeway3d.json）；T16c 鋪到全部國道：
  有門架的國道（國 1、國 1 高架、國 3、國 3 甲、國 5）：中心線沿用 network.json 的門架路段（和車流同一條），OSM 只用來標橋、隧道、車道數。
  沒有門架的國道（國 2、2 甲、4、6、8、10）：中心線直接用 OSM 的 motorway 線（分方向）。lines.json 的線點太疏（點隔 550–590 公尺），
      彎道被拉直，隧道對不上（T16c 前置診斷 1.6 節）。這幾條沒有車次。
  國 1 平面與汐五、五楊高架上下疊：OSM 的 ref 都是 1，用名稱分開（「五股楊梅高架」「汐止五股高架」＝高架，其他＝平面）；
      平面那條在高架底下的點，地面改用兩側最低的 DSM（中心線上的 DSM 是高架的橋面）；高架的橋面至少比底下的平面高 STACK_M。

輸入（都是本機既有檔，不下載）：
  data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，資料日期 2026-11-07）：highway=motorway、motorway_link 的
      bridge、tunnel、layer、lanes、name、tunnel:name、bridge:name 標籤
  game_proto/taiwan_3d/data/network.json：國道門架路段中心線（EPSG:3826），每個方向一條；頁面一直用的同一份
  game_proto/taiwan_3d/data/counties.json：縣市界（分檔用）
  data/terrain/dsm_taiwan/extracted/DSM_tawiwan_V2025.tif：內政部 20 公尺 DSM（含地表物）
座標：EPSG:3826 整數公尺；高程整數分米。
用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_freeway3d.py [--roads 05F,06] [--neg-ground 雪山隧道] [--no-tail] [--cache 檔.pkl]
  --roads：只做這幾條（代號見 ROADS）；不給就全部
  --neg-ground NAME：負控制用，把名稱是 NAME 的隧道當成一般路段（型態 ground）；測完不帶參數重跑還原。
  --cache：開發用，OSM 先讀成 pickle 的檔（正式輸出不要用）
證據與紀錄寫到 TL/reports/T16c_shots/build/（不再覆寫 T16 的 T16_shots/scout_osm.json）。
"""
import json, math, os, re, struct, sys, time, gzip, pickle
from collections import defaultdict
import numpy as np, pyogrio, shapely
from shapely.geometry import LineString, Point, shape
from shapely.ops import linemerge, substring
from shapely.strtree import STRtree
from scipy.spatial import cKDTree

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TIF = f'{ROOT}/data/terrain/dsm_taiwan/extracted/DSM_tawiwan_V2025.tif'
DATA = f'{ROOT}/game_proto/taiwan_3d/data'
OUTD = f'{DATA}/fw3d'
EVID = f'{ROOT}/game_proto/theory_layer/reports/T16c_fix_verify/build'   # T16c 驗收後補修：證據改寫到這裡（T16c_shots/build 留著當改前）
MAIN_CLIP = (140000, 2400000, 360000, 2810000)   # 和 build_geo.py、build_roads.py 相同（本島）
MATCH_M = 60.0          # 同方向、距離 60 公尺內才算對上
DIR_MAX_DEG = 60.0      # 同方向：行車方向夾角小於 60 度
STEP = 10.0             # 內部取樣間距（公尺）
OUT_MAX = 50.0          # 輸出點的最大間距（直線）
OUT_TURN = 3.0          # 彎道：方向變化超過這麼多度就多留一點
SMOOTH_MED = 90.0       # 先用中位數濾掉跨越國道的橋、樹之類的尖點（公尺）
SMOOTH_WIN = 300.0      # 視窗約 300 公尺的平滑
GRADE_MAX = 0.06        # 坡度不超過 6%
BRIDGE_MIN_CLEAR = 5.0  # 橋面離地至少（公尺）
LONG_BRIDGE = 1000.0    # 超過這個長度的橋中間照平滑後的地形走（離地至少 BRIDGE_MIN_CLEAR）
EMBANK_M = 8.0          # 沒標橋但路面比地形高出這麼多 → 推成高架或路堤
CUT_M = 8.0             # 比地形低這麼多 → 路塹，路面抬到貼地
LANE_W, SHOULDER_W = 3.65, 3.0 + 1.0   # 外側路肩 3 公尺＋內側 1 公尺（推算）
STACK_M = 8.0           # 國 1 高架的橋面至少比底下的國 1 平面高這麼多（推算；淨高的量級，判斷）
STACK_R = 35.0          # 高架的點和平面的點水平距離在這麼近，才算疊在上面
UNDER_R = 40.0          # 國 1 平面的點離 OSM 高架的線這麼近：中心線上的 DSM 可能是高架的橋面
TAIL_MAX = 15000.0      # 門架以外往外接的 OSM 線最長多少
COUNTY_BUF = 1500.0     # 分檔：路段離縣市界這麼近就放進那個縣市的檔（跨界的路兩個檔都有）
H_NAME = re.compile('五股楊梅高架|汐止五股高架')
# T16c 驗收後補修：
#   TAIL2：這幾條國道兩端的 tails 改成沿「依行車方向接起來的 OSM 主線」走到盡頭（原本只沿最近的那一條 way，way 在中途斷開就找不到盡頭）。
#          國 5 照舊用原本的做法（步驟 0：國 5 不變）。
#   SNAP：門架路段的線是「門架間直線」（network.json geometry＝straight-fallback）、而且一成以上的取樣點離同國道 OSM 超過 60 公尺的，
#          立體的中心線改走 OSM 的線（兩端仍是門架那一點，和前後路段接得起來）。2D 的線與車次不動。
TAIL2 = {'01F', '01H', '03A'}
SNAP_SHARE = 0.10
SNAP_R = 150.0          # 門架那一點離 OSM 線的頂點多近才接上去
# 代號、OSM 的 ref、類別（國 1 才分平面 F／高架 H）、中心線來源、lines.json 的名字（沒有門架的才有）
ROADS = [
    {'code': '05F', 'ref': '5', 'cls': None, 'kind': 'gantry', 'name': '國道 5 號'},
    {'code': '06', 'ref': '6', 'cls': None, 'kind': 'osm', 'nf': '國6', 'name': '國道 6 號'},
    {'code': '04', 'ref': '4', 'cls': None, 'kind': 'osm', 'nf': '國4', 'name': '國道 4 號'},
    {'code': '03F', 'ref': '3', 'cls': None, 'kind': 'gantry', 'name': '國道 3 號'},
    {'code': '03A', 'ref': '3甲', 'cls': None, 'kind': 'gantry', 'name': '國道 3 甲'},
    {'code': '01F', 'ref': '1', 'cls': 'F', 'kind': 'gantry', 'name': '國道 1 號'},
    {'code': '01H', 'ref': '1', 'cls': 'H', 'kind': 'gantry', 'name': '國道 1 號高架（汐五、五楊）'},
    {'code': '02', 'ref': '2', 'cls': None, 'kind': 'osm', 'nf': '國2', 'name': '國道 2 號'},
    {'code': '02A', 'ref': '2甲', 'cls': None, 'kind': 'osm', 'nf': '國2甲', 'name': '國道 2 甲'},
    {'code': '08', 'ref': '8', 'cls': None, 'kind': 'osm', 'nf': '國8', 'name': '國道 8 號'},
    {'code': '10', 'ref': '10', 'cls': None, 'kind': 'osm', 'nf': '國10', 'name': '國道 10 號'},
]
# 縣市檔名（ASCII，發布時不用處理中文網址）
CFILE = {'臺北市': 'tpe', '新北市': 'ntpc', '基隆市': 'kl', '桃園市': 'ty', '新竹市': 'hccity', '新竹縣': 'hc', '苗栗縣': 'ml', '臺中市': 'tc',
         '彰化縣': 'ch', '南投縣': 'nt', '雲林縣': 'yl', '嘉義市': 'cycity', '嘉義縣': 'cy', '臺南市': 'tn', '高雄市': 'ks', '屏東縣': 'pt',
         '宜蘭縣': 'il', '花蓮縣': 'hl', '臺東縣': 'tt'}
NEG_GROUND = sys.argv[sys.argv.index('--neg-ground') + 1] if '--neg-ground' in sys.argv else None
NO_TAIL = '--no-tail' in sys.argv
ONLY = set(sys.argv[sys.argv.index('--roads') + 1].split(',')) if '--roads' in sys.argv else None
CACHE = sys.argv[sys.argv.index('--cache') + 1] if '--cache' in sys.argv else None
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(f'[{time.time()-T0:6.1f}s]', s, flush=True)


def tag(s, k):
    if not isinstance(s, str):
        return None
    m = re.search('"' + re.escape(k) + '"=>"([^"]*)"', s)
    return m.group(1) if m else None


# ------------------------------------------------------------------ OSM
if CACHE:
    raw = pickle.load(open(CACHE, 'rb'))
    log('（開發用）OSM 從快取讀', CACHE)
else:
    raw = pyogrio.read_dataframe(PBF, layer='lines', columns=['osm_id', 'name', 'highway', 'other_tags'],
                                 where="highway IN ('motorway','motorway_link')")
    raw = raw.to_crs(3826)
raw['geometry'] = raw.geometry.clip_by_rect(*MAIN_CLIP)
raw = raw[raw.geometry.notna() & ~raw.geometry.is_empty].copy()
ot = raw.other_tags.fillna('')
bad = ot.str.contains('"construction"=>') | ot.str.contains('"proposed"=>')
raw = raw[~bad].copy()
ot = raw.other_tags.fillna('')
for k in ['ref', 'bridge', 'tunnel', 'layer', 'lanes', 'oneway', 'tunnel:name', 'bridge:name', 'embankment', 'cutting']:
    raw[k.replace(':', '_')] = [tag(s, k) or '' for s in ot]
raw['name'] = raw['name'].fillna('')
raw['isBridge'] = (raw.bridge != '') & (raw.bridge != 'no')
raw['isTunnel'] = (raw.tunnel != '') & (raw.tunnel != 'no') & (raw.tunnel != 'building_passage')
raw['len'] = raw.geometry.length
raw['cls'] = ['H' if (r == '1' and H_NAME.search(n)) else 'F' for r, n in zip(raw.ref, raw.name)]
mw = raw[raw.highway == 'motorway'].copy()
lk = raw[raw.highway == 'motorway_link'].copy()
log('OSM 本島 motorway', len(mw), '條、motorway_link', len(lk), '條（施工中／計畫中已排除', int(bad.sum()), '條）')


def km(x):
    return round(float(x) / 1000, 2)


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == 'LineString':
        return [g]
    return [q for p in getattr(g, 'geoms', []) for q in lines_of(p)]


def bearing(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


def dir_word(b):
    return ['北上', '東行', '南下', '西行'][int(((b + 45) % 360) // 90)]


def angdiff(a, b):
    d = abs(a - b) % 360
    return min(d, 360 - d)


def struct_name(r, kind):
    n = r[f'{kind}_name']
    if n:
        return n
    nm = r['name']
    if nm and ((('隧道' in nm) if kind == 'tunnel' else ('橋' in nm or '高架' in nm))):
        return nm
    return None


def road_ways(R):
    sub = mw[mw.ref == R['ref']]
    if R['cls']:
        sub = sub[sub.cls == R['cls']]
    return sub


def struct_runs(R, kind):
    """這條國道 OSM 上相連的同類結構（隧道或橋）併成一段：名稱、長度、方向、兩端點"""
    sub = road_ways(R)
    sub = sub[sub.isBridge] if kind == 'bridge' else sub[sub.isTunnel]
    geoms = [(q, struct_name(r, kind)) for _, r in sub.iterrows() for q in lines_of(r.geometry)]
    if not geoms:
        return []
    rows = []
    for c in lines_of(linemerge([q for q, _ in geoms])):
        names = sorted({nm for q, nm in geoms if nm and q.distance(c) < 1 and c.buffer(1).contains(q)})
        cc = list(c.coords)
        rows.append({'name': '、'.join(names) if names else None, 'km': round(c.length / 1000, 3), 'dir': dir_word(bearing(cc[0], cc[-1])),
                     'from': [int(cc[0][0]), int(cc[0][1])], 'to': [int(cc[-1][0]), int(cc[-1][1])], 'geom': c})
    return rows


# ------------------------------------------------------------------ DSM（20 公尺，含地表物）
def open_dsm():
    with open(TIF, 'rb') as f:
        h = f.read(8)
        if h[:4] != b'II*\x00':
            raise SystemExit('DSM 不是小端序 TIFF')
        f.seek(struct.unpack('<I', h[4:8])[0])
        n = struct.unpack('<H', f.read(2))[0]
        tags = {}
        for _ in range(n):
            t, ty, c, v = struct.unpack('<HHII', f.read(12))
            tags[t] = (ty, c, v)
        W, H = tags[256][2], tags[257][2]
        if tags[258][2] != 32 or tags[259][2] != 1 or tags[339][2] != 3 or tags[278][2] != 1:
            raise SystemExit('DSM 不是未壓縮、單波段 Float32、一列一條帶')
        f.seek(tags[273][2])
        offs = struct.unpack('<%dI' % H, f.read(4 * H))
        if offs[0] != 8 or any(offs[i + 1] - offs[i] != W * 4 for i in range(H - 1)):
            raise SystemExit('DSM 的列不是連續存放，不能直接對映')
        f.seek(tags[42113][2])
        nod = float(f.read(tags[42113][1]).decode('latin1').strip('\x00'))
    tfw = [float(x) for x in open(TIF[:-4] + '.tfw').read().split()]
    return np.memmap(TIF, dtype='<f4', mode='r', offset=8, shape=(H, W)), tfw[4], tfw[5], tfw[0], nod


DSM, DOX, DOY, DCELL, DNOD = open_dsm()
log('DSM', DSM.shape, '原點', DOX, DOY, '格', DCELL, 'nodata', DNOD)


def dsm_at(x, y):
    """GeoTIFF 標 GTRasterTypeGeoKey=2（PixelIsPoint）：第 (r,c) 格中心在 (DOX + c*20, DOY - r*20)（T16 補修）。雙線性內插，略過 nodata。"""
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
    """忽略 nan 的移動平均（視窗 win 公尺）"""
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
        return v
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


def densify(path, step=STEP):
    P = np.asarray(path, float)
    out = [P[0]]
    for i in range(len(P) - 1):
        d = np.hypot(*(P[i + 1] - P[i]))
        n = max(1, int(math.ceil(d / step)))
        for j in range(1, n + 1):
            out.append(P[i] + (P[i + 1] - P[i]) * j / n)
    return np.asarray(out)


net = json.load(open(f'{DATA}/network.json'))
TCODE = {'ground': 0, 'bridge': 1, 'tunnel': 2, 'embank': 3}
H_WAYS = [q for g in mw[mw.cls == 'H'].geometry for q in lines_of(g)]
H_TREE = STRtree(H_WAYS)
F_KD = None          # 國 1 平面的取樣點（x, y, e）：國 1 高架的橋面至少比它高 STACK_M
SNAPPED = []         # T16c 驗收後補修：立體中心線改走 OSM 的門架路段


class Road:
    def __init__(self, R):
        self.R = R
        self.ways = road_ways(R)
        geom, attr = [], []
        for _, r in self.ways.iterrows():
            kind = 'tunnel' if r.isTunnel else ('bridge' if r.isBridge else 'ground')
            for ln in lines_of(r.geometry):
                cc = list(ln.coords)
                for i in range(len(cc) - 1):
                    if cc[i] == cc[i + 1]:
                        continue
                    geom.append(LineString([cc[i], cc[i + 1]]))
                    attr.append({'kind': kind, 'lanes': int(r.lanes) if r.lanes.isdigit() else None, 'name': struct_name(r, kind) if kind != 'ground' else None,
                                 'osm': str(r.osm_id), 'brg': bearing(cc[i], cc[i + 1])})
        self.geom, self.attr = geom, attr
        self.tree = STRtree(geom)
        lk_ = [a['lanes'] for a in attr if a['lanes']]
        self.lanes_med = int(np.median(lk_)) if lk_ else 2
        self.way_lines = [ln for g in self.ways.geometry for ln in lines_of(g)]
        self.chains = []     # dict：P, sd, e, h, t, ...
        self.profile = {}    # 路段 id → (鏈序號, a, b)
        self.tail_ranges = []
        self._merged = None
        self._graph = None

    def merged(self):
        """依行車方向接起來的 OSM 主線（T16c 驗收後補修：tails 用）"""
        if self._merged is None:
            parts = [ln for ln in self.way_lines if ln.length > 0]
            self._merged = lines_of(shapely.line_merge(shapely.MultiLineString(parts), directed=True)) if parts else []
        return self._merged

    def graph(self):
        """OSM 主線頂點的有向圖（行車方向）；座標取到 0.1 公尺"""
        if self._graph is None:
            G = defaultdict(list)
            for ln in self.way_lines:
                c0 = list(ln.coords)
                cc = [(round(c0[0][0], 1), round(c0[0][1], 1))]
                for i in range(len(c0) - 1):   # 長的直線中間補點（每 50 公尺內一點），門架那一點才接得到附近的頂點
                    k = max(1, int(math.ceil(math.hypot(c0[i + 1][0] - c0[i][0], c0[i + 1][1] - c0[i][1]) / 50.0)))
                    for j in range(1, k + 1):
                        cc.append((round(c0[i][0] + (c0[i + 1][0] - c0[i][0]) * j / k, 1), round(c0[i][1] + (c0[i + 1][1] - c0[i][1]) * j / k, 1)))
                for i in range(len(cc) - 1):
                    if cc[i] != cc[i + 1]:
                        G[cc[i]].append((cc[i + 1], math.hypot(cc[i + 1][0] - cc[i][0], cc[i + 1][1] - cc[i][1])))
            keys = sorted(set(G) | {b for v in G.values() for b, _ in v})
            self._graph = (G, keys, cKDTree(np.asarray(keys)) if keys else None)
        return self._graph

    def route(self, p0, p1):
        """從 p0 到 p1 沿 OSM 主線（照行車方向）的最短路；兩端各接到 SNAP_R 內的頂點。回傳座標列（含 p0、p1）或 None"""
        import heapq
        G, keys, kd = self.graph()
        if kd is None:
            return None
        A = [keys[i] for i in kd.query_ball_point(p0, SNAP_R)]
        B = {keys[i]: math.hypot(keys[i][0] - p1[0], keys[i][1] - p1[1]) for i in kd.query_ball_point(p1, SNAP_R)}
        if not A or not B:
            return None
        dist, prev, hq = {}, {}, []
        for a in A:
            d0 = math.hypot(a[0] - p0[0], a[1] - p0[1])
            dist[a] = d0
            heapq.heappush(hq, (d0, a))
        straight = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        best, bn = None, None
        while hq:
            d, u = heapq.heappop(hq)
            if d > dist.get(u, 1e18) or d > 2.0 * straight + 2 * SNAP_R:
                continue
            if best is not None and d >= best:
                break
            if u in B and (best is None or d + B[u] < best):
                best, bn = d + B[u], u
            for v, w in G.get(u, []):
                nd = d + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(hq, (nd, v))
        if bn is None:
            return None
        path = [bn]
        while path[-1] in prev:
            path.append(prev[path[-1]])
        path.reverse()
        return [tuple(p0)] + path + [tuple(p1)], best

    def tail_for2(self, pt, brg, at_start):
        """T16c 驗收後補修：沿依行車方向接起來的 OSM 主線走到盡頭；盡頭＝沒有別的主線接在那一端"""
        p = Point(pt)
        best = None
        for w in self.merged():
            dd = w.distance(p)
            if dd > 30:
                continue
            s = w.project(p)
            a, b = w.interpolate(max(0, s - 5)), w.interpolate(min(w.length, s + 5))
            if angdiff(bearing((a.x, a.y), (b.x, b.y)), brg) > DIR_MAX_DEG:
                continue
            if best is None or dd < best[0]:
                best = (dd, w, s)
        if not best:
            return None
        _, w, s = best
        end = w.coords[0] if at_start else w.coords[-1]
        E = Point(end)
        for q in self.merged():
            if q is w:
                continue
            if Point(q.coords[-1] if at_start else q.coords[0]).distance(E) < 1.0:
                return None
        sub = substring(w, 0, s) if at_start else substring(w, s, w.length)
        if sub.length < 100 or sub.length > TAIL_MAX:
            return None
        cc = np.asarray(sub.coords, float)
        dd = np.hypot(cc[:, 0] - pt[0], cc[:, 1] - pt[1])
        keep = np.ones(len(cc), bool)
        if at_start:
            keep[:-1] = dd[:-1] >= 25
            keep[0] = True
        else:
            keep[1:] = dd[1:] >= 25
            keep[-1] = True
        return cc[keep], end

    def lookup(self, x, y, brg):
        best, ba = None, None
        for k in self.tree.query(Point(x, y), predicate='dwithin', distance=MATCH_M):
            a = self.attr[k]
            if angdiff(a['brg'], brg) > DIR_MAX_DEG:
                continue
            d = self.geom[k].distance(Point(x, y))
            if best is None or d < best:
                best, ba = d, a
        return ba, best

    def dead_end(self, pt):
        q = Point(pt)
        return sum(1 for w in self.way_lines if Point(w.coords[0]).distance(q) < 1.0 or Point(w.coords[-1]).distance(q) < 1.0) == 1

    def tail_for(self, pt, brg, at_start):
        """門架路段在最後一個門架就結束、OSM 的主線還沒到頭時，沿那條 OSM way 接到它的端點（T16b 蘇澳端的做法，T16c 改成每條國道兩端都檢查）。
        只接「端點不再連到同一條國道的其他主線」的（＝國道真的到頭）；國 5 照 T16b 只接往南（北端是南港系統）。"""
        p = Point(pt)
        best = None
        for w in self.way_lines:
            dd = w.distance(p)
            if dd > 15:
                continue
            s = w.project(p)
            a, b = w.interpolate(max(0, s - 5)), w.interpolate(min(w.length, s + 5))
            if angdiff(bearing((a.x, a.y), (b.x, b.y)), brg) > DIR_MAX_DEG:
                continue
            if best is None or dd < best[0]:
                best = (dd, w, s)
        if not best:
            return None
        _, w, s = best
        end = w.coords[0] if at_start else w.coords[-1]
        if self.R['code'] == '05F' and end[1] > pt[1]:
            return None
        if not self.dead_end(end):
            return None
        sub = substring(w, 0, s) if at_start else substring(w, s, w.length)
        if sub.length < 100 or sub.length > TAIL_MAX:
            return None
        cc = np.asarray(sub.coords, float)
        # 接縫那一點之後（或之前）25 公尺內的 OSM 頂點拿掉（T16b 第二輪）
        dd = np.hypot(cc[:, 0] - pt[0], cc[:, 1] - pt[1])
        keep = np.ones(len(cc), bool)
        if at_start:
            keep[:-1] = dd[:-1] >= 25
            keep[0] = True
        else:
            keep[1:] = dd[1:] >= 25
            keep[-1] = True
        return cc[keep], end


def gantry_chains(R):
    secs = [s for s in net['sections'] if s['road'] == R['code']]
    byStart = defaultdict(list)
    for s in secs:
        byStart[s['start']].append(s)
    used, chains = set(), []
    heads = [s for s in secs if not any(t['end'] == s['start'] for t in secs)]
    heads += [s for s in secs if s not in heads]
    for h in heads:
        if h['id'] in used:
            continue
        ch, cur = [], h
        while cur and cur['id'] not in used:
            ch.append(cur)
            used.add(cur['id'])
            nx = [t for t in byStart[cur['end']] if t['id'] not in used]
            nx.sort(key=lambda t: ('R' in t['id'][3:], t['id']))
            cur = nx[0] if nx else None
        chains.append(ch)
    return secs, chains


def osm_chains(RD):
    """沒有門架的國道：OSM 的 motorway 線依行車方向接起來（line_merge directed），每一條就是一條鏈"""
    parts = [ln for ln in RD.way_lines if ln.length > 0]
    merged = lines_of(shapely.line_merge(shapely.MultiLineString(parts), directed=True))
    merged = [m for m in merged if m.length >= 100]
    merged.sort(key=lambda m: (-m.length, m.coords[0]))
    return merged


def profile_chain(RD, P, extra_lb=None, under=None):
    """一條鏈（10 公尺一點）的型態、路面高程、離地高度。回傳 dict。和 T16 補修版同一套規則；
    under：國 1 平面在高架底下的點，地面改用兩側最低的 DSM；extra_lb：每一點路面高程的下限（國 1 高架疊在平面上面）"""
    n = len(P)
    sd = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    brg = np.array([bearing(P[max(0, i - 1)], P[min(n - 1, i + 1)]) for i in range(n)])
    kind = np.array(['ground'] * n, dtype=object)
    lanes = np.full(n, np.nan)
    sname = np.array([None] * n, dtype=object)
    osmid = np.array([None] * n, dtype=object)
    matched = np.zeros(n, bool)
    for i in range(n):
        a, dist = RD.lookup(P[i, 0], P[i, 1], brg[i])
        if a:
            matched[i] = True
            kind[i] = a['kind']
            lanes[i] = a['lanes'] if a['lanes'] else np.nan
            sname[i] = a['name']
            osmid[i] = a['osm']
    if NEG_GROUND:
        neg = np.array([k == 'tunnel' and nm == NEG_GROUND for k, nm in zip(kind, sname)])
        kind[neg] = 'ground'
        if neg.any():
            log('負控制：', NEG_GROUND, '的', int(neg.sum()), '個取樣點改成 ground')
    gc = dsm_at(P[:, 0], P[:, 1])
    th = np.radians(brg)
    nx_, ny_ = np.cos(th), -np.sin(th)
    side = []
    for off in (35, 60, 90):
        for sg in (1, -1):
            side.append(dsm_at(P[:, 0] + sg * off * nx_, P[:, 1] + sg * off * ny_))
    gside = np.nanmedian(np.vstack(side), axis=0)
    glow = np.fmin(side[0], side[1])
    if under is not None and under.any():
        gmin = np.nanmin(np.vstack(side + [gc]), axis=0)
        gc = np.where(under, gmin, gc)
        gside = np.where(under, gmin, gside)
        glow = np.where(under, gmin, glow)
    other = (kind == 'ground')
    base = np.where(other, gc, np.nan)
    sm = run_mean(run_median(base, SMOOTH_MED), SMOOTH_WIN)
    sm = np.where(other, sm, np.nan)
    e = fill_lin(sd, sm)
    if np.isnan(e).all():   # 整條都是橋或隧道（國 2 甲這種短支線）：沒有一般路段可以內插，先用平滑後的中心 DSM
        e = run_mean(run_median(gc, 150), 600)
    runs = runs_of(list(kind))
    LB = np.full(n, -np.inf)
    glow_s = run_median(glow, 50)
    gc_s = run_mean(run_median(gc, 150), 600)
    for k, i0, i1 in runs:
        if k == 'bridge':
            if sd[i1] - sd[i0] > LONG_BRIDGE:
                e[i0:i1 + 1] = gc_s[i0:i1 + 1]
            LB[i0:i1 + 1] = glow_s[i0:i1 + 1] + BRIDGE_MIN_CLEAR
    if extra_lb is not None:
        LB = np.maximum(LB, extra_lb)
    ds = np.diff(sd)
    for i in range(1, n):
        LB[i] = max(LB[i], LB[i - 1] - GRADE_MAX * ds[i - 1])
    for i in range(n - 2, -1, -1):
        LB[i] = max(LB[i], LB[i + 1] - GRADE_MAX * ds[i])
    e = np.maximum(e, LB)
    e0 = e.copy()
    for it in range(200):
        prev = e.copy()
        for i in range(1, n):
            lim = GRADE_MAX * ds[i - 1]
            e[i] = min(max(e[i], e[i - 1] - lim), e[i - 1] + lim)
        for i in range(n - 2, -1, -1):
            lim = GRADE_MAX * ds[i]
            e[i] = min(max(e[i], e[i + 1] - lim), e[i + 1] + lim)
        e = np.maximum(e, LB)
        if np.nanmax(np.abs(e - prev)) < 0.005:
            break
    pressed = np.abs(e - e0) > 0.5
    t = kind.copy()
    src = np.array(['osm' if m else 'none' for m in matched], dtype=object)
    h = np.zeros(n)
    cut = np.zeros(n, bool)
    for i in range(n):
        if t[i] == 'tunnel':
            h[i] = min(0.0, e[i] - gc[i])
        elif t[i] == 'bridge':
            h[i] = max(BRIDGE_MIN_CLEAR, e[i] - glow_s[i])
        else:
            dz = e[i] - gside[i]
            if dz > EMBANK_M:
                t[i] = 'embank'
                src[i] = 'inferred'
                h[i] = dz
            elif dz < -CUT_M:
                cut[i] = True
    for k, i0, i1 in runs_of(list(t)):
        if k == 'bridge' and i1 > i0:
            h[i0:i1 + 1] = np.maximum(BRIDGE_MIN_CLEAR, run_mean(h[i0:i1 + 1], 200))
    return {'P': P, 'sd': sd, 'e': e, 'e0': e0, 'gc': gc, 'gside': gside, 'glow': glow, 'h': h, 't': t, 'src': src, 'lanes': lanes,
            'name': sname, 'osm': osmid, 'matched': matched, 'pressed': pressed, 'cut': cut, 'brg': brg, 'iters': it + 1}


def pick_points(C, a, b):
    """輸出點：直線最長 OUT_MAX、橫向偏離 1.5 公尺、高度內插誤差超過 0.3 公尺就多留一點；型態變化的兩側一定留"""
    P, e, h, t = C['P'], C['e'], C['h'], C['t']
    keep = [a]
    i = a
    while i < b - 1:
        j = i + 1
        best = j
        while j < b:
            if t[j] != t[i] and j > i + 1:
                break
            L = C['sd'][j] - C['sd'][i]
            if L > OUT_MAX:
                break
            ok = True
            v = P[j] - P[i]
            vn = v / max(1e-9, np.hypot(*v))
            for q in range(i + 1, j):
                w = P[q] - P[i]
                lat = abs(w[0] * vn[1] - w[1] * vn[0])
                f = (C['sd'][q] - C['sd'][i]) / max(L, 1e-9)
                if lat > 1.5 or abs(e[i] + (e[j] - e[i]) * f - e[q]) > 0.3 or abs(h[i] + (h[j] - h[i]) * f - h[q]) > 0.5:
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
    if keep[-1] != b - 1:
        keep.append(b - 1)
    return keep


def pack(C, a, b, lanes_med):
    idx = pick_points(C, a, b)
    xy, last = [], None
    for q in idx:
        x, y = int(round(C['P'][q, 0])), int(round(C['P'][q, 1]))
        xy += [x, y] if last is None else [x - last[0], y - last[1]]
        last = (x, y)
    ln = C['lanes'][a:b]
    return idx, {
        'xy': xy, 'n': len(idx),
        'e': [int(round(C['e'][q] * 10)) for q in idx],
        'h': [int(round(C['h'][q] * 10)) for q in idx],
        't': [TCODE[C['t'][q]] for q in idx],
        'l': [int(C['lanes'][q]) if not np.isnan(C['lanes'][q]) else 0 for q in idx],
        'lanesMed': int(np.nanmedian(ln)) if np.any(~np.isnan(ln)) else lanes_med,
        'lanesEstShare': round(float(np.mean(np.isnan(ln))), 3),
        'sd': [int(round(C['sd'][q] - C['sd'][a])) for q in idx],
    }


# ------------------------------------------------------------------ 每條國道
roads_out = {}     # code → 輸出用的東西
for R in ROADS:
    if ONLY and R['code'] not in ONLY:
        continue
    t_r = time.time()
    RD = Road(R)
    log('==', R['code'], R['name'], '：OSM motorway', len(RD.ways), '條', km(RD.ways.len.sum()), 'km；小段', len(RD.geom), '；lanes 中位數', RD.lanes_med)
    secs, gchains = (gantry_chains(R) if R['kind'] == 'gantry' else ([], []))
    if R['kind'] == 'gantry':
        log(R['code'], '路段', len(secs), '條，串成', len(gchains), '條鏈')
        for ch in gchains:
            P, seg_ranges = None, []
            for s in ch:
                d = densify(s['path'])
                if s.get('geometry') == 'straight-fallback' and len(d) > 2:
                    bb = [bearing(d[max(0, i - 1)], d[min(len(d) - 1, i + 1)]) for i in range(len(d))]
                    off = float(np.mean([RD.lookup(d[i, 0], d[i, 1], bb[i])[0] is None for i in range(len(d))]))
                    if off > SNAP_SHARE:
                        rt = RD.route(tuple(d[0]), tuple(d[-1]))
                        if rt is not None and rt[1] < 1.6 * float(np.hypot(*(d[-1] - d[0]))) + 300:
                            d2 = densify(rt[0])
                            log(R['code'], '路段', s['id'], '門架間直線', round(float(np.hypot(*(d[-1] - d[0])))), 'm、', round(off * 100, 1), '% 取樣點離 OSM 超過 60 m → 立體中心線改走 OSM', round(rt[1]), 'm')
                            SNAPPED.append({'road': R['code'], 'id': s['id'], 'straightM': round(float(np.hypot(*(d[-1] - d[0])))), 'offShare': round(off, 3), 'osmRouteM': round(rt[1])})
                            d = d2
                        else:
                            log(R['code'], '路段', s['id'], '門架間直線、', round(off * 100, 1), '% 離 OSM；沿 OSM 找不到路，照舊')
                            SNAPPED.append({'road': R['code'], 'id': s['id'], 'offShare': round(off, 3), 'osmRouteM': None})
                if P is None:
                    seg_ranges.append((s, 0, len(d)))
                    P = d
                else:
                    seg_ranges.append((s, len(P) - 1, len(P) - 1 + len(d)))
                    P = np.vstack([P, d[1:]])
            tails_here = []
            if not NO_TAIL:
                b0 = bearing(P[0], P[min(len(P) - 1, 3)])
                tA = (RD.tail_for2 if R['code'] in TAIL2 else RD.tail_for)(P[0], b0, True)
                if tA is not None:
                    cc = tA[0].copy()
                    cc[-1] = P[0]
                    dT = densify(cc)
                    k = len(dT) - 1
                    P = np.vstack([dT[:-1], P])
                    seg_ranges = [(s, a + k, b + k) for s, a, b in seg_ranges]
                    tails_here.append((0, k + 1, 'start', tA[1]))
                b1 = bearing(P[max(0, len(P) - 4)], P[-1])
                tB = (RD.tail_for2 if R['code'] in TAIL2 else RD.tail_for)(P[-1], b1, False)
                if tB is not None:
                    cc = tB[0].copy()
                    cc[0] = P[-1]
                    dT = densify(cc)
                    a0 = len(P) - 1
                    P = np.vstack([P, dT[1:]])
                    tails_here.append((a0, len(P), 'end', tB[1]))
            under = None
            extra = None
            if R['code'] == '01F':
                q = RD_under = np.array([len(H_TREE.query(Point(x, y), predicate='dwithin', distance=UNDER_R)) > 0 for x, y in P])
                under = q
            if R['code'] == '01H' and F_KD is not None:
                dd, ii = F_KD[0].query(P, k=1, distance_upper_bound=STACK_R)
                extra = np.where(np.isfinite(dd), F_KD[1][np.minimum(ii, len(F_KD[1]) - 1)] + STACK_M, -np.inf)
            C = profile_chain(RD, P, extra_lb=extra, under=under)
            C['ids'] = [s['id'] for s, _, _ in seg_ranges]
            C['under'] = under
            C['stackLb'] = extra
            RD.chains.append(C)
            for s, a, b in seg_ranges:
                RD.profile[s['id']] = (len(RD.chains) - 1, a, b)
            for a, b, which, endpt in tails_here:
                RD.tail_ranges.append((len(RD.chains) - 1, a, b, which, endpt))
                log(R['code'], '鏈', ch[0]['id'], '的', '起點' if which == 'start' else '終點', '往外接 OSM 主線到盡頭', [round(v) for v in endpt],
                    '：', round(float(C['sd'][b - 1] - C['sd'][a]) / 1000, 3), 'km')
    else:
        for m in osm_chains(RD):
            P = densify(list(m.coords))
            C = profile_chain(RD, P)
            C['ids'] = []
            RD.chains.append(C)
        log(R['code'], 'OSM 線接成', len(RD.chains), '條鏈，總長', round(sum(float(C['sd'][-1]) for C in RD.chains) / 1000, 2), 'km')
    if R['code'] == '01F':
        pts = np.vstack([C['P'] for C in RD.chains])
        ee = np.concatenate([C['e'] for C in RD.chains])
        F_KD = (cKDTree(pts), ee)
        log('國 1 平面在高架底下（離 OSM 高架 40 公尺內）的取樣點', int(sum(int(C['under'].sum()) for C in RD.chains)))
    if R['code'] == '01H':
        rs = [C['stackLb'] for C in RD.chains if C['stackLb'] is not None]
        nst = int(sum(np.isfinite(x).sum() for x in rs))
        raised = int(sum(int(np.sum((C['e'] - C['e0']) > 0.01)) for C in RD.chains))
        log('國 1 高架疊在國 1 平面上（水平 35 公尺內）的取樣點', nst)
    roads_out[R['code']] = {'R': R, 'RD': RD, 'secs': secs}
    log(R['code'], '取樣完成', round(time.time() - t_r, 1), '秒')


# ------------------------------------------------------------------ 結構清單、輸出
def km_where(C, mask):
    ds = np.diff(C['sd'])
    m = mask[:-1] & mask[1:]
    return float(np.sum(ds[m])) / 1000


by_road = {}
all_items = []      # (縣市判斷用的座標陣列, 種類, 物件)
for code, X in roads_out.items():
    R, RD = X['R'], X['RD']
    tunnels, bridges, embanks = [], [], []
    osmT = struct_runs(R, 'tunnel')
    owner = {}   # (鏈, 點) → 輸出物件 id
    out_secs, out_tails, out_pcs = [], [], []
    if R['kind'] == 'gantry':
        for s in X['secs']:
            if s['id'] not in RD.profile:
                continue
            ci, a, b = RD.profile[s['id']]
            C = RD.chains[ci]
            idx, o = pack(C, a, b, RD.lanes_med)
            o = {'id': s['id'], 'dir': s['dir'], **o}
            out_secs.append(o)
            for i in range(a, b):
                owner.setdefault((ci, i), s['id'])
        for ci, a, b, which, endpt in RD.tail_ranges:
            C = RD.chains[ci]
            head = C['ids'][0] if which == 'start' else C['ids'][-1]
            idx, o = pack(C, a, b, RD.lanes_med)
            dirw = [s for s in X['secs'] if s['id'] == head][0]['dir']
            o = {'id': 'tail-' + head + '-' + which, 'next': head, 'which': which, 'dir': dirw, **o,
                 'lenM': int(round(C['sd'][b - 1] - C['sd'][a])), 'osmEnd': [round(v) for v in endpt]}
            out_tails.append(o)
            for i in range(a, b):
                owner.setdefault((ci, i), o['id'])
    else:
        for ci, C in enumerate(RD.chains):
            n = len(C['P'])
            idx, o = pack(C, 0, n, RD.lanes_med)
            pid = f'nf-{code}-{ci}'
            o = {'id': pid, 'road': R['nf'], 'dir': dir_word(bearing(C['P'][0], C['P'][-1])), **o, 'lenM': int(round(C['sd'][-1]))}
            out_pcs.append(o)
            for i in range(n):
                owner[(ci, i)] = pid
    for ci, C in enumerate(RD.chains):
        for k, i0, i1 in runs_of(list(C['t'])):
            if i1 <= i0:
                continue
            L = float(C['sd'][i1] - C['sd'][i0])
            names = [x for x in C['name'][i0:i1 + 1] if x]
            nm = max(set(names), key=names.count) if names else None
            dirw = dir_word(bearing(C['P'][i0], C['P'][i1]))
            rec = {'road': code, 'name': nm, 'dir': dirw, 'lenModelM': round(L), 'secs': sorted({owner.get((ci, i0)), owner.get((ci, i1)), owner.get((ci, (i0 + i1) // 2))} - {None}),
                   '_ci': ci, '_i0': int(i0), '_i1': int(i1)}
            if k == 'tunnel':
                cand = [r for r in osmT if r['name'] and nm and nm in r['name'].split('、') and r['dir'] == dirw]
                if not cand:   # 沒有名字的：找兩端都在 80 公尺內的 OSM 隧道段
                    p0, p1 = C['P'][i0], C['P'][i1]
                    cand = [r for r in osmT if min(math.hypot(r['from'][0] - p0[0], r['from'][1] - p0[1]), math.hypot(r['to'][0] - p0[0], r['to'][1] - p0[1])) < 80]
                osm = max(cand, key=lambda r: r['km']) if cand else None
                rec['lenOsmM'] = round(osm['km'] * 1000) if osm else None
                ports = []
                for end, ix in (('in', i0), ('out', i1)):
                    x, y = C['P'][ix]
                    op = min([osm['from'], osm['to']], key=lambda q: math.hypot(q[0] - x, q[1] - y)) if osm else None
                    dsm_here = float(dsm_at(np.array([x]), np.array([y]))[0])
                    ports.append({'end': end, 'x': int(round(x)), 'y': int(round(y)), 'roadM': round(float(C['e'][ix]), 1), 'dsmM': round(dsm_here, 1),
                                  'roadMinusDsmM': round(float(C['e'][ix]) - dsm_here, 1), 'osm': op,
                                  'offsetFromOsmM': round(math.hypot(op[0] - x, op[1] - y), 1) if op else None})
                rec['portals'] = ports
                seg = slice(i0 + 1, i1)
                rec['maxDepthM'] = round(float(-np.min(C['h'][seg])), 1) if i1 > i0 + 1 else 0
                rec['shareBelowDsm'] = round(float(np.mean(C['e'][seg] < C['gc'][seg])), 3) if i1 > i0 + 1 else None
                tunnels.append(rec)
            elif k == 'bridge':
                rec['maxClearM'] = round(float(np.max(C['e'][i0:i1 + 1] - C['glow'][i0:i1 + 1])), 1)
                rec['minClearM'] = round(float(np.min(C['e'][i0:i1 + 1] - C['glow'][i0:i1 + 1])), 1)
                bridges.append(rec)
            elif k == 'embank':
                rec['maxM'] = round(float(np.max(C['h'][i0:i1 + 1])), 1)
                embanks.append(rec)
    tunnels.sort(key=lambda r: -r['lenModelM'])
    bridges.sort(key=lambda r: -r['lenModelM'])
    # OSM 的橋與隧道，有多少被這條國道的模型取樣點對上（同方向、60 公尺內）
    allP = np.vstack([C['P'] for C in RD.chains]) if RD.chains else np.zeros((0, 2))
    allB = np.concatenate([C['brg'] for C in RD.chains]) if RD.chains else np.zeros(0)
    KD = cKDTree(allP) if len(allP) else None
    cov = {}
    for kind_, sub in (('bridge', RD.ways[RD.ways.isBridge]), ('tunnel', RD.ways[RD.ways.isTunnel])):
        ok, tot = 0.0, 0.0
        for g in sub.geometry:
            for ln in lines_of(g):
                L = ln.length
                nn = max(1, int(math.ceil(L / 20)))
                for j in range(nn):
                    a = ln.interpolate(j * L / nn)
                    b = ln.interpolate(min(L, (j + 1) * L / nn))
                    sl = math.hypot(b.x - a.x, b.y - a.y)
                    tot += sl
                    if KD is None:
                        continue
                    br = bearing((a.x, a.y), (b.x, b.y))
                    for k in KD.query_ball_point([(a.x + b.x) / 2, (a.y + b.y) / 2], MATCH_M):
                        if angdiff(allB[k], br) <= DIR_MAX_DEG:
                            ok += sl
                            break
        cov[kind_] = {'osmKm': km(tot), 'unmatchedShare': round(1 - ok / tot, 4) if tot else None}
    tot_km = sum(float(C['sd'][-1]) for C in RD.chains) / 1000
    type_km = {k: round(sum(km_where(C, C['t'] == k) for C in RD.chains), 2) for k in TCODE}
    grades = []
    for C in RD.chains:
        e, sd = C['e'], C['sd']
        if len(e) > 5:
            grades.append(np.abs(e[5:] - e[:-5]) / np.maximum(sd[5:] - sd[:-5], 1e-6))
    gr = np.concatenate(grades) if grades else np.zeros(1)
    st = {'code': code, 'name': R['name'], 'kind': R['kind'], 'nf': R.get('nf'), 'sampleKm': round(tot_km, 2), 'typeKm': type_km,
          'cutKm': round(sum(km_where(C, C['cut']) for C in RD.chains), 2),
          'gradeLimitPressedKm': round(sum(km_where(C, C['pressed']) for C in RD.chains), 2),
          'unmatchedOsmKm': round(sum(km_where(C, ~C['matched']) for C in RD.chains), 2),
          'grade50mMaxPct': round(float(gr.max()) * 100, 3), 'grade50mP99Pct': round(float(np.percentile(gr, 99)) * 100, 2),
          'lanesMed': RD.lanes_med, 'tailKm': round(sum(t['lenM'] for t in out_tails) / 1000, 3),
          'tails': [{'id': t['id'], 'lenM': t['lenM']} for t in out_tails], 'osmCoverage': cov,
          'sections': len(out_secs), 'pieces': len(out_pcs), 'chains': len(RD.chains), 'tunnelsN': len(tunnels), 'bridgesN': len(bridges)}
    if code == '01F':
        st['underViaductKm'] = round(sum(km_where(C, C['under']) for C in RD.chains), 2)
    if code == '01H':
        st['stackedKm'] = round(sum(km_where(C, np.isfinite(C['stackLb'])) for C in RD.chains if C['stackLb'] is not None), 2)
        st['stackRaisedKm'] = round(sum(km_where(C, (C['e'] - C['e0']) > 0.01) for C in RD.chains), 2)
    by_road[code] = {'stats': st, 'tunnels': tunnels, 'bridges': bridges, 'embanks': embanks}
    log(code, '取樣總長', st['sampleKm'], 'km；型態', type_km, '；路塹', st['cutKm'], '；坡度上限壓過', st['gradeLimitPressedKm'], '；對不上 OSM', st['unmatchedOsmKm'],
        '；OSM 橋對不上', cov['bridge']['unmatchedShare'], '隧道對不上', cov['tunnel']['unmatchedShare'], '；50 公尺坡度最大', st['grade50mMaxPct'])
    for r in tunnels:
        log('  隧道', r['name'], r['dir'], r['lenModelM'], 'm（OSM', r['lenOsmM'], '）', [(p['end'], p['offsetFromOsmM'], p['roadMinusDsmM']) for p in r['portals']], '最深', r['maxDepthM'])
    # 縣市判斷用：每個輸出物件的座標
    for o in out_secs:
        all_items.append(('sections', o, code))
    for o in out_tails:
        all_items.append(('tails', o, code))
    for o in out_pcs:
        all_items.append(('pieces', o, code))
    X['tunnels'] = tunnels

# 匝道（motorway_link）：任一條做了的國道 OSM 線 100 公尺內的，依 osm_id 去重（系統交流道會被兩條國道都取到）
ramps, seen = [], set()
for code, X in roads_out.items():
    u = shapely.union_all([g for g in X['RD'].ways.geometry])
    for _, r in lk[lk.geometry.distance(u) < 100].iterrows():
        if r.osm_id in seen:
            continue
        seen.add(r.osm_id)
        for ln in lines_of(r.geometry):
            d = densify(list(ln.coords))
            if len(d) < 2:
                continue
            gc = dsm_at(d[:, 0], d[:, 1])
            brg_l = np.array([bearing(d[max(0, i - 1)], d[min(len(d) - 1, i + 1)]) for i in range(len(d))])
            th = np.radians(brg_l)
            side = [dsm_at(d[:, 0] + sg * off * np.cos(th), d[:, 1] - sg * off * np.sin(th)) for off in (30, 50) for sg in (1, -1)]
            gside = np.nanmedian(np.vstack(side), axis=0)
            kind = 'tunnel' if r.isTunnel else ('bridge' if r.isBridge else 'ground')
            if kind == 'bridge':
                hh = np.clip(run_mean(gc, 150) - gside, BRIDGE_MIN_CLEAR, 40)
                ee = gside + hh
            elif kind == 'tunnel':
                hh = np.zeros(len(d)) - 5
                ee = gc - 5
            else:
                hh = np.zeros(len(d))
                ee = run_mean(gc, 150)
            step = max(1, int(40 / STEP))
            idx = list(range(0, len(d), step))
            if idx[-1] != len(d) - 1:
                idx.append(len(d) - 1)
            xy, last = [], None
            for q in idx:
                x, y = int(round(d[q, 0])), int(round(d[q, 1]))
                xy += [x, y] if last is None else [x - last[0], y - last[1]]
                last = (x, y)
            o = {'osm': str(r.osm_id), 't': TCODE[kind], 'xy': xy, 'h': [int(round(hh[q] * 10)) for q in idx], 'e': [int(round(ee[q] * 10)) for q in idx]}
            ramps.append(o)
            all_items.append(('ramps', o, code))
log('匝道', len(ramps), '條（依 osm_id 去重）')


def xy_abs(o):
    a = np.asarray(o['xy'], float).reshape(-1, 2)
    return np.cumsum(a, axis=0)


# ------------------------------------------------------------------ 分檔：每個縣市一個檔
cd = json.load(open(f'{DATA}/counties.json'))
cpoly, cpoly0 = {}, {}
for c in cd['counties']:
    if c['name'] not in CFILE:
        continue
    g = shapely.unary_union([shapely.Polygon(r[0], r[1:]) for r in c['polygons']])
    cpoly[c['name']] = shapely.buffer(g, COUNTY_BUF)
    cpoly0[c['name']] = g
shapely.prepare(list(cpoly.values()))
shapely.prepare(list(cpoly0.values()))
docs = {n: {'sections': [], 'tails': [], 'pieces': [], 'ramps': [], 'tunnels': [], 'roads': set()} for n in cpoly}
nf_touch = defaultdict(set)    # 沒有門架的國道：碰到哪些縣市（整條放進每一個碰到的縣市檔）
item_cty = []
for kind, o, code in all_items:
    A = xy_abs(o)
    pts = shapely.points(A)
    hit = [n for n, g in cpoly.items() if shapely.intersects(g, pts).any()]
    item_cty.append(hit)
    if kind == 'pieces':   # 沒有門架的國道：真的進到縣界裡（不加緩衝）的縣市
        nf_touch[code].update(n for n, g in cpoly0.items() if shapely.intersects(g, pts).any())
for (kind, o, code), hit in zip(all_items, item_cty):
    if kind == 'pieces':
        hit = sorted(nf_touch[code])
    for n in hit:
        docs[n][kind].append(o)
        if kind != 'ramps':
            docs[n]['roads'].add(code)
for code, X in roads_out.items():
    for r in X['tunnels']:
        for n, D in docs.items():
            ids = {o['id'] for k in ('sections', 'tails', 'pieces') for o in D[k]}
            if set(r['secs']) & ids:
                D['tunnels'].append({k: v for k, v in r.items() if not k.startswith('_')})

P64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'


def penc(v):
    """整數列 → 字串（T16c 驗收後補修，不失真）：每個數先 zigzag（0,-1,1,-2…→0,1,2,3…），再每 5 位元一個字（有下一個字就加 32），字母表＝base64url。
    小的數（−16～15）只要 1 個字；JSON 的「-23,」要 4 個字。頁面讀檔時還原（fwDec）。"""
    out = []
    for x in v:
        x = int(x)
        z = (x << 1) if x >= 0 else ((-x) << 1) - 1
        while z >= 32:
            out.append(P64[(z & 31) | 32])
            z >>= 5
        out.append(P64[z])
    return ''.join(out)


def pdec(t):
    out, z, sh = [], 0, 0
    for ch in t:
        c = P64.index(ch)
        z |= (c & 31) << sh
        if c & 32:
            sh += 5
            continue
        out.append((z >> 1) if not (z & 1) else -((z + 1) >> 1))
        z, sh = 0, 0
    return out


def hyp(dx, dy):
    """和頁面 Math.round(Math.hypot(dx, dy)) 相同（整數座標的距離不會剛好落在 .5）"""
    return int(math.floor(math.hypot(dx, dy) + 0.5))


def zrle(v):
    """0 連續出現時寫成 [0, 又多幾個 0]；其他照寫（h 與 sd 的差大多是 0）"""
    r, i = [], 0
    while i < len(v):
        if v[i] == 0:
            j = i
            while j + 1 < len(v) and v[j + 1] == 0:
                j += 1
            r += [0, j - i]
            i = j + 1
        else:
            r.append(v[i])
            i += 1
    return r


def zunrle(r):
    v, i = [], 0
    while i < len(r):
        if r[i] == 0:
            v += [0] * (r[i + 1] + 1)
            i += 2
        else:
            v.append(r[i])
            i += 1
    return v


def rle(v):
    r = []
    for x in v:
        if r and r[-2] == x:
            r[-1] += 1
        else:
            r += [x, 1]
    return r


def enc(o, ramp=False):
    """寫檔前縮小（不失真）。T16c：sd、e、h 存差、t、l 存 [值, 連續幾個, …]；
    T16c 驗收後補修：再把每一列整數寫成一個字串（penc），sd 改存「和前一點的差 − 兩點直線距離（四捨五入）」，大多是 0；
    n 由 xy 的長度還原；匝道不存頁面沒用到的 e 與 OSM 編號。頁面讀檔時還原（fwXY）。"""
    o = dict(o)
    xy = o.pop('xy')
    o['xyP'] = penc(xy)
    n = len(xy) // 2
    if 'n' in o:
        assert o.pop('n') == n
    if 'sd' in o:
        v = o.pop('sd')
        r = [v[0]] + [(v[i] - v[i - 1]) - hyp(xy[2 * i], xy[2 * i + 1]) for i in range(1, len(v))]
        o['sdZ'] = penc(zrle(r))
    if ramp:
        o.pop('e', None)
        o.pop('osm', None)
    for k in ('e', 'h'):
        if k in o:
            v = o.pop(k)
            D = [v[0]] + [v[i] - v[i - 1] for i in range(1, len(v))] if v else []
            if k == 'h':
                o['hZ'] = penc(zrle(D))
            else:
                o['eP'] = penc(D)
    if ramp and o.get('t') == 0:
        o.pop('t')
    for k in ('t', 'l'):
        if k in o and isinstance(o[k], list):
            o[k + 'P'] = penc(rle(o.pop(k)))
    o.pop('lanesEstShare', None)
    return o


def dec_check(o, e):
    """自己解回來，和原本的每一列比（不失真的證據）"""
    xy = pdec(e['xyP'])
    assert xy == list(o['xy']), 'xy'
    if 'sd' in o:
        r = zunrle(pdec(e['sdZ']))
        sd = [r[0]]
        for i in range(1, len(r)):
            sd.append(sd[-1] + hyp(xy[2 * i], xy[2 * i + 1]) + r[i])
        assert sd == list(o['sd']), 'sd'
    for k in ('e', 'h'):
        if k + 'P' in e or k + 'Z' in e:
            D = pdec(e[k + 'P']) if k + 'P' in e else zunrle(pdec(e[k + 'Z']))
            v = list(np.cumsum(D)) if D else []
            assert [int(x) for x in v] == list(o[k]), k
    for k in ('t', 'l'):
        if k + 'P' in e:
            R = pdec(e[k + 'P'])
            v = [R[j] for j in range(0, len(R), 2) for _ in range(R[j + 1])]
            assert v == list(o[k]), k


TUN_KEEP = ('road', 'name', 'dir', 'lenModelM', 'secs', 'portals')   # 頁面用得到的；其他（深度、OSM 長度、洞口高程）寫在 build_evidence.json


def enc_tun(r):
    t = {k: r[k] for k in TUN_KEEP if k in r}
    t['portals'] = [{k: p[k] for k in ('end', 'x', 'y', 'osm') if k in p} for p in r.get('portals', [])]
    return t


os.makedirs(OUTD, exist_ok=True)
os.makedirs(EVID, exist_ok=True)
files = {}
tot_b = tot_gz = 0
N_CHECKED = [0]
for n, D in docs.items():
    if not (D['sections'] or D['pieces'] or D['tails']):
        continue
    doc = {'county': n, 'roads': sorted(D['roads']), 'sections': [enc(o) for o in D['sections']], 'tails': [enc(o) for o in D['tails']], 'pieces': [enc(o) for o in D['pieces']],
           'ramps': [enc(o, True) for o in D['ramps']], 'tunnels': [enc_tun(r) for r in D['tunnels']]}
    for k in ('sections', 'tails', 'pieces', 'ramps'):
        for o, e in zip(D[k], doc[k]):
            dec_check({kk: vv for kk, vv in o.items() if not (k == 'ramps' and kk == 'e')}, e)
            N_CHECKED[0] += 1
    txt = json.dumps(doc, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    fn = CFILE[n] + '.json'
    open(f'{OUTD}/{fn}', 'wb').write(txt)
    gz = len(gzip.compress(txt, 9))
    files[n] = {'file': fn, 'bytes': len(txt), 'gzipBytes': gz, 'roads': doc['roads'], 'sections': len(D['sections']), 'tails': len(D['tails']), 'pieces': len(D['pieces']),
                'ramps': len(D['ramps']), 'tunnels': len(D['tunnels'])}
    tot_b += len(txt)
    tot_gz += gz
    log('檔', n, fn, len(txt) // 1024, 'KB（gzip', gz // 1024, 'KB）', doc['roads'])
uniq_b = len(json.dumps({'s': [enc(o, k == 'ramps') for k, o, c in all_items]}, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
log('解回來逐列比對：', N_CHECKED[0], '個物件，全部相同')
log('縣市檔合計', tot_b // 1024, 'KB（gzip', tot_gz // 1024, 'KB）；不重複的話約', uniq_b // 1024, 'KB')

index = {
    'what': '國道立體模型（T16、T16c）的路面資料索引：每個縣市一個檔（files），頁面打開縣市才讀那個縣市的檔',
    'source': 'OpenStreetMap（Geofabrik taiwan-latest，2026-11-07，ODbL）的 motorway／motorway_link 標籤（bridge、tunnel、lanes、名稱）；'
              '有門架的國道中心線＝network.json（高公局 eTag 門架對線形）；沒有門架的國道中心線＝OSM 的線；地形＝內政部 20 公尺 DSM（2025，含地表物）',
    'crs': 'EPSG:3826',
    'encoding': '縣市檔裡每一列整數寫成一個字串（xyP、sdZ、eP、hZ、tP、lP；zigzag 後每 5 位元一個 base64url 字，有下一個字就加 32；名字結尾是 Z 的，0 連續出現寫成 [0, 又多幾個 0]）。匝道沒寫 t 的是 0。'
                'xy：第一點原值、之後和前一點的差；e、h：第一點原值、之後和前一點的差；sd：第一點原值、之後是「和前一點的差 − 兩點直線距離（四捨五入）」；'
                't、l：[值, 連續幾個, …]；n＝xy 的點數。頁面讀檔時還原成 xy、sd、e、h、t、l、n（不失真，建置時已解回來逐列比過）',
    'units': {'xy': '公尺，第一點絕對座標、之後是和前一點的差', 'e': '路面高程（推算），分米', 'h': '離地高度（推算），分米；橋與路堤為正、隧道為負（路面在地形下多深）、一般路段 0',
              't': '型態 0 一般路段 1 橋（OSM 標的）2 隧道（OSM 標的）3 路堤或高架（推算：沒標橋但路面比兩側地面高 8 公尺以上）',
              'l': '這一點的車道數（OSM），0＝沒標，用 lanesMed', 'sd': '從起點沿中心線的距離（公尺）'},
    'rules': [
        f'有門架的國道（國 1、國 1 高架、國 3、國 3 甲、國 5）：中心線沿用 network.json 的路段（頁面一直用的同一條），每 {STEP:.0f} 公尺取一點；OSM 只用來標哪裡是橋、隧道與車道數：同國道、行車方向夾角小於 {DIR_MAX_DEG:.0f} 度、{MATCH_M:.0f} 公尺內最近的一條 OSM 路',
        '沒有門架的國道（國 2、2 甲、4、6、8、10）：中心線直接用 OSM 的 motorway 線，依行車方向接起來（分方向）；沒有車次',
        '國 1 平面與汐五、五楊高架：OSM 的 ref 都是 1，名稱含「五股楊梅高架」「汐止五股高架」的算高架，其他算平面；平面在高架 40 公尺內的點，地面改用中心與兩側 DSM 的最低值（中心線上的 DSM 可能是高架的橋面）；'
        f'高架的點在平面的點 {STACK_R:.0f} 公尺內時，路面至少比平面高 {STACK_M:.0f} 公尺（推算）',
        '門架路段在最後一個門架就結束、OSM 的主線還沒到頭的地方：照 OSM 的線接到主線盡頭（tails），只有路面、沒有車次',
        f'一般路段的路面高程：中心點的 DSM 先用 {SMOOTH_MED:.0f} 公尺的中位數濾掉跨越國道的橋與樹，再做 {SMOOTH_WIN:.0f} 公尺的平均；同方向相連的路段接成一條鏈一起算',
        '隧道：兩個洞口之間直線內插（路面在地形下面）；短橋：兩端橋台之間直線內插',
        f'長橋（超過 {LONG_BRIDGE:.0f} 公尺）：照平滑後的 DSM 走（DSM 含地表物，可能已含橋面），離兩側地面至少 {BRIDGE_MIN_CLEAR:.0f} 公尺；所有橋都至少離地 {BRIDGE_MIN_CLEAR:.0f} 公尺',
        f'坡度限制 {GRADE_MAX*100:.0f}%：前後來回掃到收斂',
        '兩側地面＝行車方向左右 35、60、90 公尺六個點的 DSM 中位數',
        f'沒標橋但路面比兩側地面高 {EMBANK_M:.0f} 公尺以上：當成路堤或高架（推算）；低 {CUT_M:.0f} 公尺以上：路塹，頁面上路面貼地（不在地形上挖洞）',
        f'寬度：每個方向 車道數 × {LANE_W} 公尺 ＋ 路肩 {SHOULDER_W} 公尺；OSM 沒標車道數的用同一條國道的中位數（記成估計）',
        '匝道：OSM motorway_link 離任一條國道主線 100 公尺內的，依 OSM 編號去重；高度只分橋（平滑 DSM 減兩側地面，5–40 公尺）與地面；沒有車次',
        '門架間直線的路段（network.json 標 straight-fallback、一成以上的取樣點離同國道 OSM 超過 60 公尺）：立體的中心線改走 OSM 的線（照行車方向的最短路，兩端仍是門架那一點）；2D 的線與車次不動（snapped）',
        '國 1、國 1 高架、國 3 甲的 tails：沿依行車方向接起來的 OSM 主線走到盡頭（沒有別的主線接在那一端的地方）',
        f'分檔：每個縣市一個檔；路段、匝道離縣市界 {COUNTY_BUF/1000:.1f} 公里內就放進那個縣市的檔（跨界的路兩邊的檔都有同一份，高度是同一次算的）；沒有門架的國道整條放進它碰到的每個縣市',
    ],
    'measured': '中心線位置（有門架的：network.json；沒有門架的與門架以外的 tails：OSM 的線）、哪裡是橋與隧道與名稱（OSM 標的）、車道數（OSM 有標的部分）',
    'inferred': '路面高程、離地高度、路堤與高架（沒標橋的部分）、沒標的車道數、國 1 高架和平面的高差、橋墩位置（頁面上等距排的示意）、隧道裡的線形（兩洞口之間沿中心線）',
    'notDone': '跨兩條國道的系統交流道連接路段（network.json 裡 03F>01F 這一類）不做立體，照舊畫線（國 1、國 1 高架、國 3 甲在門架以外的主線改由 tails 補上路面，沒有車次）；沒有 ref 的 motorway（高雄港聯外高架等）不做',
    'snapped': SNAPPED,
    'negativeControl': NEG_GROUND,
    'roads': {c: by_road[c]['stats'] for c in by_road},
    'files': files,
    'totalBytes': tot_b, 'totalGzipBytes': tot_gz,
}
txt = json.dumps(index, ensure_ascii=False, separators=(',', ':'))
open(f'{OUTD}/index.json', 'w').write(txt)
log('寫出索引', f'{OUTD}/index.json', len(txt.encode('utf-8')), 'bytes')
ev = {'roads': {c: {'stats': by_road[c]['stats'], 'tunnels': [{k: v for k, v in r.items() if not k.startswith('_')} for r in by_road[c]['tunnels']],
                    'bridges': [{k: v for k, v in r.items() if not k.startswith('_')} for r in by_road[c]['bridges'][:10]],
                    'embanks': [{k: v for k, v in r.items() if not k.startswith('_')} for r in sorted(by_road[c]['embanks'], key=lambda r: -r['lenModelM'])[:10]]} for c in by_road},
      'files': files, 'log': LOG}
json.dump(ev, open(f'{EVID}/build_evidence.json', 'w'), ensure_ascii=False, indent=1)
open(f'{EVID}/build_log.txt', 'w').write('\n'.join(LOG) + '\n')
log('完成', round(time.time() - T0, 1), '秒')
