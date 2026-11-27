"""T14：臺北捷運每日分時各站 OD 流量 → 頁面用的小檔 data/metro/metro.json、data/metro/od.json。

輸入：realestate_lvr/data/transport/tpe_metro_od/tpe_metro_od_YYYYMM.csv（臺北捷運公司在 data.taipei 公開的
      「臺北捷運每日分時各站OD流量統計資料」，2024-09 與 2026-09 各一個檔；UTF-8 帶 BOM；欄位 日期,時段,進站,出站,人次；
      0 人次的站對也有列）。原始檔不改。
      站的位置：data/lines.json 的 stations（國土測繪中心捷運車站點位）；對不到的站名從本機 OSM 檔
      data/osm/taiwan-latest.osm.pbf 補（不下載）。
      站在哪個鄉鎮：realestate_lvr/data/boundary/town_1140318.zip（內政部鄉鎮界，官方原檔、不簡化）；界線上的站另有人工對照表
      TOWN_MANUAL（T14 補修，2026-11-16）。輸出多一個 data/metro/towns.json（總覽卡用的小表，幾 KB）。

讀法：一次只開一個檔，逐列讀（csv 模組串流），累加到 [日別, 小時, 進站, 出站] 的陣列；不把檔案整個讀進記憶體。
日別：平日＝和國道資料同一組 10 個平日（network.json 的 stats.yearYYYY.days）；假日＝該月的週六、週日。
      平日裡如果有國定假日，這兩組都不收（2024-09、2026-09 的這 10 天裡沒有）；落在平日的國定假日不算進假日。
單位：人次／該小時（平均一天），進站＝在這一站刷進、出站＝在這一站刷出。
遮蔽：任何平均後不到 10 人次的格（站×小時的進站或出站、站對站的全日平均）輸出 null，不寫數字。
      全日合計只加「可以顯示的小時」，所以不能用「全日減其他小時」倒推被遮掉的那一格。
檢查：每個（日期, 小時, 進站）都要有完整的一列出站（全部站數），否則報錯停下（缺一段原始檔會在這裡被抓到）；
      全系統進站總和要等於出站總和（同一張 OD 表的列和與行和，必定相等，是程式自我檢查，不是獨立驗證）；
      每站進站總和要等於它所有去處的總和（遮蔽前）。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_metro.py [--csv-2026 路徑] [--csv-2024 路徑]
      [--x10 站名,小時]（負控制：把這一站這個小時的平日進站乘 10，只改輸出）[--nine 站名,小時]（負控制：把這一格改成 9）
      [--out 資料夾]（預設 data/metro）
"""
import argparse, csv, datetime, hashlib, json, os, sys, time

ROOT = '<資料根目錄>'
TW = f'{ROOT}/game_proto/taiwan_3d'
SRC = f'{ROOT}/data/transport/tpe_metro_od'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
MIN = 10
TOPN = 10
DT = ['wd', 'we']           # 平日、假日
# 出站欄裡有三個站名帶路線代碼（G＝松山新店線、O＝中和新蘆線），進站欄寫的是不帶代碼的同一站；照進站欄的寫法合併【判斷】
ALIAS = {'G大坪林': '大坪林', 'O頭前庄': '頭前庄', 'O景安': '景安'}

ap = argparse.ArgumentParser()
ap.add_argument('--csv-2026', default=f'{SRC}/tpe_metro_od_202609.csv')
ap.add_argument('--csv-2024', default=f'{SRC}/tpe_metro_od_202409.csv')
ap.add_argument('--x10', default=None)
ap.add_argument('--nine', default=None)
ap.add_argument('--out', default=f'{TW}/data/metro')
ap.add_argument('--no-osm', action='store_true')
A = ap.parse_args()
T0 = time.time()
LOG = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


def die(msg):
    print('錯誤：' + msg, file=sys.stderr, flush=True)
    sys.exit(2)


