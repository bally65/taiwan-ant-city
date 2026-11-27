"""B6b：火車照時刻表走（T33）、風（T23 的風這一半）、災害潛勢（T24）轉成頁面用的小檔。只用 Python 標準函式庫。

輸入（只讀）：
  theory_layer/staging/T33/stations.json、trains.json、station_hours.json   臺鐵 2026-11-23（週一）一天的時刻表（staging 已核對）
  taiwan_3d/data/lines.json                                                 頁面既有的臺鐵線（國土測繪中心）與車站點：火車沿這些線走
  theory_layer/staging/T23/wind_stations.json                               中央氣象署 O-A0001-001 一次下載的快照（2026-11-20 21:00）
  theory_layer/staging/T24/debris_streams.json、debris_town.json、debris_impact_grid1km.json、liq_tainan_town.json、liq_tainan_grid1km.json
輸出（打開開關才讀）：
  taiwan_3d/data/t33/tt.json      車站（頁面座標、這一天停靠幾班、每小時順逆班數）、每班車的停靠、站與站之間沿線的路徑
  taiwan_3d/data/t23/wind.json    測站位置（EPSG:3826 整數公尺）、風向、風速
  taiwan_3d/data/t24/hazard.json  土石流潛勢溪流的線（不帶鄉鎮、等級、編號）、影響範圍 1 公里格、臺南液化 1 公里格、鄉鎮合計

主代理的決定（2026-11-21）：土石流溪流的線不帶風險等級；頁面不顯示每個鄉鎮各等級幾條（核對筆記：能拿來反推已塗掉的數字）。
鄉鎮只放 staging 說明允許的合計：溪流總條數（少於 10 照 null）、影響範圍面積與占鄉鎮面積 %；臺南液化只放各級占鄉鎮面積 % 與涵蓋 %（面積，不是計數）。
建物棟數、建物比例都不放（是建物不是人，而且各縣市 OSM 完整度不一）。

用法（在 game_proto/ 底下）：
  /usr/bin/python3 -I taiwan_3d/build_b6b.py [--out 輸出資料夾（底下會有 t33/、t23/、t24/）]
跑兩次輸出要相同（cmp）。
"""
import json, math, os, sys, heapq, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
GP = os.path.dirname(HERE)
ST = os.path.join(GP, 'theory_layer', 'staging')
LINES = os.path.join(HERE, 'data', 'lines.json')
HOUSING = os.path.join(HERE, 'data', 'housing.json')
OUT = os.path.join(HERE, 'data')
if '--out' in sys.argv:
    OUT = sys.argv[sys.argv.index('--out') + 1]
LOG = []


