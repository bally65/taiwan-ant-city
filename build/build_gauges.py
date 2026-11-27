"""T34 雨量站：氣象署自動雨量站即時檔 O-A0002-001.json → data/rain/gauges_demo.json（示範快照）＋卡片第 4 題的鄉鎮站數。

只讀磁碟上已經有的一份檔（不下載）：
  realestate_lvr/data/rain_gauge/cwa_O-A0002-001/O-A0002-001.json（2026-11-18 11:20 的觀測，使用者同意下載的那一份）
那份是外部資料：用 python -I 跑；這支腳本不放在那個資料夾。只用標準函式庫（sqlite3 只讀）。

輸出 data/rain/gauges_demo.json（頁面在沒有轉接時畫的示範；有轉接時 serve_live.py 的 /live/gauges 回同樣形狀的 snapshot）：
  st：每站一列 [站號, 站名, 經度, 緯度, 海拔(公尺或 null), 鄉鎮代碼, 頁面鄉鎮鍵, 機關序號, 觀測時間序號, [8 個時段的毫米]]
      經緯度用檔裡的 WGS84 那一組；8 個時段＝過去 10 分鐘、1、3、6、12、24 小時、2 天、3 天。
  缺值：字串轉不成有限數、或是負數（氣象署其他產品用 −99、−998、−999 一類的負數當特殊值）→ null，不當 0。
        實際看到的記號與次數寫在 missing.seen；2026-11-18 11:20 這份一個都沒有。
  「Now」欄不放：檔裡沒有寫它是什麼時段（看數值像是當日累積，沒有文件可以確認），頁面不用。

compact() 這個函式 serve_live.py 抄了一份（那支要能單獨跑）；改一邊要改另一邊，驗收時比對兩邊的輸出逐位元組相同。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_gauges.py [--src 檔] [--check-out 檔]
"""
import argparse
import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALLOY = HERE.parents[2]
SRC = ALLOY / 'realestate_lvr/data/rain_gauge/cwa_O-A0002-001/O-A0002-001.json'
OUT = HERE / 'data' / 'rain' / 'gauges_demo.json'
DB = ALLOY / 'realestate_lvr/warehouse/taiwan_region.sqlite'
HOUSING = HERE / 'data' / 'housing.json'

# ---- 從這裡到 compact() 結束，serve_live.py 有一份一樣的（GAUGE_* 那段）----
GAUGE_ID = 'O-A0002-001'
GAUGE_NAME = '自動雨量站-雨量觀測資料'
GAUGE_PERIODS = ['Past10Min', 'Past1hr', 'Past3hr', 'Past6hr', 'Past12hr', 'Past24hr', 'Past2days', 'Past3days']
GAUGE_PKEYS = ['10m', '1h', '3h', '6h', '12h', '24h', '2d', '3d']
GAUGE_MERGED = ('新竹市', '嘉義市')   # 頁面的鄉鎮界把這兩市各合成一個（housing.json 的鍵是「新竹市新竹市」「嘉義市嘉義市」）
GAUGE_ATTRIBUTION = ('提供機關／交通部中央氣象署 ' + GAUGE_NAME + '（' + GAUGE_ID + '）。此開放資料依政府資料開放授權條款 '
                     '(Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。'
                     'https://data.gov.tw/license')


class GaugeError(Exception):
    pass