net = json.load(open(f'{TW}/data/network.json'))
WD = {'2026': net['stats']['year2026']['days'], '2024': net['stats']['year2024']['days']}


def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def read_year(path, ym, wdays):
    """串流讀一個月的檔，回傳 names、陣列與檢查數字。"""
    import numpy as np
    wset = set(wdays)
    idx = {}
    names = []
    oset, dset = set(), set()
    # 第一遍只收站名（站名清單要先定，陣列才能開）；仍是逐列讀
    t0 = time.time()
    with open(path, encoding='utf-8-sig', newline='') as f:
        r = csv.reader(f)
        head = next(r)
        if head != ['日期', '時段', '進站', '出站', '人次']:
            die(f'{path} 的欄位不是預期的五欄：{head}')
        for row in r:
            o = row[2]
            if o not in idx:
                idx[o] = len(names); names.append(o)
            d = ALIAS.get(row[3], row[3])
            if d not in idx:
                idx[d] = len(names); names.append(d)
            oset.add(o); dset.add(d)
    N = len(names); NO = len(oset); ND = len(dset)
    log(f'{ym}：第一遍收站名 {N} 站（進站欄 {NO} 個、出站欄 {ND} 個；出站欄的別名 {ALIAS} 已換成進站欄的寫法），{time.time()-t0:.1f}s')
    log(f'{ym}：只在進站欄出現的站（資料裡沒有它們的出站）：', sorted(oset - dset))
    log(f'{ym}：只在出站欄出現的站：', sorted(dset - oset))
    M = np.zeros((2, 24, N, N), dtype=np.float64)   # 日別、小時、進、出（人次合計，之後除天數）
    blocks = {}                                     # (日期, 小時, 進站) → 出站列數
    dayclass = {}
    days = {'wd': set(), 'we': set(), 'other': set()}
    hours_seen = set()
    rows = 0; total = 0; tot_wd = 0
    t0 = time.time()
    with open(path, encoding='utf-8-sig', newline='') as f:
        r = csv.reader(f)
        next(r)
        for row in r:
            if len(row) != 5:
                die(f'{path} 第 {rows+2} 列不是 5 欄：{row}')
            ds, hs, o, d, v = row
            d = ALIAS.get(d, d)
            c = dayclass.get(ds)
            if c is None:
                dt = datetime.date.fromisoformat(ds)
                if ds[:7] != ym:
                    die(f'{path} 有不是 {ym} 的日期：{ds}')
                c = 0 if ds in wset else (1 if dt.weekday() >= 5 else -1)
                dayclass[ds] = c
                days['wd' if c == 0 else ('we' if c == 1 else 'other')].add(ds)
            h = int(hs); n = int(v)
            if n < 0:
                die(f'{path} 第 {rows+2} 列人次是負的')
            hours_seen.add(h)
            k = (ds, h, o)
            blocks[k] = blocks.get(k, 0) + 1
            rows += 1; total += n
            if c >= 0:
                M[c, h, idx[o], idx[d]] += n
    log(f'{ym}：第二遍 {rows:,} 列、合計 {total:,} 人次，{time.time()-t0:.1f}s')
    # 完整性：每個（日期, 小時）都要有 N 個進站、每個進站都有 N 個出站
    bad = [(k, c) for k, c in blocks.items() if c != ND]
    dh = {}
    for (ds, h, o) in blocks:
        dh[(ds, h)] = dh.get((ds, h), 0) + 1
    bad2 = [(k, c) for k, c in dh.items() if c != NO]
    nd = len(dayclass)
    if bad or bad2:
        die(f'{ym} 原始檔不完整：{len(bad)} 個（日期,小時,進站）的出站列數不是 {ND}，例如 {bad[:3]}；'
            f'{len(bad2)} 個（日期,小時）的進站數不是 {NO}，例如 {bad2[:3]}')
    hs_sorted = sorted(hours_seen)
    for ds in dayclass:
        for h in hs_sorted:
            if (ds, h) not in dh:
                die(f'{ym} 原始檔不完整：{ds} {h:02d} 時整個不見了')
    if rows != nd * len(hs_sorted) * NO * ND:
        die(f'{ym} 列數 {rows} 不等於 天數×小時×進站數×出站數 = {nd*len(hs_sorted)*NO*ND}')
    missing_wd = [d for d in wdays if d not in dayclass]
    if missing_wd:
        die(f'{ym} 缺國道平日 {missing_wd}')
    log(f'{ym}：完整性通過，{nd} 天 × {len(hs_sorted)} 個小時 × 進站 {NO} × 出站 {ND}；小時 {hs_sorted}')
    nwd, nwe = len(days['wd']), len(days['we'])
    M[0] /= nwd; M[1] /= nwe
    return dict(names=names, M=M, onlyIn=sorted(oset - dset), days={k: sorted(v) for k, v in days.items()}, hours=hs_sorted, rows=rows, total=total)


