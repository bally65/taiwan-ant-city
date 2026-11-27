"""B4b：長期雨量（T34a）與海（T28）→ data/t34a/、data/t28/ 下的檔（頁面打開開關或點到才讀）。

輸入（只讀，都是 theory_layer/staging 裡整理好的檔；不讀 raw、不下載）：
  staging/T34a/t34a_rain_normals.json  27 個氣象署有人站的 12 個月 30 年平均降水量與降水日數
  staging/T28/tide_2027.json           氣象署潮汐預報表（2027 全年高低潮；45 站）
  staging/T28/seastate_48h.json        過去 48 小時海況（下載當時的一份；85 站，37 站有借來的座標）
  staging/T28/ports_115_09.json        國際商港船舶進出港動態（115 年 9 月），只有群體統計

輸出（座標另加 EPSG:3826 整數公尺 x、y；地圖範圍外的站只記數目與名字）：
  data/t34a/rain_normals.json  地圖範圍裡的站＋範圍外的站名；數字照抄
  data/t28/sea.json            地圖範圍裡的潮汐表站（位置、鄉鎮、筆數、起訖）＋同一處的海況一份（有值的項才收）
  data/t28/tide/<站號>.json    一站一個檔：dt_b64、h_b64、kind 照抄 staging（點到那一站才讀）
  data/t28/ports.json          船種五組的 9 月進出港筆數、每港出現在兩個港口欄的筆數；
                               「含重複」的 no_dates_rows／undated_rows 不輸出，只留去重後的種數（照 staging 說明）

照 staging 說明.md 與 _核對/水.md、_核對/海.md：
  - 潮汐表是 2027 年；頁面只照表畫，表外的日子寫沒有資料。
  - 海況是下載當時的一份（2026-11-18 21:00～11-20 21:00），頁面標示範、不是現在；潮高基準面原檔沒寫。
  - 船：只說「紀錄筆數」「出現次數」，不是船次；null 照留 null；不排名。
用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_b4b_sea.py
可重跑：同一份輸入跑兩次，輸出逐位元組相同（排序固定）。紀錄寫到環境變數 B4B_LOG（預設 data/t28/build_log.txt）。
"""
import hashlib, json, os
import pyproj

ROOT = '<資料根目錄>/game_proto'
ST = f'{ROOT}/theory_layer/staging'
OUT = os.environ.get('B4B_OUT', f'{ROOT}/taiwan_3d/data')
LOG = os.environ.get('B4B_LOG', f'{OUT}/t28/build_log.txt')
BOX = (140000, 2400000, 360000, 2810000)   # 和 build_t31.py、build_b4a_water.py 相同：頁面的地形只有本島（含綠島、蘭嶼、龜山島）
TR = pyproj.Transformer.from_crs('EPSG:4326', 'EPSG:3826', always_xy=True)


def sha12(fn):
    return hashlib.sha256(open(fn, 'rb').read()).hexdigest()[:12]


def xy(lon, lat):
    x, y = TR.transform(lon, lat)
    return int(round(x)), int(round(y))


def inbox(x, y):
    return BOX[0] <= x <= BOX[2] and BOX[1] <= y <= BOX[3]


def wjson(fn, obj):
    os.makedirs(os.path.dirname(fn), exist_ok=True)
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
    with open(fn, 'w', encoding='utf-8') as f:
        f.write(s)
    return len(s.encode('utf-8'))


log, sz = [], {}

# ---------- T34a 長期雨量 ----------
fnN = f'{ST}/T34a/t34a_rain_normals.json'
N = json.load(open(fnN, encoding='utf-8'))
keep, off = [], []
for s in N['stations']:
    x, y = xy(s['lon'], s['lat'])
    if not inbox(x, y):
        off.append(s['name'])
        continue
    keep.append(dict(id=s['id'], name=s['name'], x=x, y=y, alt=s['alt_m'], county=s['county'], townKey=s['townKey'], status=s['status'],
                     years=s['years'], mm=s['mm'], mmYear=s['mmYear'], days=s['days'], daysYear=s['daysYear']))
