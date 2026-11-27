"""B4a：水從哪裡來、到哪裡去 → data/t21/、data/t32/ 下的三個檔（頁面打開開關才讀）。

輸入（只讀，都是 theory_layer/staging 裡整理好的檔；不讀 raw、不下載）：
  staging/T21/t21a_catchments.json   水庫集水區（經濟部水利署 reservoir.kml 整理）
  staging/T21/t21c_sea_stations.json 海域水質測站與最近一次讀數（海洋委員會海洋保育署）
  staging/T21/t21c_fishpond_county.json 虱目魚魚塭縣市統計（農業部；少於 10 戶的格已塗成 null）
  staging/T32/t32_water_plants.json  台水淨水場位置與 16 座的設計出水能力（台灣自來水公司）
  staging/T32/t32_sewer_county.json  各縣市污水處理率（內政部國土管理署，民國 113 年）

輸出（EPSG:3826 整數公尺；多邊形的座標是「第一點絕對、之後和前一點的差」，和 data/t20c 同一種寫法）：
  data/t21/catchments.json  地圖範圍（本島）裡的集水區：名稱、類別、供不供家用或公共給水、管理單位、面積、蓋到的鄉鎮、畫圖用的簡化面
  data/t21/sea.json         地圖範圍（本島）裡的海域測站：位置、海域分類、最近一次採樣的日期與 18 項原字串；另附魚塭縣市表
  data/t32/water.json       地圖範圍（本島）裡的淨水場與水源點（有問題的位置不收）；另附各縣市污水處理率

照 staging 說明.md 與 _核對/水.md：
  - poly 只拿來畫；面積與佔比用 areaKm2／towns；PUBLISH、state、note 不輸出。
  - 海域分類是指定的用途等級，不是好壞；latest.v 照抄原字串，頁面再決定怎麼寫。
  - 魚塭 null 照留 null，不輸出總計列（避免頁面算出差值）。
  - 淨水場 flag 的列不畫（只記數目）；capCMD 是設計出水能力，null＝沒有資料。
  - 污水處理率只到縣市，民國 113 年；新北、臺北的 100 是封頂值（capped）。
用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_b4a_water.py
可重跑：同一份輸入跑兩次，輸出逐位元組相同（排序固定、數字四捨五入）。
"""
import hashlib, json, os
import pyproj
import shapely
from shapely.geometry import Polygon, Point

ROOT = '<資料根目錄>/game_proto'
ST = f'{ROOT}/theory_layer/staging'
OUT = f'{ROOT}/taiwan_3d/data'
MAIN_CLIP = shapely.box(140000, 2400000, 360000, 2810000)   # 和 build_t31.py 相同：頁面的地形只有本島（含綠島、蘭嶼、龜山島）
TR = pyproj.Transformer.from_crs('EPSG:4326', 'EPSG:3826', always_xy=True)


def sha12(fn):
    return hashlib.sha256(open(fn, 'rb').read()).hexdigest()[:12]


def xy(lon, lat):
    x, y = TR.transform(lon, lat)
    return int(round(x)), int(round(y))


def enc(ring):
    out, px, py = [], None, None
    for lon, lat in ring:
        x, y = xy(lon, lat)
        if px is None:
            out += [x, y]
        else:
            if x == px and y == py:
                continue
            out += [x - px, y - py]
        px, py = x, y
    return out


def wjson(fn, obj):
    os.makedirs(os.path.dirname(fn), exist_ok=True)
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
    with open(fn, 'w', encoding='utf-8') as f:
        f.write(s)
    return len(s.encode('utf-8'))


log = []

# ---------- 集水區 ----------
fnA = f'{ST}/T21/t21a_catchments.json'
A = json.load(open(fnA, encoding='utf-8'))
items, off = [], []
for c in A['catchments']:
    polys = []
    for p in c['poly']:
        rings = [[(pt[0], pt[1]) for pt in r] for r in p]
        polys.append(rings)
    # 代表點（放名字用）：最大那塊面在 EPSG:3826 的 representative_point
    big = None
    for rings in polys:
        P = Polygon([xy(*q) for q in rings[0]], [[xy(*q) for q in h] for h in rings[1:]])
        if not P.is_valid:
            P = P.buffer(0)
        if big is None or P.area > big.area:
            big = P
    lab = big.representative_point()
    if not MAIN_CLIP.contains(lab):
        off.append(c['name'])
        continue
    unit = c['unit']
    ux = 0            # 0＝有字或原始檔這一筆沒有 UNIT 欄；1＝原始檔有這一欄但字是亂的
    if c['name'] == '龍鑾潭':
        unit = None   # 原始檔這一欄的字是亂的（核對筆記第 3 節第 4 條），不輸出
        ux = 1
    items.append(dict(n=c['name'], cls=0 if c['class'] == '主要水庫' else 1, use=1 if c['use'] == '供家用或公共給水' else 0,
                      zone=c['zone'], unit=unit, a=c['areaKm2'],
                      towns=[[t[0], t[1], t[2]] for t in c['towns']], inside=c['insideOf'],
                      lab=[int(round(lab.x)), int(round(lab.y))],
                      p=[[enc(r) for r in rings] for rings in polys]))
    if ux:
        items[-1]['ux'] = 1   # 只在字是亂的那一筆加，其他筆不加這個鍵