# ------------------------------------------------------------------ read the two months, one at a time
files = {'2026': A.csv_2026, '2024': A.csv_2024}
Y = {}
srcmeta = {}
for y in ['2026', '2024']:
    p = files[y]
    st = os.stat(p)
    t0 = time.time()
    hx = sha256(p)
    srcmeta[y] = {'file': os.path.basename(p), 'bytes': st.st_size, 'sha256': hx}
    log(f'{y}：{p} {st.st_size:,} 位元組 sha256 {hx}（{time.time()-t0:.1f}s）')
    Y[y] = read_year(p, f'{y}-09', WD[y])
    if time.time() - T0 > 300:
        die('處理超過 5 分鐘（卡片的放棄條件），停下')

# ------------------------------------------------------------------ station positions
lines = json.load(open(f'{TW}/data/lines.json'))
by = {}
for s in lines['stations']:
    if s['sys'] != 'MRT':
        continue
    by.setdefault((s['operator'], s['name']), s)
# 原始檔的「BL板橋」「Y板橋」：同名兩站分開記；BL＝板南線（藍線）、Y＝環狀線（黃線）的路線代碼【判斷】
SPECIAL = {'BL板橋': ('臺北捷運', '板橋站'), 'Y板橋': ('新北捷運', '板橋站'), '大橋頭站': ('臺北捷運', '大橋頭站'), '台北車站': ('臺北捷運', '台北車站')}
allnames = sorted(set(Y['2026']['names']) | set(Y['2024']['names']), key=lambda n: (Y['2026']['names'] + Y['2024']['names']).index(n))
stations = []
unmatched = []
for n in allnames:
    if n in SPECIAL:
        k = SPECIAL[n]
        s = by.get(k)
        rule = f'{n} → {k[0]} {k[1]}（路線代碼，見說明）' if n not in ('大橋頭站', '台北車站') else '原始檔站名已帶「站」'
    else:
        s = by.get(('臺北捷運', n + '站')) or by.get(('新北捷運', n + '站'))
        rule = None
    if s:
        stations.append({'n': n, 'x': s['x'], 'y': s['y'], 'pos': f"lines.json {s['operator']} {s['name']}", 'county': s['county'], 'rule': rule})
    else:
        stations.append({'n': n, 'x': None, 'y': None, 'pos': None, 'county': None, 'rule': None})
        unmatched.append(n)