def _gnum(v):
    """缺值規則：轉不成有限數、或是負數 → None（不當 0）。回傳 (值, 原始記號或 None)。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None, repr(v)
    if f != f or f in (float('inf'), float('-inf')):
        return None, repr(v)
    if f < 0:
        return None, str(v)
    return round(f, 1), None


def compact(body):
    """原始 O-A0002-001.json（bytes）→ 頁面用的快照 dict。格式錯就丟 GaugeError，不猜。"""
    try:
        d = json.loads(body)
        root = d['cwaopendata']
        S = root['dataset']['Station']
    except (ValueError, KeyError, TypeError) as e:
        raise GaugeError('雨量站檔格式不對：' + type(e).__name__) from e
    if not isinstance(S, list) or not S:
        raise GaugeError('雨量站檔裡沒有站')
    maint, mi, obs, oi, seen, rows = [], {}, [], {}, {}, []
    n_null = 0
    for s in S:
        try:
            g = s['GeoInfo']
            w = [c for c in g['Coordinates'] if c.get('CoordinateName') == 'WGS84'][0]
            lon, lat = round(float(w['StationLongitude']), 6), round(float(w['StationLatitude']), 6)
            sid, name, tc = str(s['StationId']), str(s['StationName']), str(g['TownCode'])
            cn, tn = str(g['CountyName']), str(g['TownName'])
            ot = str(s['ObsTime']['DateTime'])
            re_ = s['RainfallElement']
        except (KeyError, TypeError, ValueError, IndexError) as e:
            raise GaugeError('有一站的欄位不齊：' + type(e).__name__) from e
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise GaugeError('站 ' + sid + ' 的座標不對')
        try:
            alt = round(float(g.get('StationAltitude')), 1)
            if alt != alt or alt < -100:
                alt = None
        except (TypeError, ValueError):
            alt = None
        m = str(s.get('Maintainer') or '')
        if m not in mi:
            mi[m] = len(maint); maint.append(m)
        if ot not in oi:
            oi[ot] = len(obs); obs.append(ot)
        r = []
        for p in GAUGE_PERIODS:
            v = re_.get(p)
            v = v.get('Precipitation') if isinstance(v, dict) else v
            x, raw = _gnum(v)
            if x is None:
                n_null += 1
                seen[raw] = seen.get(raw, 0) + 1
            r.append(x)
        k = cn + (cn if cn in GAUGE_MERGED else tn)
        rows.append([sid, name, lon, lat, alt, tc, k, mi[m], oi[ot], r])
    rows.sort(key=lambda x: x[0])
    cnt = {}
    for o in rows:
        cnt[o[8]] = cnt.get(o[8], 0) + 1
    main = max(cnt, key=lambda k: cnt[k])
    return {'product': GAUGE_ID, 'name': GAUGE_NAME, 'obsTime': obs[main], 'obsTimes': obs,
            'obsCount': [cnt.get(i, 0) for i in range(len(obs))], 'sent': root.get('sent'),
            'sourceSha256': hashlib.sha256(body).hexdigest(), 'sourceBytes': len(body),
            'periods': GAUGE_PKEYS, 'unit': 'mm',
            'missing': {'rule': '轉不成有限數、或是負數的讀數記成 null（缺值），不當 0', 'nullCells': n_null, 'seen': seen},
            'maint': maint, 'fields': ['id', 'name', 'lon', 'lat', 'alt_m', 'towncode', 'townKey', 'maint', 'obs', 'mm'],
            'attribution': GAUGE_ATTRIBUTION, 'n': len(rows), 'st': rows}
# ---- compact() 到這裡 ----


def tm2_3826(lat, lon):   # 和 serve_live.py 的 tm2_3826 同一套式子（WGS84／TWD97 → EPSG:3826）
    a, f = 6378137.0, 1 / 298.257222101
    k0, lon0, fe = 0.9999, math.radians(121.0), 250000.0
    e2 = f * (2 - f); ep2 = e2 / (1 - e2)
    phi, lam = math.radians(lat), math.radians(lon)
    n = a / math.sqrt(1 - e2 * math.sin(phi) ** 2); t = math.tan(phi) ** 2; c = ep2 * math.cos(phi) ** 2
    A = math.cos(phi) * (lam - lon0)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi) - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))
    x = fe + k0 * n * (A + (1 - t + c) * A ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * A ** 5 / 120)
    y = k0 * (m + n * math.tan(phi) * (A * A / 2 + (5 - t + 9 * c + 4 * c * c) * A ** 4 / 24 + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * A ** 6 / 720))
    return x, y


def in_ring(ring, x, y):
    ins, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]; xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            ins = not ins
        j = i
    return ins


def in_polys(polys, x, y):
    for p in polys:
        if in_ring(p[0], x, y) and not any(in_ring(h, x, y) for h in p[1:]):
            return True
    return False


def town_check(snap):
    """卡片第 4 題：對內政部 368 個鄉鎮（taiwan_region.sqlite 的 dim_town）數每個鄉鎮有幾站；另用頁面的鄉鎮界抽查座標。"""
    db = sqlite3.connect('file:' + str(DB) + '?mode=ro', uri=True)
    T = {r[0]: (r[1], r[2]) for r in db.execute('select towncode, 縣市, 鄉鎮市區 from dim_town')}
    db.close()
    per = {}
    for o in snap['st']:
        per.setdefault(o[5], []).append(o)
    unmatched = sorted({o[5] for o in snap['st'] if o[5] not in T})
    name_mis = [[o[0], o[1], o[5], o[6], T[o[5]][0] + T[o[5]][1]] for o in snap['st']
                if o[5] in T and o[6] != T[o[5]][0] + (T[o[5]][0] if T[o[5]][0] in GAUGE_MERGED else T[o[5]][1])]
    zero = sorted(T[k][0] + T[k][1] for k in T if k not in per)
    dist = {}
    for k in T:
        n = len(per.get(k, []))
        dist[n] = dist.get(n, 0) + 1
    # 頁面的鄉鎮（housing.json，365 個：新竹市、嘉義市各合成一個）
    H = json.loads(HOUSING.read_text(encoding='utf-8'))
    hk = {t['key']: t for t in H['towns']}
    no_page = sorted({o[6] for o in snap['st'] if o[6] not in hk})
    page_zero = sorted(k for k in hk if not any(o[6] == k for o in snap['st']))
    outside, by_coord = [], {}
    for o in snap['st']:
        x, y = tm2_3826(o[3], o[2])
        hit = [kk for kk, tt in hk.items() if in_polys(tt['polygons'], x, y)]
        if hit:
            by_coord[hit[0]] = by_coord.get(hit[0], 0) + 1
        t = hk.get(o[6])
        if t and not in_polys(t['polygons'], x, y):
            outside.append([o[0], o[1], o[6], hit[0] if hit else '不在任何鄉鎮界裡（海上或界外）', o[2], o[3]])
    coord_zero = sorted(k for k in hk if k not in by_coord)
    top = sorted(((len(v), T[k][0] + T[k][1]) for k, v in per.items() if k in T), reverse=True)[:10]
    return {'towns368': len(T), 'townsWithStation': sum(1 for k in T if k in per), 'townsZero': len(zero), 'zeroList': zero,
            'stationsPerTownDist': {str(k): dist[k] for k in sorted(dist)}, 'top10': top,
            'unmatchedTownCodes': unmatched, 'nameMismatch': name_mis,
            'pageTowns': len(hk), 'pageZero': page_zero, 'keysNotOnPage': no_page,
            'coordOutsideCodedTown': outside, 'pageZeroByCoord': coord_zero,
            'stationsInNoTown': sum(1 for r in outside if r[3].startswith('不在'))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=str(SRC))
    ap.add_argument('--check-out', default=None)
    a = ap.parse_args()
    body = Path(a.src).read_bytes()
    snap = compact(body)
    snap['demo'] = True
    snap['demoNote'] = '示範：' + snap['obsTime'][:10] + ' ' + snap['obsTime'][11:16] + ' 的讀數，不是現在'
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out = json.dumps(snap, ensure_ascii=False, separators=(',', ':'))
    OUT.write_text(out, encoding='utf-8')
    chk = town_check(snap)
    print(f'寫 {OUT}（{len(out.encode())} bytes）：{snap["n"]} 站，觀測時間 {snap["obsTime"]}（{snap["obsCount"]}），'
          f'缺值格 {snap["missing"]["nullCells"]}，記號 {snap["missing"]["seen"]}', file=sys.stderr)
    print(f'機關 {len(snap["maint"])} 個；來源 {snap["sourceBytes"]} bytes sha256 {snap["sourceSha256"]}', file=sys.stderr)
    print(f'第 4 題：368 個鄉鎮裡 {chk["townsWithStation"]} 個有站、{chk["townsZero"]} 個一站都沒有：{"、".join(chk["zeroList"])}', file=sys.stderr)
    print(f'  鄉鎮代碼對不上 dim_town：{chk["unmatchedTownCodes"] or "沒有"}；檔裡的縣市鄉鎮名和代碼對不上：{len(chk["nameMismatch"])} 站', file=sys.stderr)
    print(f'  每鄉鎮站數分布（站數:鄉鎮數）：{chk["stationsPerTownDist"]}', file=sys.stderr)
    print(f'  頁面 {chk["pageTowns"]} 個鄉鎮裡沒有站的：{len(chk["pageZero"])} 個；站的鄉鎮鍵不在頁面上：{chk["keysNotOnPage"] or "沒有"}', file=sys.stderr)
    print(f'  改用座標落在頁面鄉鎮界裡來數：頁面 {chk["pageTowns"]} 個鄉鎮裡沒有站的 {len(chk["pageZeroByCoord"])} 個：{"、".join(chk["pageZeroByCoord"])}', file=sys.stderr)
    print(f'  座標不在代碼那個鄉鎮界裡：{len(chk["coordOutsideCodedTown"])} 站（其中不在任何鄉鎮界裡 {chk["stationsInNoTown"]} 站）', file=sys.stderr)
    for r in chk['coordOutsideCodedTown']:
        print('   ', r, file=sys.stderr)
    if a.check_out:
        Path(a.check_out).write_text(json.dumps(chk, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