items.sort(key=lambda r: (r['cls'], r['n']))
log.append(f'集水區：原檔 {len(A["catchments"])} 個，地圖範圍外（本島以外）{len(off)} 個不收：{"、".join(off)}；收 {len(items)} 個')
catch = dict(
    about=dict(
        來源='經濟部水利署「水庫集水區」reservoir.kml（data.gov.tw 58346），經 theory_layer/staging/T21 整理；原始檔 sha256 前 12：' + A['meta']['來源'][0]['sha256前12'],
        資料時間=A['meta']['資料時間'],
        面積='areaKm2：用原始面在 EPSG:3826 量的平方公里（不是從畫圖用的簡化面量）',
        範圍='大多只畫到上游另一座壩為止，不是整個上游；美濃湖水庫整個在高屏溪攔河堰裡',
        簡化='畫圖用的面是 80 公尺容差簡化過的：相鄰的面會互相蓋到一點，小的面會縮',
        鄉鎮='towns：[鄉鎮鍵, 重疊平方公里, 佔這個集水區的 %]；佔不到 1% 而且不到 0.5 平方公里的邊緣重疊不列；用頁面簡化過的鄉鎮界算',
        管理單位='unit 是 null 時看 ux：有 ux=1 是原始檔有這一欄但字是亂的（龍鑾潭）；沒有 ux 是原始檔這一筆沒有 UNIT 欄（日月潭水庫(栗栖壩)、寶山第二水庫(上坪堰)）',
        不在地圖上=off,
        staging='t21a_catchments.json sha256 前 12：' + sha12(fnA)),
    items=items)
sz = {}
sz['t21/catchments.json'] = wjson(f'{OUT}/t21/catchments.json', catch)

# ---------- 海域測站＋魚塭 ----------
fnS = f'{ST}/T21/t21c_sea_stations.json'
fnF = f'{ST}/T21/t21c_fishpond_county.json'
S = json.load(open(fnS, encoding='utf-8'))
F = json.load(open(fnF, encoding='utf-8'))
st, offS = [], []
for s in S['stations']:
    x, y = xy(s['lon'], s['lat'])
    if not MAIN_CLIP.contains(Point(x, y)):
        offS.append(s['id'])
        continue
    L = s['latest'] or None
    st.append(dict(id=s['id'], nm=s['names'], area=s['area'], county=s['county'], cls=s['class'], x=x, y=y, n=s['n'], first=s['first'], last=s['last'],
                   latest=(dict(d=L['date'], dep=L['depth_m'], v=L['v']) if L else None)))
st.sort(key=lambda r: r['id'])
offCounty = {}
for s in S['stations']:
    if s['id'] in offS:
        offCounty[s['county']] = offCounty.get(s['county'], 0) + 1
log.append(f'海域測站：原檔 {len(S["stations"])} 站，地圖範圍外 {len(offS)} 站不收（{json.dumps(offCounty, ensure_ascii=False, sort_keys=True)}）；收 {len(st)} 站')
fish = [dict(county=c['county'], ponds=c['ponds'], ha=(round(c['areaHa'], 1) if c['areaHa'] is not None else None), farms=c['farms'], masked=c['masked']) for c in F['counties']]
fish.sort(key=lambda r: r['county'])
sea = dict(
    about=dict(
        來源='海洋委員會海洋保育署「海域水質」測站與測值（data.gov.tw 155934），經 theory_layer/staging/T21 整理；原始檔 sha256 前 12：' + S['meta']['來源'][0]['sha256前12'] + '、' + S['meta']['來源'][1]['sha256前12'],
        資料時間=S['meta']['資料時間'],
        海域分類='甲、乙、丙類是官方「海域分類」，是這片海被指定的用途等級，不是量出來的好壞；符不符合各類的標準沒有算',
        讀數='latest：最近一次採樣日的原字串；<x＝低於偵測極限 x，ND＝未檢出，－＝沒測；順序照 items',
        items=S['meta']['latestItems'], units={k: S['meta']['單位'][k] for k in S['meta']['latestItems']},
        不在地圖上=offCounty,
        魚塭='農業部「虱目魚魚塭調查」（data.gov.tw 41759）每縣市的小計；檔內沒有年份；只有虱目魚；養殖戶數少於 10 戶的縣市整列不顯示（null）；表裡沒有的縣市是「這份表沒列」，不是 0；原始檔 sha256 前 12：' + F['meta']['來源'][0]['sha256前12'],
        staging='t21c_sea_stations.json ' + sha12(fnS) + '、t21c_fishpond_county.json ' + sha12(fnF)),
    stations=st, fish=fish)