log('lines.json 對不到的站：', unmatched)
osm_found = {}
if unmatched and not A.no_osm:
    import pyogrio
    from pyproj import Transformer
    tr = Transformer.from_crs(4326, 3826, always_xy=True)
    q = ' OR '.join("name = '%s'" % u.replace("'", "''") for u in unmatched)
    t0 = time.time()
    df = pyogrio.read_dataframe(PBF, layer='points', columns=['name', 'other_tags'], where=q)
    log(f'OSM points 查 {len(unmatched)} 個站名，{len(df)} 個點，{time.time()-t0:.1f}s')
    for r in df.itertuples():
        ot = r.other_tags or ''
        is_st = ('"railway"=>"station"' in ot) or ('"station"=>"subway"' in ot) or ('"public_transport"=>"station"' in ot)
        log('  OSM 候選', r.name, round(r.geometry.x, 6), round(r.geometry.y, 6), '車站標籤' if is_st else '不是車站標籤', ot[:160])
        if is_st:
            osm_found.setdefault(r.name, []).append((r.geometry.x, r.geometry.y, ot))
    for s in stations:
        if s['x'] is None and s['n'] in osm_found:
            c = osm_found[s['n']]
            if len(c) != 1:
                # 有多個車站點：取平均（同一站的多個標註），差距寫進說明
                pass
            lon = sum(p[0] for p in c) / len(c); lat = sum(p[1] for p in c) / len(c)
            x, yv = tr.transform(lon, lat)
            spread = max(((tr.transform(p[0], p[1])[0]-x)**2 + (tr.transform(p[0], p[1])[1]-yv)**2) ** .5 for p in c)
            s['x'], s['y'] = round(x), round(yv)
            s['pos'] = f'OSM 車站點（{len(c)} 個點的平均，彼此最多差 {spread:.0f} 公尺；Geofabrik 2026-11-07）'
            s['county'] = '臺北市' if x > 0 else None
still = [s['n'] for s in stations if s['x'] is None]
log('最後仍沒有位置的站：', still)
unused = sorted(k[1] for k in by if k[0] == '臺北捷運' and not any(s['pos'] and s['pos'].endswith(k[0] + ' ' + k[1]) for s in stations))
log('lines.json 臺北捷運裡沒有出現在原始檔的站：', unused)
if len(unmatched) > len(allnames) / 10:
    die(f'站名對不上 {len(unmatched)}／{len(allnames)}，超過一成（卡片的放棄條件）')

# ------------------------------------------------------------------ aggregate
import numpy as np
SI = {s['n']: i for i, s in enumerate(stations)}
NS = len(stations)
NEG = {}
for flag, val in (('x10', A.x10), ('nine', A.nine)):
    if val:
        nm, hh = val.rsplit(',', 1)
        if nm not in SI:
            die(f'--{flag} 的站名 {nm} 不在資料裡')
        NEG[flag] = (SI[nm], int(hh))


def mask(v):
    return None if v < MIN else int(round(v))


