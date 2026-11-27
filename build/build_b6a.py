"""B6a 白天與晚上的人（T27）＋覆蓋檢視（T29）：轉成頁面用的小檔。只用 Python 標準函式庫。

輸入（只讀）：
  theory_layer/staging/T27/t27_day_night.json  內政部統計處 日間活動人口（兩版）、夜間停留人口（電信信令推估，109 年 11 月），
                                               加本機倉庫戶籍人口 11212；staging 已對好頁面鄉鎮鍵、已塗掉少於 10 的格子
  taiwan_3d/data/t20c/hubs.json                頁面已有的車站點（國土測繪中心；系統 0 高鐵、1 臺鐵、2 捷運）
  taiwan_3d/data/rain/gauges_demo.json         頁面已有的自動雨量站位置（中央氣象署 O-A0002-001，2026-11-18 那一次回報的站）
  taiwan_3d/data/housing.json                  只用來確認鄉鎮 key
輸出：
  taiwan_3d/data/t27/day_night.json  每個鄉鎮：平日／假日的白天、晚上推估人數（兩版）、戶籍、比值（「白天與晚上的人」鏡頭讀）
  taiwan_3d/data/t29/points.json     覆蓋檢視用的點（EPSG:3826 整數公尺）（抽屜「覆蓋檢視」讀）

照 staging/T27/說明.md 與 _核對/人.md：數字照抄，不重算；比值 r1、r2 照抄；null 照留（烏坵鄉）；不把塗掉的格子算回來。
T29 的臺北市最小統計區（staging/T29）沒有人口表，這一輪不用（不做圈內人數）。

用法（在 game_proto/ 底下）：
  /usr/bin/python3 -I taiwan_3d/build_b6a.py [--out 輸出資料夾（底下會有 t27/、t29/）]
跑兩次輸出要相同（cmp）。
"""
import json, math, os, sys, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
GP = os.path.dirname(HERE)
ST27 = os.path.join(GP, 'theory_layer', 'staging', 'T27', 't27_day_night.json')
HUBS = os.path.join(HERE, 'data', 't20c', 'hubs.json')
GAUGE = os.path.join(HERE, 'data', 'rain', 'gauges_demo.json')
HOUSING = os.path.join(HERE, 'data', 'housing.json')
OUT = os.path.join(HERE, 'data')
if '--out' in sys.argv:
    OUT = sys.argv[sys.argv.index('--out') + 1]