sz['t21/sea.json'] = wjson(f'{OUT}/t21/sea.json', sea)

# ---------- 淨水場＋污水處理率 ----------
fnW = f'{ST}/T32/t32_water_plants.json'
fnV = f'{ST}/T32/t32_sewer_county.json'
W = json.load(open(fnW, encoding='utf-8'))
V = json.load(open(fnV, encoding='utf-8'))
KINDS = ['淨水場', '海水淡化廠（名稱字面）', '淡化（鹽井水等，名稱字面）', '其他（井、水源點等，名稱字面）']
rows = [dict(zip(W['fields'], r)) for r in W['rows']]
pl, flagged, offW = [], [], []
for r in rows:
    if r['flag']:
        flagged.append([r['row'], r['name'], r['flag']])
        continue
    x, y = xy(r['lon'], r['lat'])
    if not MAIN_CLIP.contains(Point(x, y)):
        offW.append(r['county'])
        continue
    cap = r['capCMD']
    tier = None if cap is None else (0 if cap < 400000 else (1 if cap < 1000000 else 2))
    pl.append(dict(n=r['name'], k=KINDS.index(r['kind']), x=x, y=y, county=r['county'], town=r['townKey'], reg=r['region'], src=r['source'], srv=r['servesText'], cap=cap, tier=tier))
pl.sort(key=lambda r: (r['k'], r['n'], r['x'], r['y']))
offWc = {}
for c in offW:
    offWc[c] = offWc.get(c, 0) + 1
log.append(f'淨水場與水源點：原檔 {len(rows)} 列，位置有問題不畫 {len(flagged)} 列，地圖範圍外 {len(offW)} 列（{json.dumps(offWc, ensure_ascii=False, sort_keys=True)}）；收 {len(pl)} 列；有設計出水能力 {sum(1 for r in pl if r["cap"] is not None)} 座')
sewer = [dict(county=c['county'], total=c['total'], pub=c['pub'], spec=c['spec'], bldg=c['bldg'], capped=c['capped']) for c in V['counties']]
sewer.sort(key=lambda r: r['county'])
nat = [c for c in V['extra'] if c['county'] == '全國'][0]
water = dict(
    about=dict(
        來源='台灣自來水公司「淨水場位置」（data.gov.tw 36602，supp7.csv）與「大型淨水場」（data.gov.tw 32563，supp6.csv），經 theory_layer/staging/T32 整理；原始檔 sha256 前 12：' + W['meta']['來源'][0]['sha256前12'] + '、' + W['meta']['來源'][1]['sha256前12'],
        資料時間=W['meta']['資料時間'],
        類型=KINDS, 類型說明='官方沒有類型欄，照名稱字面分',
        出水能力='cap：設計出水能力（立方公尺／日），只有 supp6 的 16 座大廠有；null＝沒有資料，不是 0；鳳山淨水場（700,000）對不上位置清單，沒放',
        大小分級='有設計出水能力的照 40 萬、100 萬立方公尺／日分三級；其他畫成同一個大小；不是排名',
        不畫=flagged, 不在地圖上=offWc,
        缺口=['只有台灣自來水公司；臺北自來水事業處的淨水場（直潭、長興等）不在這份檔', '清單沒有狀態欄（運轉中、興建中）；新竹海水淡化廠不在這份檔', '污水處理廠的位置與處理量沒有資料', '供水區、污水區沒有官方範圍圖：servesText 是官方文字，不畫成範圍'],
        污水='內政部國土管理署「用戶接管普及率及污水處理率」（data.gov.tw 26815），民國 113 年，只到縣市；total＝污水處理率；新北市、臺北市三項相加超過 100，檔內寫 100（封頂）；中文定義照欄名判斷，原始定義文件沒讀；原始檔 sha256 前 12：' + V['meta']['來源'][0]['sha256前12'],
        staging='t32_water_plants.json ' + sha12(fnW) + '、t32_sewer_county.json ' + sha12(fnV)),
    plants=pl, sewer=sewer, sewerNat=dict(total=nat['total'], year=nat['year']), sewerYear=V['counties'][0]['year'])
sz['t32/water.json'] = wjson(f'{OUT}/t32/water.json', water)

for k, v in sz.items():
    log.append(f'{k}：{v:,} 位元組')
log.append(f'合計：{sum(sz.values()):,} 位元組')
with open(os.environ.get('B4A_LOG') or f'{ROOT}/theory_layer/reports/B4a_shots/build_log.txt', 'w', encoding='utf-8') as f:
    f.write('\n'.join(log) + '\n')
print('\n'.join(log))