keep.sort(key=lambda r: r['id'])
m = N['meta']
src = m['來源'][0]
normals = dict(
    about=dict(
        來源=f"{src['機關']}「{src['檔內名稱']}」（{src['資料集']}；檔內發送時間 {src['檔內發送時間']}）；站況與座標：{m['來源'][1]['機關']}「{m['來源'][1]['檔內名稱']}」（{m['來源'][1]['資料集']}，{m['來源'][1]['檔內更新日']} 版）",
        資料時間=m['資料時間'], 單位=m['單位'], 怎麼彙總=m['怎麼彙總的'], 已知缺口=m['已知缺口'],
        不在地圖上=off, 全部站數=len(N['stations']),
        staging='t34a_rain_normals.json sha256 前 12：' + sha12(fnN) + '；原始檔 sha256 前 12：' + '、'.join(r['sha256前12'] for r in m['來源'][:2])),
    stations=keep)
sz['t34a/rain_normals.json'] = wjson(f'{OUT}/t34a/rain_normals.json', normals)
log.append(f'長期雨量：{len(N["stations"])} 站，地圖範圍外 {len(off)} 站（{"、".join(off)}），收 {len(keep)} 站')

# ---------- T28 潮汐表＋海況 ----------
fnT, fnE, fnP = f'{ST}/T28/tide_2027.json', f'{ST}/T28/seastate_48h.json', f'{ST}/T28/ports_115_09.json'
T = json.load(open(fnT, encoding='utf-8'))
E = json.load(open(fnE, encoding='utf-8'))
ALPHA = T['meta']['encoding']['alphabet']
IDX = {c: i for i, c in enumerate(ALPHA)}