out_years = {}
od_years = {}
checks = {}
masked = {}
for y in ['2026', '2024']:
    R = Y[y]
    loc = [SI[n] for n in R['names']]
    M = R['M']
    yr = {'days': {'wd': R['days']['wd'], 'we': R['days']['we']}, 'notUsed': R['days']['other']}
    od = {}
    ck = {}
    mk = {'hourCells': 0, 'hourCellsAll': 0, 'pairsShown': 0, 'pairsBelow10': 0}
    for ci, dt in enumerate(DT):
        Mi = M[ci]                       # 24 × n × n（這個月的站序）
        ins = Mi.sum(axis=2)            # 24 × n：進站＝列和
        outs = Mi.sum(axis=1)           # 24 × n：出站＝行和
        # 自我檢查
        tin, tout = float(ins.sum()), float(outs.sum())
        if abs(tin - tout) > 1e-6 * max(1, tin):
            die(f'{y} {dt} 全系統進站 {tin} 不等於出站 {tout}')
        day = Mi.sum(axis=0)            # n × n 全日
        if np.abs(day.sum(axis=1) - ins.sum(axis=0)).max() > 1e-6:
            die(f'{y} {dt} 每站進站總和不等於它的去處總和')
        ck[dt] = {'dailyIn': round(tin), 'dailyOut': round(tout), 'days': len(R['days'][dt])}
        IN = [[None] * 24 for _ in range(NS)]
        OUT = [[None] * 24 for _ in range(NS)]
        for j, g in enumerate(loc):
            for h in range(24):
                if h not in R['hours']:
                    continue
                a, b = ins[h, j], outs[h, j]
                if dt == 'wd' and 'x10' in NEG and NEG['x10'] == (g, h):
                    a = a * 10
                if dt == 'wd' and 'nine' in NEG and NEG['nine'] == (g, h):
                    a = 9
                IN[g][h] = mask(a); mk['hourCellsAll'] += 1; mk['hourCells'] += IN[g][h] is None
                if R['names'][j] in R['onlyIn']:
                    continue                 # 資料裡沒有這一站的出站，不算遮蔽
                OUT[g][h] = mask(b); mk['hourCellsAll'] += 1; mk['hourCells'] += OUT[g][h] is None
        to, fr = [None] * NS, [None] * NS
        for j, g in enumerate(loc):
            row = [(loc[k], day[j, k]) for k in range(len(loc))]
            col = [(loc[k], day[k, j]) for k in range(len(loc))]
            mk['pairsBelow10'] += sum(1 for _, v in row if v < MIN)
            row = sorted([p for p in row if p[1] >= MIN], key=lambda p: -p[1])[:TOPN]
            col = sorted([p for p in col if p[1] >= MIN], key=lambda p: -p[1])[:TOPN]
            mk['pairsShown'] += len(row)
            to[g] = [[k, int(round(v))] for k, v in row]
            fr[g] = [[k, int(round(v))] for k, v in col]
        yr[dt] = {'in': IN, 'out': OUT}
        od[dt] = {'to': to, 'from': fr}
    # 這個月沒有的站（2024 年沒有廣慈/奉天宮）
    yr['absent'] = [s['n'] for s in stations if s['n'] not in R['names']]
    yr['onlyIn'] = R['onlyIn']          # 這些站在資料裡只有進站（出站欄沒有它們）
    for n in R['onlyIn']:
        g = SI[n]
        for dt in DT:
            yr[dt]['out'][g] = None
            od[dt]['from'][g] = None
    out_years[y] = yr; od_years[y] = od; checks[y] = ck; masked[y] = mk
    log(f'{y}：', json.dumps(ck, ensure_ascii=False), '遮蔽', json.dumps(mk, ensure_ascii=False))