def sha12(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()[:12]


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


# ---------- WGS84 → TWD97 TM2（EPSG:3826）；公式抄自 staging/T29/build_t29.py 的 wgs84_to_tm2（核對筆記用另一套方法驗過）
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


def wgs84_to_tm2(lon, lat):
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


def t27_gap(g):
    # 已知缺口裡寫了全國總和的精確範圍；頁面檔改成約數
    if '23,867,910' in g:
        g2 = g.replace('三檔 14 個時段欄的全國總和都在 23,867,910 到 23,867,926 之間（最大差 16 人）',
                       '三檔 14 個時段欄的全國總和都約 2,386.8 萬人，彼此相差不到 20 人')
        if g2 == g or '23,867' in g2:
            fail('已知缺口的全國總和那句和預期不同，沒換掉')
        return g2
    return g


def build_t27():
    j = json.load(open(ST27, encoding='utf-8'))
    cols = j['meta']['cols']
    ix = {c: i for i, c in enumerate(cols)}
    keys = set(t['key'] for t in json.load(open(HOUSING, encoding='utf-8'))['towns'])
    want = ['n_wd', 'd1_wd', 'd2_wd', 'n_we', 'd1_we', 'd2_we', 'hh', 'r1', 'r2']
    towns = {}
    for r in j['rows']:
        k = r[ix['key']]
        if k in towns:
            fail('鄉鎮 key 重複：' + k)
        v = [r[ix[c]] for c in want]
        for c, x in zip(want, v):
            if x is not None and c not in ('r1', 'r2') and (not isinstance(x, int) or x < 10):
                fail('%s %s 不是 10 以上的整數：%r（staging 應該已塗掉）' % (k, c, x))
        towns[k] = v
    if len(towns) != 365:
        fail('鄉鎮數不是 365：%d' % len(towns))
    if keys is not None and keys != set(towns):
        fail('鄉鎮 key 和 housing.json 不同')
    nulls = sum(1 for v in towns.values() for x in v[:6] if x is None)
    m = j['meta']
    meta = {
        'card': 'T27', 'built_by': 'taiwan_3d/build_b6a.py', 'from': 'theory_layer/staging/T27/t27_day_night.json',
        'from_sha12': sha12(ST27),
        '標記': m['標記'],
        '來源': m['來源'],
        '資料時間': '民國 109 年 11 月（2020-11）這一期；三檔的資料時間欄都是 109Y11M',
        '單位': '人（推估人數）；比值無單位',
        'cols': want,
        'cols說明': ['平日晚上（夜間停留）', '版1 平日白天（日間活動，原檔的日間欄）', '版2 平日白天', '假日晚上', '版1 假日白天', '版2 假日白天',
                   '戶籍人口 112 年 12 月', '版1 平日白天÷平日晚上（staging 照抄，小數 3 位）', '版2 同上'],
        # B6a 驗收後補修：頁面檔不放各欄全國總和、不寫塗掉格子的原值，免得用總數倒推回來
        '遮罩': {'門檻': m['遮罩']['門檻'], '塗掉格數': m['遮罩']['塗掉格數'],
               '說明': '金門縣烏坵鄉三檔各時段都少於 10，不顯示、不當 0；戶籍人口有數字'},
        '塗掉格數_這個檔': nulls,
        '已知缺口': [t27_gap(g) for g in m['已知缺口']],
        '注意': m['注意'],
        '全國總和': '頁面檔不放各欄全國總和（放了可以減出塗掉的格子）；各時段都約 2,386.8 萬人，彼此相差不到 20 人',
    }
    return {'meta': meta, 'towns': towns}


def build_t29():
    h = json.load(open(HUBS, encoding='utf-8'))
    g = json.load(open(GAUGE, encoding='utf-8'))
    st = {0: [], 1: [], 2: []}
    for s in h['stations']:
        st[s[1]].append([int(s[2]), int(s[3])])
    fi = g['fields']
    ilon, ilat = fi.index('lon'), fi.index('lat')
    rain = []
    for s in g['st']:
        lon, lat = s[ilon], s[ilat]
        if lon is None or lat is None:
            continue
        if lon < 117.5 or lat < 21.0:   # 東沙島、南沙島：頁面不畫（和其他鏡頭同一條規則）
            continue
        x, y = wgs84_to_tm2(lon, lat)
        rain.append([int(round(x)), int(round(y))])
    for a in list(st.values()) + [rain]:
        a.sort()
    cats = [
        {'k': 'tra', 'nm': '臺鐵車站', 'r': 1000, 'src': '國土測繪中心車站點（頁面 data/t20c/hubs.json，系統＝臺鐵）', 'pts': st[1]},
        {'k': 'hsr', 'nm': '高鐵車站', 'r': 5000, 'src': '國土測繪中心車站點（頁面 data/t20c/hubs.json，系統＝高鐵）', 'pts': st[0]},
        {'k': 'mrt', 'nm': '捷運車站', 'r': 800, 'src': '國土測繪中心車站點（頁面 data/t20c/hubs.json，系統＝捷運）', 'pts': st[2]},
        {'k': 'rain', 'nm': '自動雨量站', 'r': 5000, 'src': '中央氣象署 自動雨量站（O-A0002-001）2026-11-18 11:20 那一次有回報的站（頁面 data/rain/gauges_demo.json）', 'pts': rain},
    ]
    for c in cats:
        c['n'] = len(c['pts'])
    meta = {
        'card': 'T29', 'built_by': 'taiwan_3d/build_b6a.py',
        'from': {'hubs': 'taiwan_3d/data/t20c/hubs.json', 'hubs_sha12': sha12(HUBS), 'gauges': 'taiwan_3d/data/rain/gauges_demo.json', 'gauges_sha12': sha12(GAUGE)},
        '座標': 'EPSG:3826 整數公尺；雨量站由經緯度換算（公式同 staging/T29/build_t29.py）',
        '半徑': '每一類的預設半徑是我們選的，不是官方服務標準；頁面可改；直線距離，不是走路或開車的時間',
        '沒有的': '圈內人數：臺北市最小統計區的人口表沒下載（staging/T29/說明.md），全國也沒有比鄉鎮更細的人口位置，這一輪不算',
    }
    return {'meta': meta, 'cats': cats}


def main():
    a = dump('t27', 'day_night.json', build_t27())
    b = dump('t29', 'points.json', build_t29())
    for p in (a, b):
        print(p, os.path.getsize(p))


if __name__ == '__main__':
    main()