def dec(b):
    return [IDX[b[2 * k]] * 64 + IDX[b[2 * k + 1]] for k in range(len(b) // 2)]


# 海況：只收有座標、而且至少一項有值的站；座標和潮汐表站逐一相同（座標本來就借自潮汐表站）
byLL = {}
for s in T['stations']:
    byLL.setdefault((s['lat'], s['lon']), []).append(s['id'])
sea_by_tide, sea_nocoord, sea_empty = {}, 0, []
for s in E['stations']:
    if s['lat'] is None:
        sea_nocoord += 1
        continue
    h = s['has']
    if not (h['sst'] or h['tide'] or h['wave']):
        sea_empty.append(s['name'])
        continue
    ids = byLL.get((s['lat'], s['lon']), [])
    if len(ids) != 1:
        raise SystemExit(f'海況站 {s["id"]} 的座標對不到唯一一個潮汐表站：{ids}')
    if ids[0] in sea_by_tide:
        raise SystemExit(f'兩個海況站對到同一個潮汐表站 {ids[0]}')
    rec = dict(id=s['id'], name=s['name'], coord=s['coord_from'])
    if h['sst']: rec['sst'] = s['sst_c']
    if h['tide']: rec['tide'] = s['tide_m']; rec['trend'] = s['tide_trend']
    if h['wave']: rec['wave'] = s['wave_m']
    sea_by_tide[ids[0]] = rec

stations, toff, tide_files = [], [], 0
for s in T['stations']:
    x, y = xy(s['lon'], s['lat'])
    dt, hh = dec(s['dt_b64']), dec(s['h_b64'])
    if len(dt) != s['n'] or len(hh) != s['n'] or len(s['kind']) != s['n']:
        raise SystemExit(f'潮汐表站 {s["id"]} 的筆數對不上')
    if not inbox(x, y):
        toff.append(s['name'] + ('（另有海況一份）' if s['id'] in sea_by_tide else ''))
        continue
    acc, first, last = 0, None, None
    for v in dt:
        acc += v
        first = acc if first is None else first
        last = acc
    st = dict(id=s['id'], name=s['name'], x=x, y=y, county=s['county'], town=s['town'], n=s['n'], first=first, last=last)
    if s['id'] in sea_by_tide:
        st['sea'] = sea_by_tide[s['id']]
    stations.append(st)
    sz[f't28/tide/{s["id"]}.json'] = wjson(f'{OUT}/t28/tide/{s["id"]}.json', dict(id=s['id'], n=s['n'], dt_b64=s['dt_b64'], h_b64=s['h_b64'], kind=s['kind']))
    tide_files += 1
stations.sort(key=lambda r: r['id'])
tm, em = T['meta'], E['meta']
sea = dict(
    about=dict(
        潮汐表=dict(機關=tm['agency'], 資料集=tm['dataset'], 原始檔=tm['file'], sha12=tm['sha256_12'], 發布=tm['issued'], 單位=tm['unit'], 起算='2027-01-01T00:00+08:00',
                 適用='2027-01-01 到 2027-12-31（臺北時間；表上最後一筆 2027-12-31 23:48）', encoding=tm['encoding'],
                 不在地圖上=toff, 全部站數=len(T['stations'])),
        海況=dict(機關=em['agency'], 資料集=em['dataset'], 原始檔=em['file'], sha12=em['sha256_12'], 下載時發布=em['issued'], 資料時間=em['data_time'], t0=em['t0'], step_h=em['step_h'], n_hours=em['n_hours'],
                單位=em['unit'], 全部站數=len(E['stations']), 沒有座標=sea_nocoord, 有座標但沒有值=sea_empty,
                收進來=len([s for s in stations if 'sea' in s])),
        staging='tide_2027.json sha256 前 12：' + sha12(fnT) + '；seastate_48h.json sha256 前 12：' + sha12(fnE)),
    stations=stations)
sz['t28/sea.json'] = wjson(f'{OUT}/t28/sea.json', sea)
log.append(f'潮汐表：{len(T["stations"])} 站，地圖範圍外 {len(toff)} 站（{"、".join(toff)}），收 {len(stations)} 站、{tide_files} 個站檔')
log.append(f'海況：{len(E["stations"])} 站；沒有座標 {sea_nocoord}；有座標但三項都沒值 {len(sea_empty)}（{"、".join(sea_empty)}）；併進地圖上的潮汐表站 {sea["about"]["海況"]["收進來"]}')

# ---------- T28 港口 ----------
P = json.load(open(fnP, encoding='utf-8'))
pm = P['meta']


def port_total(r):
    """B7 補修：合計不能讓人倒推塗掉的格子。
    合計＝看得到的船種相加（塗掉的加起來是 0），或只塗掉 1 格（合計減看得到的就是那一格）時，合計不輸出（None）。"""
    by = r['by_group']; masked = [k for k, v in by.items() if v is None]
    if r['total'] is None or not masked:
        return r['total']
    resid = r['total'] - sum(v for v in by.values() if v is not None)
    if resid == 0 or len(masked) == 1:
        return None
    return r['total']


ports = dict(
    about=dict(title=pm['title'], 機關=pm['agency'], 資料集=pm['dataset'], 原始檔=pm['file'], sha12=pm['sha256_12'], 資料時間=pm['data_time'],
               總列數=pm['rows_total'], 不算的列=pm['rows_excluded_small_or_private'], 留下=pm['rows_kept'], 塗掉=pm['suppressed_cells'], 塗掉規則=pm['suppress_rule'],
               不輸出='no_dates_rows、undated_rows（含重複的列數，staging 說明：不能當成船次）；daily_arrivals、port_mentions_other、excluded_types 這一版沒用',
               合計不輸出='合計等於看得到的船種相加、或只塗掉一格時，total 寫 null、totalHidden 寫 true（不然可以倒推塗掉的格子）',
               staging='ports_115_09.json sha256 前 12：' + sha12(fnP)),
    groups=[dict(g=r['group'], arr=r['arrivals_in_sep'], dep=r['departures_in_sep'], undatedDistinct=r['no_dates_distinct']) for r in P['by_group']],
    ports=[dict(n=r['port'], county=r['county'], total=port_total(r), totalHidden=port_total(r) is None and r['total'] is not None, by=r['by_group'], undatedDistinct=r['undated_distinct'], hasUndated=r['undated_rows'] is not None or r['undated_distinct'] is not None)
           for r in P['port_mentions']])
sz['t28/ports.json'] = wjson(f'{OUT}/t28/ports.json', ports)
log.append(f'港口：{len(ports["ports"])} 個國內港、船種 {len(ports["groups"])} 組')

tide_sum = sum(v for k, v in sz.items() if k.startswith('t28/tide/'))
log.append('大小（位元組）：' + '、'.join(f'{k} {v}' for k, v in sz.items() if not k.startswith('t28/tide/')) + f'、t28/tide/ {tide_files} 檔合計 {tide_sum}（最大 {max(v for k, v in sz.items() if k.startswith("t28/tide/"))}）')
log.append(f'全部合計 {sum(sz.values())}')
os.makedirs(os.path.dirname(LOG), exist_ok=True)
open(LOG, 'w', encoding='utf-8').write('\n'.join(log) + '\n')
print('\n'.join(log))