meta = {
    'source': '臺北捷運公司「臺北捷運每日分時各站OD流量統計資料」（data.taipei 臺北市資料大平臺；檔案 tcgmetro.blob.core.windows.net/stationod/）',
    'license': '政府資料開放授權條款－第 1 版（data.gov.tw 資料集 128506「臺北捷運各站分時進出量統計」的資料資源「臺北捷運每日分時各站OD流量統計資料」標示的授權方式；條款原文與顯名聲明格式見 https://data.taipei/rule 與 https://data.gov.tw/license，2026-11-17 在網頁上讀）。顯名聲明：臺北大眾捷運股份有限公司 2024、2026 臺北捷運每日分時各站OD流量統計資料（2024-09、2026-09 兩個月的檔）。此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。https://data.gov.tw/license',
    'files': srcmeta,
    'periods': {'2026': '2026 年 9 月', '2024': '2024 年 9 月'},
    'dayTypes': {'wd': '平日：和國道資料同一組 10 個平日', 'we': '假日：該月的週六、週日（落在平日的國定假日不算）'},
    'unit': '人次／這個小時（平均一天）；進站＝在這一站刷進，出站＝在這一站刷出',
    'minCell': MIN,
    'hours': Y['2026']['hours'],
    'mask': '平均後不到 10 人次的格輸出 null；全日合計只加可顯示的小時；站對站只列全日平均 10 人次以上、每站前 10 名',
    'crs': 'EPSG:3826',
    'notDone': '相鄰兩站之間的通過人次（照最短路線分到區段）這一版沒有做：頁面現有的捷運線沒有站的順序，要自己排站序，這一版不做',
    'unmatched': unmatched,
    'osmFilled': [s['n'] for s in stations if s['pos'] and s['pos'].startswith('OSM')],
    'noPosition': still,
    'linesNotInData': unused,
    'checks': checks,
    'masked': masked,
    'negativeControl': {k: [stations[v[0]]['n'], v[1]] for k, v in NEG.items()},
}
# ------------------------------------------------------------------ T14 補修：每站唯一一個鄉鎮（官方鄉鎮界）＋總覽卡用的小表
# 頁面原本用簡化過的鄉鎮多邊形判斷站在哪一區，界線上的站會被算兩次或算到鄰區。改成在這裡用官方鄉鎮界
# （內政部 town_1140318，TWD97 經緯度轉 EPSG:3826）給每站指定唯一一個鄉鎮；離區界不到 BORDER_M 公尺的站列出來，
# 有人工對照的照對照表。各鄉鎮站數加總必須等於各縣市站數、每站只屬一個鄉鎮，否則報錯停下。
TOWN_ZIP = f'{ROOT}/data/boundary/town_1140318.zip'
BORDER_M = 10
# 人工對照（依車站地址）：離區界不到 BORDER_M 公尺的 13 站，地址照臺北捷運公司官網車站資訊頁（2026-11-17 網頁上讀，只看網頁、沒有下載）。
# 和官方界相同的也寫進來，表示「查過、地址和官方界一致」。2026-11-16 版憑記憶填的 5 站裡，中山國中寫成松山區，官網地址是中山區，已改。
TOWN_MANUAL = {
    '公館': ('臺北市', '中正區', '臺北捷運公司官網車站地址：100046臺北市中正區羅斯福路4段64之1號B1（https://web.metro.taipei/pages2026/WebStation/039/1）'),
    '古亭': ('臺北市', '中正區', '臺北捷運公司官網車站地址：100032臺北市中正區羅斯福路2段164之1號B1（https://web.metro.taipei/pages2026/WebStation/041/1）'),
    '永安市場': ('新北市', '中和區', '臺北捷運公司官網車站地址：235066新北市中和區中和路388號（https://web.metro.taipei/pages2026/WebStation/046/1）'),
    '中山國中': ('臺北市', '中山區', '臺北捷運公司官網車站地址：104079臺北市中山區復興北路376號（https://web.metro.taipei/pages2026/WebStation/008/1）'),
    '六張犁': ('臺北市', '大安區', '臺北捷運公司官網車站地址：106039臺北市大安區和平東路3段168號（https://web.metro.taipei/pages2026/WebStation/013/1）'),
    '南京復興': ('臺北市', '松山區', '臺北捷運公司官網車站地址：105020臺北市松山區南京東路3段253號（https://web.metro.taipei/pages2026/WebStation/009/1）'),
    '麟光': ('臺北市', '大安區', '臺北捷運公司官網車站地址：106043臺北市大安區和平東路3段410號（https://web.metro.taipei/pages2026/WebStation/014/1）'),
    '台電大樓': ('臺北市', '中正區', '臺北捷運公司官網車站地址：100043臺北市中正區羅斯福路3段126之5號B1（https://web.metro.taipei/pages2026/WebStation/040/1）'),
    '中山': ('臺北市', '大同區', '臺北捷運公司官網車站地址：淡水信義線 103014臺北市大同區南京西路16號；松山新店線 103022臺北市大同區南京西路55號（https://web.metro.taipei/pages2026/WebStation/053/1）'),
    '雙連': ('臺北市', '大同區', '臺北捷運公司官網車站地址：103018臺北市大同區民生西路47號（https://web.metro.taipei/pages2026/WebStation/054/1）'),
    '民權西路': ('臺北市', '大同區', '臺北捷運公司官網車站地址：103045臺北市大同區民權西路72號（https://web.metro.taipei/pages2026/WebStation/055/1）'),
    '忠孝新生': ('臺北市', '大安區', '臺北捷運公司官網車站地址：106083臺北市大安區新生南路1段67號（https://web.metro.taipei/pages2026/WebStation/089/1）'),
    '東門': ('臺北市', '大安區', '臺北捷運公司官網車站地址：106007臺北市大安區信義路2段166號B1（https://web.metro.taipei/pages2026/WebStation/134/1）'),
}
import geopandas as gpd
from shapely.geometry import Point
tg = gpd.read_file('zip://' + TOWN_ZIP, layer='TOWN_MOI_1140318').to_crs(3826)
for s in stations:
    if s['x'] is None:
        s['tc'] = s['tt'] = None; s['trule'] = None
        continue
    p = Point(s['x'], s['y'])
    hit = tg[tg.geometry.contains(p)]
    dist = tg.geometry.boundary.distance(p)
    near = tg.assign(d=dist).sort_values('d').head(2)
    if len(hit) == 1:
        c0, t0 = hit.iloc[0]['COUNTYNAME'], hit.iloc[0]['TOWNNAME']
    elif len(hit) == 0:
        r0 = near.iloc[0]; c0, t0 = r0['COUNTYNAME'], r0['TOWNNAME']
        log(f'  {s["n"]} 不在任何鄉鎮界裡，取最近的 {c0}{t0}（{r0["d"]:.1f} 公尺）')
    else:
        die(f'{s["n"]} 同時落在 {len(hit)} 個鄉鎮界裡：{hit[["COUNTYNAME", "TOWNNAME"]].values.tolist()}')
    other = [r for r in near.itertuples() if (r.COUNTYNAME, r.TOWNNAME) != (c0, t0)]
    dmin = float(near.iloc[0]['d'])
    if s['n'] in TOWN_MANUAL:
        c1, t1, why = TOWN_MANUAL[s['n']]
        if not ((tg['COUNTYNAME'] == c1) & (tg['TOWNNAME'] == t1)).any():
            die(f'人工對照 {s["n"]} → {c1}{t1} 不是官方界裡的鄉鎮')
        s['tc'], s['tt'] = c1, t1
        s['trule'] = f'人工對照（依車站地址：{why}）；官方界判在 {c0}{t0}'
        log(f'  人工對照 {s["n"]}：官方界 {c0}{t0} → {c1}{t1}（離區界 {dmin:.1f} 公尺）')
    else:
        s['tc'], s['tt'] = c0, t0
        s['trule'] = '官方鄉鎮界' + (f'（離 {other[0].COUNTYNAME}{other[0].TOWNNAME} 的界線 {dmin:.1f} 公尺，地址沒有對）' if dmin < BORDER_M and other else '')
    if dmin < BORDER_M:
        log(f'  界線上的站（< {BORDER_M} 公尺）：{s["n"]} 官方界 {c0}{t0}，最近的界 {[(r.COUNTYNAME + r.TOWNNAME, round(r.d, 1)) for r in near.itertuples()]} → 用 {s["tc"]}{s["tt"]}')