def sha12(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()[:12]


def load(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def dump(sub, name, obj):
    d = os.path.join(OUT, sub)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
        f.write('\n')
    return p


def fail(msg):
    sys.stderr.write('停：' + msg + '\n')
    sys.exit(1)


# ---------- WGS84 → TWD97 TM2（EPSG:3826）；抄自 build_b6a.py（staging/T29 的公式，核對筆記驗過）
A = 6378137.0
F = 1 / 298.257222101
K0 = 0.9999
LON0 = math.radians(121.0)
E0 = 250000.0
E2 = F * (2 - F)
EP2 = E2 / (1 - E2)


def _m(phi):
    e4, e6 = E2 * E2, E2 ** 3
    return A * ((1 - E2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
                - (3 * E2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * math.sin(2 * phi)
                + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
                - (35 * e6 / 3072) * math.sin(6 * phi))


def tm2(lon, lat):
    phi, lam = math.radians(lat), math.radians(lon)
    s, c = math.sin(phi), math.cos(phi)
    n = A / math.sqrt(1 - E2 * s * s)
    t = math.tan(phi) ** 2
    cc = EP2 * c * c
    aa = (lam - LON0) * c
    x = E0 + K0 * n * (aa + (1 - t + cc) * aa ** 3 / 6
                       + (5 - 18 * t + t * t + 72 * cc - 58 * EP2) * aa ** 5 / 120)
    y = K0 * (_m(phi) + n * math.tan(phi) * (aa * aa / 2 + (5 - t + 9 * cc + 4 * cc * cc) * aa ** 4 / 24
                                              + (61 - 58 * t + t * t + 600 * cc - 330 * EP2) * aa ** 6 / 720))
    return x, y


def enc(pts):
    """[[x,y],...] 整數公尺 → [x0,y0,dx1,dy1,...]"""
    o, px, py = [], 0, 0
    for i, (x, y) in enumerate(pts):
        x, y = int(round(x)), int(round(y))
        if i == 0:
            o += [x, y]
        else:
            o += [x - px, y - py]
        px, py = x, y
    return o


def dp(pts, tol):
    """Douglas-Peucker（公尺）"""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    st = [(0, len(pts) - 1)]
    while st:
        a, b = st.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        best, bi = -1, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if L2 == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L2))
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            if d > best:
                best, bi = d, i
        if best > tol:
            keep[bi] = True
            st += [(a, bi), (bi, b)]
    return [p for p, k in zip(pts, keep) if k]


# ================= T33 火車 =================
EXCL = {'五堵貨場', '舊山線', '臺中臨港線', '花蓮臨港線'}   # 貨運、觀光、已停用的線：照時刻表走的客運車不走
CLS = {'山線': 'M', '海線': 'C', '成追線': 'X'}
FORBID = {0: {'X'}, 1: {'C', 'X'}, 2: {'M', 'X'}, 3: set(), 4: set()}   # 經由（手冊代碼）：山線車少走海線、海線車少走山線；不經過山海線的少走成追
PEN = 6.0       # 不該走的線不是禁止，是長度算 6 倍（追分—彰化這一小段在 lines.json 標成山線，海線車也要走）
DENS = 50.0     # 線先每 50 公尺插一點，車站投到最近的點
JOIN = 30.0     # 線的端點離別的線 30 公尺內就接起來


def build_t33():
    S = load(os.path.join(ST, 'T33', 'stations.json'))
    T = load(os.path.join(ST, 'T33', 'trains.json'))
    H = load(os.path.join(ST, 'T33', 'station_hours.json'))
    L = load(LINES)
    st = S['stations']
    code_i = {s['code']: i for i, s in enumerate(st)}
    # 頁面的臺鐵站點（車站座標用頁面這一份，畫面上才會對齊）
    page = {}
    for s in L['stations']:
        if s['sys'] == 'TRA':
            page.setdefault(s['name'], (s['x'], s['y']))
    sxy, how = [], []
    for s in st:
        nm = s['pageName']
        if nm and nm in page:
            sxy.append(page[nm]); how.append('頁面站點')
        elif s['code'] == '1001' and '臺北站' in page:
            sxy.append(page['臺北站']); how.append('同臺北站')
        else:
            x, y = tm2(s['lon'], s['lat'])
            sxy.append((x, y)); how.append('車站基本資料座標')
    # ---- 線 → 圖
    nodes, nid = [], {}
    adj = []

    def node(x, y):
        k = (int(round(x)), int(round(y)))
        if k in nid:
            return nid[k]
        nid[k] = len(nodes)
        nodes.append(k)
        adj.append([])
        return nid[k]

    def edge(a, b, c):
        if a == b:
            return
        d = math.dist(nodes[a], nodes[b])
        adj[a].append((b, d, c))
        adj[b].append((a, d, c))
    ends = []
    nEdge = 0
    for l in L['tra']:
        if l['name'] in EXCL:
            continue
        c = CLS.get(l['name'], '')
        for p in l['paths']:
            prev = None
            for i in range(len(p)):
                if i == 0:
                    prev = node(*p[0]); ends.append(prev); continue
                x0, y0 = p[i - 1]
                x1, y1 = p[i]
                n = max(1, int(math.ceil(math.dist((x0, y0), (x1, y1)) / DENS)))
                for k in range(1, n + 1):
                    cur = node(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n)
                    edge(prev, cur, c); nEdge += 1
                    prev = cur
            ends.append(prev)
    # 端點接到附近別的點（格子索引）
    G = {}
    for i, (x, y) in enumerate(nodes):
        G.setdefault((x // 100, y // 100), []).append(i)

    def near(x, y, r):
        out = []
        for gx in range(int(x - r) // 100, int(x + r) // 100 + 1):
            for gy in range(int(y - r) // 100, int(y + r) // 100 + 1):
                for j in G.get((gx, gy), []):
                    d = math.dist((x, y), nodes[j])
                    if d <= r:
                        out.append((d, j))
        return sorted(out)
    nJoin = 0
    for e in sorted(set(ends)):
        x, y = nodes[e]
        nb = set(b for b, _, _ in adj[e])
        for d, j in near(x, y, JOIN):
            if j != e and j not in nb:
                edge(e, j, ''); nJoin += 1
                break
    # 車站投到最近的點
    snap, snapM = [], []
    for (x, y) in sxy:
        nn = near(x, y, 400)
        if not nn:
            nn = sorted((math.dist((x, y), nodes[j]), j) for j in range(len(nodes)))[:1]
        snap.append(nn[0][1]); snapM.append(round(nn[0][0], 1))

    def route(a, b, forb):
        s, t = snap[a], snap[b]
        if s == t:
            return [nodes[s]], 0.0
        dist = {s: 0.0}
        prev = {}
        pq = [(0.0, s)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == t:
                break
            if d > dist.get(u, 1e18):
                continue
            for v, w, c in adj[u]:
                nd = d + (w * PEN if (c and c in forb) else w)
                if nd < dist.get(v, 1e18):
                    dist[v] = nd; prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if t not in dist:
            return None, None
        path = [t]
        while path[-1] != s:
            path.append(prev[path[-1]])
        path.reverse()
        return [nodes[i] for i in path], sum(math.dist(nodes[path[i]], nodes[path[i + 1]]) for i in range(len(path) - 1))
    paths, pidx = [], {}
    stats = {'pairs': 0, 'straight': [], 'detour': []}
    trains_out = []
    for tr in T['trains']:
        no, car, typ, dr, line, ev, stops = tr
        segs = []
        st_i = stops[0::3]
        for k in range(len(st_i) - 1):
            a, b = st_i[k], st_i[k + 1]
            forb = FORBID.get(line, set())
            key = (min(a, b), max(a, b), ''.join(sorted(forb)))
            if key not in pidx:
                pts, d = route(key[0], key[1], forb)
                flag = 0
                if pts is None:
                    pts = [sxy[key[0]], sxy[key[1]]]; flag = 1
                    stats['straight'].append(st[key[0]]['name'] + '—' + st[key[1]]['name'])
                else:
                    # 頭尾換成車站本身的點（投影差幾十公尺）
                    pts = [sxy[key[0]]] + pts + [sxy[key[1]]]
                    cr = math.dist(sxy[key[0]], sxy[key[1]])
                    if cr > 2000 and d / cr > 1.8:
                        stats['detour'].append([st[key[0]]['name'], st[key[1]]['name'], round(d / 1000, 1), round(cr / 1000, 1)])
                pts = dp(pts, 15.0)
                pidx[key] = len(paths)
                paths.append([flag] + enc(pts))
                stats['pairs'] += 1
            pi = pidx[key]
            segs.append(pi * 2 + (1 if a > b else 0))
        trains_out.append([no, car, dr, line, stops, segs])
    # 車站：這一天停靠幾班（只算 11-23 的 0–23 時；staging 已算好）、每小時順逆
    hrs = H['hours']
    sts = []
    for i, s in enumerate(st):
        h = hrs.get(s['code'])
        if h is None:
            fail('station_hours 沒有站 ' + s['code'])
        flat = [v for pr in h for v in pr]
        x, y = sxy[i]
        sts.append([s['code'], s['name'], int(round(x)), int(round(y)), s['town'], sum(flat), flat])
    m = T['meta']
    car = m['代碼']['車種']
    groups = ['自強', '莒光', '區間快', '區間', '普通', '代碼表沒有']
    for k, v in car.items():
        if v['group'] not in groups:
            fail('車種組不在清單：' + v['group'])
    meta = {
        '來源機關': m['來源機關'], '資料集': m['資料集'],
        '資料時間': m['資料時間'], '說法': '照 2026-11-23 的時刻表畫的位置，不是實際位置；誤點、停駛、臨時加班車不會反映；沒有高鐵、捷運的資料',
        '時間單位': '到站＝2026-11-23 00:00 起第幾個 30 秒（>2880 是跨到 11-24）；停留＝幾個 30 秒',
        '車站座標': '頁面 lines.json 的臺鐵站點（國土測繪中心）；對不到的用車站基本資料的座標換算',
        '路徑': '站與站之間沿頁面 lines.json 的臺鐵線找最短的一條；山線車不走海線、海線車不走山線；不走貨場、舊山線、臨港線；每 50 公尺插點、端點 30 公尺內接起來、15 公尺簡化。這是推算：車在站間不是等速，頁面照時間比例內插',
        '停靠班數': 'station_hours.json：中途站用開車時刻、終點站用到站時刻歸小時；只算 11-23 的 0–23 時（82 個跨日停靠沒算）',
        '塗掉幾格': 0, '塗掉的說明': '單位是公開時刻表上的班次，不是人、交易或單一事業（staging 判斷，頁面組沿用）',
        'groups': groups, 'car': {k: [v['name'], groups.index(v['group'])] for k, v in car.items()},
        'dir': {'1': '順行', '2': '逆行'}, 'line': m['代碼']['經由'],
        'stationFields': ['code', 'name', 'x', 'y', 'town', 'dayStops', 'hours24x[順,逆]'],
        'trainFields': ['車次', '車種代碼', '方向', '經由', '停靠[站序號,到站,停留,…]', '段[路徑序號*2+反向]'],
        'pathFields': '[直線代替(1)或沿線(0), x0, y0, dx1, dy1, …]（EPSG:3826 整數公尺）',
        'check': {'nodes': len(nodes), 'edges': nEdge, 'joins': nJoin, 'pairs': stats['pairs'], 'straightPairs': stats['straight'],
                  'detourPairs(沿線距離比直線長 1.8 倍以上)': stats['detour'],
                  'snapMaxM': max(snapM), 'snapOver100m': [[st[i]['name'], snapM[i]] for i in range(len(st)) if snapM[i] > 100],
                  'stationXY': {h_: how.count(h_) for h_ in sorted(set(how))}},
        'srcSha12': {'trains.json': sha12(os.path.join(ST, 'T33', 'trains.json')), 'stations.json': sha12(os.path.join(ST, 'T33', 'stations.json')),
                     'station_hours.json': sha12(os.path.join(ST, 'T33', 'station_hours.json')), 'lines.json': sha12(LINES)}}
    LOG.append('T33 站 %d、班 %d、路徑 %d、直線代替 %d、繞遠 %d、投影最遠 %.1f m' % (len(sts), len(trains_out), len(paths), len(stats['straight']), len(stats['detour']), max(snapM)))
    return dump('t33', 'tt.json', {'meta': meta, 'stations': sts, 'trains': trains_out, 'paths': paths})


# ================= T23 風 =================
def build_t23():
    W = load(os.path.join(ST, 'T23', 'wind_stations.json'))
    m = W['meta']
    cols = ['id', 'name', 'key', 'towncode', 'lon', 'lat', 'alt', 'dir', 'spd', 'gust']
    rows, skip = [], []
    for r in W['rows']:
        d = dict(zip(cols, r))
        # 頁面地圖是臺灣本島與澎湖：金門、馬祖、東沙、南沙不畫
        if d['lon'] < 119.25 or d['lat'] > 25.65 or d['lat'] < 21.8:
            skip.append(d['name']); continue
        x, y = tm2(d['lon'], d['lat'])
        rows.append([d['name'], d['key'], int(round(x)), int(round(y)), d['dir'], d['spd']])
    meta = {'來源機關': '交通部中央氣象署', '資料集': '自動氣象站觀測（O-A0001-001）', '資料時刻': '2026-11-20 21:00（+08:00）',
            '說法': '示範：一次下載的快照，是 2026-11-20 21:00 的讀數，不是現在，也不是預報',
            '單位': {'dir': '度，風吹來的方向（0／360＝北；風速大於 0、風向 0 的站當成北風，官方說明沒看）', 'spd': '公尺／秒'},
            'fields': ['name', 'key（頁面鄉鎮鍵）', 'x', 'y（EPSG:3826 整數公尺）', 'dir', 'spd'],
            '缺值': 'dir、spd 為 null：這個時刻沒有讀數', '不畫': skip, '塗掉幾格': 0,
            '空氣品質': '這裡沒有資料（環境部的開放資料要金鑰，沒有申請）',
            'srcSha12': sha12(os.path.join(ST, 'T23', 'wind_stations.json'))}
    LOG.append('T23 站 %d（不畫 %d：%s）' % (len(rows), len(skip), '、'.join(skip)))
    return dump('t23', 'wind.json', {'meta': meta, 'rows': rows})


# ================= T24 災害潛勢 =================
def cell_center(lon, lat):
    x, y = tm2(lon, lat)
    cx, cy = math.floor(x / 1000) * 1000 + 500, math.floor(y / 1000) * 1000 + 500
    if abs(cx - x) > 5 or abs(cy - y) > 5:
        fail('1 公里格中心換回 TM2 離格中心超過 5 公尺：%.1f %.1f' % (x, y))
    return int(cx), int(cy)


def build_t24():
    D = load(os.path.join(ST, 'T24', 'debris_streams.json'))
    DT = load(os.path.join(ST, 'T24', 'debris_town.json'))
    DG = load(os.path.join(ST, 'T24', 'debris_impact_grid1km.json'))
    LT = load(os.path.join(ST, 'T24', 'liq_tainan_town.json'))
    LG = load(os.path.join(ST, 'T24', 'liq_tainan_grid1km.json'))
    # 溪流線：只留幾何（不帶編號、鄉鎮、等級、類型、長度）；排序照位置，不照編號
    segs = []
    for r in D['rows']:
        for a in r[5]:
            lon, lat, P = 0, 0, []
            for i in range(0, len(a), 2):
                lon += a[i]; lat += a[i + 1]
                P.append(tm2(lon / 1e5, lat / 1e5))
            if len(P) >= 2:
                segs.append(P)
    segs.sort(key=lambda P: (round(P[0][0]), round(P[0][1]), len(P)))
    lines = [enc(P) for P in segs]
    grid_d = sorted([list(cell_center(r[0], r[1])) + [round(r[2], 3)] for r in DG['rows']])
    grid_l = sorted([list(cell_center(r[0], r[1])) + [round(r[2], 3), round(r[3], 3), round(r[4], 3)] for r in LG['rows']])
    # 鄉鎮合計：溪流總條數（staging 已塗）、影響範圍面積與 %
    town_d = sorted([[r[0], r[2], r[5], r[6]] for r in DT['rows']])
    town_l = sorted([[r[0], r[5], r[4][0] if r[4] else None, r[4][1] if r[4] else None, r[4][2] if r[4] else None] for r in LT['rows']])
    for t in town_d:
        if t[1] is not None and t[1] < 10:
            fail('溪流條數少於 10 沒塗：' + t[0])
    meta = {
        'debris': {'來源機關': '農業部', '資料集': ['115 年度土石流潛勢溪流（data.gov.tw 176524）', '115 年度土石流影響範圍（data.gov.tw 176526）'], '資料時間': '115 年度版（檔名日期 2026-01-26）',
                   '說法': '官方公告的評估範圍，畫的是調查當時認定的範圍；不表示一定會發生，不是即時資料，也不是警示',
                   'lines': '溪流的線（staging 已 30 公尺簡化），EPSG:3826 整數公尺、差分；不帶編號、鄉鎮、風險等級、類型（主代理決定：等級不上頁面）',
                   'grid': '[x, y, frac]：TWD97 TM2 1 公里格中心，frac＝格內落在影響範圍的面積比例；原始影響範圍面不輸出',
                   'town': '[key, 溪流總條數（少於 10 為 null）, 影響範圍面積（平方公里）, 占鄉鎮面積 %]；各等級條數、建物棟數不放',
                   'srcSha12': [sha12(os.path.join(ST, 'T24', f)) for f in ('debris_streams.json', 'debris_town.json', 'debris_impact_grid1km.json')]},
        'liq': {'來源機關': '臺南市政府', '資料集': '土壤液化潛勢圖資（臺南，data.gov.tw 100221）', '資料時間': 'zip 內檔案時間 2025-11-28；圖資產製年份檔內沒寫',
                '說法': '假設情境（設計地震）下的官方分級；1:25,000 初級潛勢圖，請勿用於個案工程規劃設計（官方原文）；不表示一定會發生',
                'grid': '[x, y, 高, 中, 低]：1 公里格內各級占格面積比例',
                'town': '[key, 有分級的面積占鄉鎮 %, 高 %, 中 %, 低 %]（占鄉鎮面積；沒涵蓋為 null，不是 0）；建物棟數不放',
                '涵蓋': '只涵蓋臺南中南部 20 區；臺南北部與其他縣市這裡沒有資料，不代表沒有',
                'srcSha12': [sha12(os.path.join(ST, 'T24', f)) for f in ('liq_tainan_town.json', 'liq_tainan_grid1km.json')]},
        '塗掉幾格': '照 staging：溪流總條數少於 10 的鄉鎮為 null；其他放的是面積，不是計數'}
    LOG.append('T24 溪流線段 %d、土石流格 %d、液化格 %d、土石流鄉鎮 %d、液化區 %d' % (len(lines), len(grid_d), len(grid_l), len(town_d), len(town_l)))
    return dump('t24', 'hazard.json', {'meta': meta, 'lines': lines, 'dgrid': grid_d, 'lgrid': grid_l, 'dtown': town_d, 'ltown': town_l})


if __name__ == '__main__':
    ps = [build_t33(), build_t23(), build_t24()]
    for p in ps:
        LOG.append('%s %d B' % (os.path.relpath(p, OUT), os.path.getsize(p)))
    print('\n'.join(LOG))