miss_town = [m for m in TOWN_MANUAL if m not in SI]
if miss_town:
    die(f'人工對照裡的站名不在資料裡：{miss_town}')


def disp(n):
    return {'BL板橋': '板橋（板南線）', 'Y板橋': '板橋（環狀線）', '大橋頭站': '大橋頭'}.get(n, n)


def day_sum(arr):
    return sum(v for v in arr if v is not None) if arr else 0


Y26 = out_years['2026']['wd']
oi26 = set(out_years['2026']['onlyIn'])
ab26 = set(out_years['2026']['absent'])


def agg(idx):
    a = b = oi = 0; best = None; bv = -1
    for i in idx:
        if stations[i]['n'] in ab26:
            continue
        v = day_sum(Y26['in'][i]); a += v
        if v > bv:
            bv = v; best = i
        if stations[i]['n'] in oi26:
            oi += 1
        else:
            b += day_sum(Y26['out'][i])
    return {'k': len(idx), 'st': [disp(stations[i]['n']) for i in idx], 'in': a, 'out': b, 'oi': oi, 'best': best}


tw_idx, ct_idx = {}, {}
for i, s in enumerate(stations):
    if s.get('tc'):
        tw_idx.setdefault(s['tc'] + s['tt'], []).append(i)
        ct_idx.setdefault(s['tc'], []).append(i)
# 檢查：每站只屬一個鄉鎮；各縣市底下鄉鎮的站數加總＝縣市站數
nst = sum(1 for s in stations if s.get('tc'))
if sum(len(v) for v in tw_idx.values()) != nst or sum(len(v) for v in ct_idx.values()) != nst:
    die('站的鄉鎮歸屬有重複或遺漏')
for c, L in ct_idx.items():
    ss = sum(len(v) for k, v in tw_idx.items() if stations[v[0]]['tc'] == c)
    if ss != len(L):
        die(f'{c} 各鄉鎮站數加總 {ss} 不等於縣市站數 {len(L)}')
towns = {'meta': {
    'what': '總覽卡「捷運進出站人次」那一行用的小表：每站用官方鄉鎮界（內政部 town_1140318）指定唯一一個鄉鎮，界線上的站有人工對照的照對照表',
    'value': '2026-09 的 10 個平日，每站一天的進站加出站人次（平均一天，只加可以顯示的小時），再把範圍裡的站加起來',
    'borderM': BORDER_M,
    'manual': {k: list(v) for k, v in TOWN_MANUAL.items()},
    'border': [{'n': s['n'], 'town': s['tc'] + s['tt'], 'rule': s['trule']} for s in stations if s.get('trule') and s['trule'] != '官方鄉鎮界'],
    'check': {'stations': nst, 'byCounty': {c: len(L) for c, L in ct_idx.items()}, 'sumOfTowns': {c: sum(len(v) for v in tw_idx.values() if stations[v[0]]['tc'] == c) for c in ct_idx}},
},
    'county': {c: agg(L) for c, L in ct_idx.items()},
    'town': {k: agg(L) for k, L in tw_idx.items()}}
log('鄉鎮歸屬：', json.dumps(towns['meta']['check'], ensure_ascii=False))
for k in ('臺北市中正區', '臺北市大安區', '新北市中和區', '新北市永和區', '新北市板橋區', '臺北市信義區'):
    t = towns['town'].get(k)
    if t:
        log(f'  {k} {t["k"]} 站 進 {t["in"]} 出 {t["out"]} 合計 {t["in"] + t["out"]}：{"、".join(t["st"])}')

os.makedirs(A.out, exist_ok=True)
with open(f'{A.out}/towns.json', 'w', encoding='utf-8') as f:
    json.dump(towns, f, ensure_ascii=False, separators=(',', ':'))
mj = {'meta': meta, 'stations': [{'n': s['n'], 'x': s['x'], 'y': s['y'], 'pos': s['pos'], 'rule': s['rule'], 'county': s.get('tc'), 'town': s.get('tt'), 'townRule': s.get('trule')} for s in stations], 'years': out_years}
with open(f'{A.out}/metro.json', 'w', encoding='utf-8') as f:
    json.dump(mj, f, ensure_ascii=False, separators=(',', ':'))
with open(f'{A.out}/od.json', 'w', encoding='utf-8') as f:
    json.dump({'unit': '人次／天（全日平均）', 'topN': TOPN, 'minCell': MIN, 'years': od_years}, f, ensure_ascii=False, separators=(',', ':'))
sz = {fn: os.path.getsize(f'{A.out}/{fn}') for fn in ('metro.json', 'od.json', 'towns.json')}
log('輸出', sz, '合計', sum(sz.values()), '位元組', f'總時間 {time.time()-T0:.1f}s')
