"""T31：電網（示意）→ data/t31/ 下的檔（頁面打開開關才讀）。

輸出（EPSG:3826 整數公尺；線的座標是「第一點絕對、之後和前一點的差」）：
  data/t31/island.json      全島檔：345 千伏輸電線（只有線，不帶鐵塔）、有名字的發電廠、有名字的變電所、
                            台電清單裡各鄉鎮的變電所數、全國再生能源裝置容量逐年。開開關時讀。
  data/t31/<縣市>.json      各縣市檔：這個縣市（外加邊界外 1.5 公里）裡的全部輸電線（四級）與線上的鐵塔。進縣市才讀。
  data/t31/taipower/*.json  台電四個清單（從 theory_layer/staging/T31/ 複製過來，頁面不讀；這支程式讀）。

輸入（都是本機既有檔，不下載）：
  realestate_lvr/data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL，資料日期 2026-11-07；讀法和 build_t20c.py、build_rail3d.py 相同：pyogrio＋GDAL 的 OSM 驅動）
  realestate_lvr/data/boundary/town_1140318.zip（縣市界，和 build_roads.py 相同）
只讀本島（MAIN_CLIP）；離島沒有地圖檔，不收。

收什麼：
  線：power=line（power=minor_line、power=cable 不收；location=underground 的不收）。
      電壓照 voltage 標籤分四級：有 345000 → 345 千伏；否則有 161000 → 161；否則有 69000 → 69；其他（沒寫、或寫的不是這三種）→ 電壓不明。
  鐵塔：power=tower 的點，只收剛好是上面那些線的頂點的（座標相同）。
  發電廠：power=plant 的面，有名字的；同名、相距 3 公里內的合成一個。挑選規則見 PLANT_SKIP。
  變電所：power=substation 的面，有名字的。
  （T31 驗收後補修，2026-11-21：GDAL 把畫成封閉線的 power=plant／substation 放在 lines 圖層，
   第一版只讀 multipolygons 漏了離岸風場等。現在線圖層裡封閉的也轉成面收；變電所和多邊形圖層重複的不收。）
用法：nice -n 10 <家目錄>/.local/share/light-skills/venv/bin/python -I build_t31.py
  另可加環境變數 T31_CACHE=<資料夾>：把讀 OSM 的結果存成 pickle，重跑時直接用（開發用；正式輸出用不加的那一次）。
可重跑：同一份輸入跑兩次，輸出逐位元組相同（排序固定、數字四捨五入）。
"""
import json, math, os, pickle, re, time
from collections import defaultdict, Counter
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely
from shapely.geometry import Point
from shapely.ops import unary_union

T0 = time.time()
ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
TOWN = f'zip://{ROOT}/data/boundary/town_1140318.zip!TOWN_MOI_1140318.shp'
TW = f'{ROOT}/game_proto/taiwan_3d'
OUT = f'{TW}/data/t31'
TP = f'{OUT}/taipower'
LOGF = os.environ.get('T31_LOG') or f'{ROOT}/game_proto/theory_layer/reports/T31_shots/build_log.txt'   # B4a：可用環境變數改寫到別處
CACHE = os.environ.get('T31_CACHE')
MAIN_CLIP = shapely.box(140000, 2400000, 360000, 2810000)
OFF_ISLAND = ['澎湖縣', '金門縣', '連江縣']
SRC = 'OpenStreetMap 貢獻者（© OpenStreetMap contributors），ODbL 1.0；Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07'
VCLS = ['345 千伏', '161 千伏', '69 千伏', '電壓不明']
CTY_BUF = 1500.0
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
    sk = [c for c in ('osm_id', 'osm_way_id') if c in df.columns]
    for c in sk:
        df[c] = df[c].fillna('')
    df = df.sort_values(sk, kind='stable').reset_index(drop=True)
    print(f'  讀 OSM {key}（{layer}）：{len(df)} 筆，{time.time()-t:.1f} 秒', flush=True)
    if CACHE:
        os.makedirs(CACHE, exist_ok=True)
        pickle.dump(df, open(fn, 'wb'))
    return df


def enc(coords):
    """座標 → 整數差分（第一點絕對）。"""
    out, px, py = [], None, None
    for x, y in coords:
        if px is None:
            out += [x, y]
        else:
            out += [x - px, y - py]
        px, py = x, y
    return out


def vclass(v):
    vals = set(p.strip() for p in (v or '').split(';'))
    if '345000' in vals:
        return 0
    if '161000' in vals:
        return 1
    if '69000' in vals:
        return 2
    return 3


# ================================================================== 讀 OSM（一次一個）
lines = read('lines', 'lines', ['osm_id', 'name', 'other_tags'], "other_tags LIKE '%\"power\"=>%'")
mp = read('mp', 'multipolygons', ['osm_id', 'osm_way_id', 'name', 'other_tags'], "other_tags LIKE '%\"power\"=>%'")
pts = read('pts', 'points', ['osm_id', 'name', 'other_tags'], "other_tags LIKE '%\"power\"=>%'")
os.makedirs(OUT, exist_ok=True)
summary = {}

# ================================================================== 一、輸電線與鐵塔
pw = lines['tg'].map(lambda t: t.get('power', ''))
log('OSM power 線（本島框內）：', dict(sorted(Counter(pw).items(), key=lambda kv: (-kv[1], kv[0]))))
L = lines[pw == 'line'].copy()
under = L['tg'].map(lambda t: t.get('location', '') == 'underground')
log('power=line 標了 location=underground 的（不收）：', int(under.sum()), '條')
L = L[~under].reset_index(drop=True)
L['v'] = L['tg'].map(lambda t: t.get('voltage', ''))
L['c'] = L['v'].map(vclass)
L['m'] = L.geometry.length
odd = L[(L['c'] == 3) & (L['v'] != '')]
log('voltage 有寫、但不是 345000／161000／69000 的（歸電壓不明）：', len(odd), '條', sorted(set(odd['v'])))
multi = L[L['v'].str.contains(';')]
log('voltage 有好幾個值（照最高的那個已知電壓分級）：', len(multi), '條，約', round(multi['m'].sum() / 1000, 1), '公里')
per = {}
for c in range(4):
    s = L[L['c'] == c]
    per[VCLS[c]] = dict(n=int(len(s)), km=round(float(s['m'].sum()) / 1000, 1))
nl, km = int(len(L)), round(float(L['m'].sum()) / 1000, 1)
summary['lines'] = dict(n=nl, km=km, byClass=per, unknownShareN=round(per['電壓不明']['n'] / nl, 3), unknownShareKm=round(per['電壓不明']['km'] / km, 3),
                        multiValueN=int(len(multi)), multiValueKm=round(float(multi['m'].sum()) / 1000, 1), oddValues=sorted(set(odd['v'])), undergroundSkipped=int(under.sum()),
                        minorLineSkipped=int((pw == 'minor_line').sum()), cableSkipped=int((pw == 'cable').sum()))
log('收的輸電線：', nl, '條，約', km, '公里；各級', per)

ppw = pts['tg'].map(lambda t: t.get('power', ''))
T = pts[ppw == 'tower']
tower_set = set()
for g in T.geometry.values:
    tower_set.add((round(g.x, 1), round(g.y, 1)))   # 同一個節點，點圖層和線圖層換座標後尾數會差一點點：比到 0.1 公尺
log('OSM power=tower 點（本島框內）：', len(T), '座；有 height 標籤的', int(T['tg'].map(lambda t: 'height' in t).sum()), '座')

# 每條線的頂點：整數公尺、是不是鐵塔
LN = []
on_line_towers = set()
for i, r in L.iterrows():
    cs = list(r.geometry.coords)
    xy, isT = [], []
    for x, y in cs:
        t = (round(x, 1), round(y, 1)) in tower_set
        if t:
            on_line_towers.add((round(x, 1), round(y, 1)))
        xy.append((int(round(x)), int(round(y))))
        isT.append(t)
    LN.append(dict(c=int(r['c']), n=r['name'], v=r['v'], xy=xy, t=isT, id=str(r['osm_id'])))
nT_line = len(on_line_towers)
by_c_t = Counter()
for ln in LN:
    by_c_t[ln['c']] += sum(ln['t'])
summary['towers'] = dict(osm=int(len(T)), onIncludedLines=nT_line, notOnIncludedLines=int(len(T)) - nT_line,
                         towerVertexByClass={VCLS[c]: int(by_c_t[c]) for c in range(4)})
nv = sum(len(l['xy']) for l in LN)
log('鐵塔：落在收的線上的', nT_line, '座（不在這些線上的', len(T) - nT_line, '座不畫）；線的頂點共', nv, '個，其中鐵塔頂點', sum(by_c_t.values()))


def line_rec(ln, i0=0, i1=None):
    xy = ln['xy'][i0:i1]
    tt = ln['t'][i0:i1]
    nt = [k for k, t in enumerate(tt) if not t]
    return [ln['c'], ln['n'], enc(xy), nt]


# ================================================================== 二、發電廠
mpw = mp['tg'].map(lambda t: t.get('power', ''))


def closed_ways(kind):
    """GDAL 把 power=plant／substation 的封閉線放在 lines 圖層，不放 multipolygons（T31 驗收找到的）。
    這裡把線圖層裡頭尾相接、至少 4 點的轉成面；沒封閉的不收（記數）。"""
    s = lines[pw == kind]
    rows, open_n = [], 0
    for _, r in s.iterrows():
        g = r.geometry
        cs = list(g.coords) if g.geom_type == 'LineString' else []
        if len(cs) >= 4 and cs[0] == cs[-1]:
            pg = shapely.make_valid(shapely.Polygon(cs))
            rows.append(dict(osm_id='', osm_way_id=r['osm_id'], name=r['name'], other_tags=r['other_tags'], tg=r['tg'], geometry=pg, frm='lines'))
        else:
            open_n += 1
    df = gpd.GeoDataFrame(rows, columns=['osm_id', 'osm_way_id', 'name', 'other_tags', 'tg', 'geometry', 'frm'], geometry='geometry', crs=lines.crs)
    return df, int(len(s)), open_n


PLw, n_plw, open_plw = closed_ways('plant')
log('OSM power=plant 封閉線（線圖層，本島框內）：', n_plw, '條；封閉的', len(PLw), '個（有名字', int((PLw['name'] != '').sum()), '）；沒封閉不收', open_plw)
PLm = mp[(mpw == 'plant')].copy()
PLm['frm'] = 'mp'
log('OSM power=plant 面（多邊形圖層，本島框內）：', len(PLm), '個；有名字', int((PLm['name'] != '').sum()), '個；power=plant 點：', int((ppw == 'plant').sum()))
PL = pd.concat([PLm, PLw], ignore_index=True)
PL = gpd.GeoDataFrame(PL, geometry='geometry', crs=mp.crs)
PL = PL[PL['name'] != ''].copy()
# 不收的：名字寫的是預定地、施工處、訓練中心、服務所、港區（不是發電中的廠）；名字只是通稱（太陽能電站、太陽能、漁電共生、活動中心）而且沒有容量的
PLANT_SKIP_WORDS = ['預定地', '施工處', '訓練中心', '服務所', '港區']
PLANT_GENERIC = ['太陽能電站', '太陽能', '漁電共生', '活動中心', '焚化爐', '水力發電廠', '變電所', 'solar panels']   # 後兩個是 T31 補修讀線圖層後多出來的通稱


def cap_mw(s):
    m = re.match(r'^\s*([0-9.]+)\s*(MW|kW|GW)\s*$', s or '', re.I)
    if not m:
        return None
    v = float(m.group(1))
    u = m.group(2).lower()
    return v / 1000 if u == 'kw' else (v * 1000 if u == 'gw' else v)


SRCZH = {'coal': '燃煤', 'gas': '燃氣', 'oil': '燃油', 'diesel': '柴油', 'nuclear': '核能', 'hydro': '水力', 'solar': '太陽能', 'wind': '風力',
         'waste': '垃圾焚化', 'biogas': '沼氣', 'biomass': '生質', 'geothermal': '地熱'}
KINDS = ['火力', '水力', '核能', '風力', '太陽能', '抽蓄', '其他']


def kind_of(name, src, method):
    ss = [s for s in src.split(';') if s]
    if '抽蓄' in name or method == 'water-pumped-storage':
        return 5, '名字或 plant:method'
    if ss:
        s0 = ss[0]
        if s0 in ('coal', 'gas', 'oil', 'diesel'):
            return 0, 'plant:source'
        if s0 == 'hydro':
            return 1, 'plant:source'
        if s0 == 'nuclear':
            return 2, 'plant:source'
        if s0 == 'wind':
            return 3, 'plant:source'
        if s0 == 'solar':
            return 4, 'plant:source'
        return 6, 'plant:source'
    for w, k in (('核能', 2), ('水力', 1), ('火力', 0), ('風力', 3), ('光電', 4), ('太陽', 4)):
        if w in name:
            return k, '名字（OSM 沒寫 plant:source）'
    return 6, 'OSM 沒寫'


skipped = []
groups = defaultdict(list)
for _, r in PL.iterrows():
    nm = r['name'].strip()
    tg = r['tg']
    cap = cap_mw(tg.get('plant:output:electricity', ''))
    if any(w in nm for w in PLANT_SKIP_WORDS) or (nm in PLANT_GENERIC and cap is None):
        skipped.append(nm)
        continue
    groups[nm].append((r.geometry, tg, cap, r['frm']))
log('發電廠不收（名字是預定地、施工處等，或通稱又沒容量）：', len(skipped), '個', sorted(skipped))


def norm(s):
    s = s.replace('臺', '台').replace(' ', '').replace('　', '')
    if s.startswith('台電公司'):
        s = s[4:]
    if s.startswith('台電'):
        s = s[2:]
    return s.replace('火力發電廠', '發電廠')


tp_pl = json.load(open(f'{TP}/t31_plants.json', encoding='utf-8'))
tp_rs = json.load(open(f'{TP}/t31_renew_sites.json', encoding='utf-8'))
tp_by = {norm(p['name']): p for p in tp_pl['plants']}
CTY_PRE = ['台北', '新北', '桃園', '台中', '台南', '高雄', '基隆', '新竹', '苗栗', '彰化', '南投', '雲林', '嘉義', '屏東', '宜蘭', '花蓮', '台東']


def rnorm(s):
    s = norm(s)
    for suf in ('太陽光電發電站', '風力發電站', '風力發電區', '太陽光電廠', '光電場', '發電站', '發電廠', '電廠'):
        if s.endswith(suf):
            s = s[:-len(suf)]
            break
    for p in CTY_PRE:
        if s.startswith(p) and len(s) > len(p):
            s = s[len(p):]
            break
    return s


RS_KIND = {'陸域風力': 3, '離岸風力': 3, '太陽能': 4, '地熱': 6}
rs_by = defaultdict(list)
for s in tp_rs['sites']:
    rs_by[(rnorm(s['station']), RS_KIND.get(s['type'], 6))].append(s)

plants, tp_used, rs_used = [], Counter(), Counter()
allcl = []
for nm in sorted(groups):
    items = groups[nm]
    # 同名的：相距 3 公里內合成一個（其餘各自一個）
    clusters = []
    for g, tg, cap, frm in items:
        c = g.representative_point()
        for cl in clusters:
            if cl['c'].distance(c) < 3000:
                cl['g'].append(g); cl['tg'].append(tg); cl['cap'].append(cap); cl['frm'].append(frm)
                break
        else:
            clusters.append(dict(c=c, g=[g], tg=[tg], cap=[cap], frm=[frm]))
    for cl in clusters:
        u = unary_union(cl['g'])
        cl['nm'] = nm
        cl['p'] = u.representative_point() if u.geom_type != 'Polygon' or not u.contains(u.centroid) else u.centroid
        src = next((t.get('plant:source', '') for t in cl['tg'] if t.get('plant:source')), '')
        mth = next((t.get('plant:method', '') for t in cl['tg'] if t.get('plant:method')), '')
        cl['k'], cl['kby'] = kind_of(nm, src, mth)
        allcl.append(cl)
# B4a（2026-11-21）：同一座電廠在 OSM 有不同名字的兩三塊（例：「台電大潭發電廠」與「大潭發電廠」）畫出重複的記號。
# 規則：同類型、代表點相距 1.5 公里內、名字互相包含（「臺」「台」視為相同、去掉空白）的併成一個；名字用最短的那個，其他名字記在 aka。
MERGE_M = 1500


def cnorm(s):
    return s.replace('臺', '台').replace(' ', '').replace('　', '')


par = list(range(len(allcl)))


def root(i):
    while par[i] != i:
        par[i] = par[par[i]]
        i = par[i]
    return i


for i in range(len(allcl)):
    for j in range(i + 1, len(allcl)):
        a, b = allcl[i], allcl[j]
        if a['k'] != b['k'] or a['p'].distance(b['p']) >= MERGE_M:
            continue
        na, nb = cnorm(a['nm']), cnorm(b['nm'])
        if na in nb or nb in na:
            par[root(j)] = root(i)
# B4a 驗收後補修（2026-11-21）：同一個廠區、名字寫法差太多（中英文、加了機組名）的，照下表人工指定併成一個。
# 每組第一個名字是畫面上寫的名字，類型也照它；其他名字要在它 3 公里內才併，找不到就停下來（不默默略過）。
MANUAL_MERGE = [
    ['麥寮發電廠', 'Mailiao Formosa Petrochemical Power Plant', 'Mailiao RF-CFB Power Station'],
    ['興達發電廠', '3900MW興達複循環燃煤電廠'],
]
MANUAL_M = 3000
manual_main = {}
for grp in MANUAL_MERGE:
    mains = [i for i, c in enumerate(allcl) if c['nm'] == grp[0]]
    assert len(mains) == 1, ('人工合併：找不到或不只一個', grp[0], len(mains))
    m = mains[0]
    manual_main[grp[0]] = m
    for other in grp[1:]:
        hit = [i for i, c in enumerate(allcl) if c['nm'] == other and c['p'].distance(allcl[m]['p']) < MANUAL_M]
        assert len(hit) == 1, ('人工合併：找不到或不只一個', other, len(hit))
        par[root(hit[0])] = root(m)
merged_groups = defaultdict(list)
for i, cl in enumerate(allcl):
    merged_groups[root(i)].append(cl)
merged_log = []
for gi in sorted(merged_groups):
    cls = merged_groups[gi]
    names = sorted({c['nm'] for c in cls}, key=lambda s: (len(s), s))
    main = next((allcl[manual_main[n]] for n in names if n in manual_main and any(c is allcl[manual_main[n]] for c in cls)), None)
    if main is not None:
        names = [main['nm']] + [n for n in names if n != main['nm']]
    nm = names[0]
    aka = names[1:]
    if aka:
        merged_log.append([nm] + aka)
    G = [g for c in cls for g in c['g']]
    TG = [t for c in cls for t in c['tg']]
    CAP = [x for c in cls for x in c['cap']]
    FRM = [f for c in cls for f in c['frm']]
    cl = dict(g=G, tg=TG, cap=CAP, frm=FRM)
    if True:
        u = unary_union(cl['g'])
        p = u.representative_point() if u.geom_type != 'Polygon' or not u.contains(u.centroid) else u.centroid
        src = next((t.get('plant:source', '') for t in cl['tg'] if t.get('plant:source')), '')
        mth = next((t.get('plant:method', '') for t in cl['tg'] if t.get('plant:method')), '')
        k, kby = kind_of(nm, src, mth)
        ref = main if main is not None else cls[0]
        if k != ref['k']:
            k, kby = ref['k'], ref['kby']
        caps = [c for c in cl['cap'] if c is not None]
        cap = round(max(caps), 3) if caps else None   # 同名合起來的幾塊，取寫得最大的那個（多半是整廠的數字重複寫在每一塊上）
        rec = dict(n=nm, x=int(round(p.x)), y=int(round(p.y)), k=k, kby=kby, src=';'.join(SRCZH.get(s, s) for s in src.split(';') if s), cap=cap, parts=len(cl['g']),
                   aKm2=round(u.area / 1e6, 3), fromWays=all(f == 'lines' for f in cl['frm']), aka=aka or None)
        if main is not None:
            rec['man'] = 1   # 照人工清單併的
        tp = next((tp_by[norm(x)] for x in names if norm(x) in tp_by), None)
        if tp:
            yrs = sorted(u_['start'][:4] for u_ in tp['units'] if u_.get('start'))
            rec['tp'] = dict(name=tp['name'], fuels=tp['fuels'], capKw=tp['capKw'], units=tp['unitCount'], y0=yrs[0] if yrs else None, y1=yrs[-1] if yrs else None)
            tp_used[tp['name']] += 1
        rs = next((rs_by[(rnorm(x), k)] for x in names if (rnorm(x), k) in rs_by), None)
        if rs:
            rec['rs'] = dict(name=rs[0]['station'], type=rs[0]['type'], capKw=sum(s['capKw'] for s in rs), turbines=sum((s['turbines'] or 0) for s in rs) or None,
                             sites=len(rs), status=sorted(set(s['status'] for s in rs)))
            rs_used[rs[0]['station']] += 1
        plants.append(rec)
plants.sort(key=lambda r: (r['k'], r['n'], r['x'], r['y']))
log('B4a：同類型、1.5 公里內、名字互相包含而併成一個的：', len(merged_log), '組', merged_log)
log('B4a 補修：人工指定併成一個的：', len(MANUAL_MERGE), '組', MANUAL_MERGE)
TIER = [100, 1000]   # MW：< 100 小、100–1000 中、≥ 1000 大


def tier(r):
    c = r['cap'] if r['cap'] is not None else (r['tp']['capKw'] / 1000 if r.get('tp') else (r['rs']['capKw'] / 1000 if r.get('rs') else None))
    if c is None:
        return None, None
    return (0 if c < TIER[0] else (1 if c < TIER[1] else 2)), ('OSM' if r['cap'] is not None else ('台電清單' if r.get('tp') else '台電再生能源場址'))


for r in plants:
    r['tier'], r['tierBy'] = tier(r)
kc = Counter(KINDS[r['k']] for r in plants)
log('收的發電廠：', len(plants), '個（同名合併後）；類型', dict(sorted(kc.items(), key=lambda kv: KINDS.index(kv[0]))),
    '；有 OSM 容量', sum(1 for r in plants if r['cap'] is not None), '；分級', dict(Counter(str(r['tier']) for r in plants)), '；分級來源', dict(Counter(str(r['tierBy']) for r in plants)))
log('對上台電水火力清單：', len(tp_used), '座', sorted(tp_used.items()))
log('台電水火力清單對不上 OSM 名字的：', sorted(p['name'] for p in tp_pl['plants'] if p['name'] not in tp_used))
log('對上台電再生能源場址：', len(rs_used), '站', sorted(rs_used.items()))
summary['plants'] = dict(osmPolys=int((mpw == 'plant').sum()), osmClosedWays=int(len(PLw)), osmNamed=int(len(PL)),
                         osmNamedFromWays=int((PL['frm'] == 'lines').sum()), fromWaysKept=sum(1 for r in plants if r['fromWays']), skipped=sorted(skipped), kept=len(plants), byKind=dict(kc),
                         withOsmCap=sum(1 for r in plants if r['cap'] is not None), tier=dict(Counter(str(r['tier']) for r in plants)),
                         tpMatched=sorted(tp_used), tpUnmatched=sorted(p['name'] for p in tp_pl['plants'] if p['name'] not in tp_used), rsMatched=sorted(rs_used), mergedSimilar=merged_log)

# ================================================================== 三、變電所
SB = mp[(mpw == 'substation') & (mp['name'] != '')].copy()
subs = []
for _, r in SB.iterrows():
    g = r.geometry
    p = g.representative_point()
    subs.append(dict(n=r['name'].strip(), x=int(round(p.x)), y=int(round(p.y)), v=r['tg'].get('voltage', '')))
n_sub_mp = len(subs)
# 線圖層的封閉線（GDAL 把 power=substation 的封閉線放這裡）：和多邊形圖層重複的不收
#   重複＝這塊的代表點落在多邊形圖層某個變電所面裡，或同名、相距 1 公里內
SBw, n_sbw, open_sbw = closed_ways('substation')
SBw = SBw[SBw['name'] != ''].reset_index(drop=True)
mp_sb_geoms = list(mp[(mpw == 'substation')].geometry.values)
mp_sb_tree = shapely.STRtree(mp_sb_geoms)
dup_sb = []
for _, r in SBw.iterrows():
    p = r.geometry.representative_point()
    nm = r['name'].strip()
    hit = any(mp_sb_geoms[i].contains(p) for i in mp_sb_tree.query(p))
    if not hit:
        hit = any(s['n'] == nm and math.hypot(s['x'] - p.x, s['y'] - p.y) < 1000 for s in subs[:n_sub_mp])
    if hit:
        dup_sb.append(nm)
        continue
    subs.append(dict(n=nm, x=int(round(p.x)), y=int(round(p.y)), v=r['tg'].get('voltage', '')))
subs.sort(key=lambda s: (s['n'], s['x'], s['y']))
log('OSM power=substation 面（多邊形圖層，本島框內）：', int((mpw == 'substation').sum()), '個；有名字的', n_sub_mp, '個；power=substation 點', int((ppw == 'substation').sum()), '個（不收）')
log('OSM power=substation 封閉線（線圖層，本島框內）：', n_sbw, '條；沒封閉不收', open_sbw, '；封閉又有名字的', len(SBw), '個；和多邊形圖層重複不收', len(dup_sb), sorted(dup_sb))
log('收的變電所：', len(subs), '個；名字有「超高壓」的', sum(1 for s in subs if '超高壓' in s['n']), '個')
summary['substations'] = dict(osm=int((mpw == 'substation').sum()), osmClosedWays=int(n_sbw - open_sbw), named=len(subs), namedFromMp=n_sub_mp,
                              namedFromWays=len(subs) - n_sub_mp, dupSkipped=len(dup_sb))

tp_sb = json.load(open(f'{TP}/t31_substations.json', encoding='utf-8'))
town_n = Counter(s['key'] for s in tp_sb['substations'] if s['key'])   # 頁面的鄉鎮 key；新竹市、嘉義市頁面不分區，key 就是市名
log('台電變電所清單：', len(tp_sb['substations']), '所；對到頁面鄉鎮 key 的', sum(town_n.values()), '所（', len(town_n), '個 key）；沒對到的',
    len(tp_sb['substations']) - sum(town_n.values()), '所（只到縣市或對不上，不算進任何鄉鎮）')

nat = json.load(open(f'{TP}/t31_renew_national.json', encoding='utf-8'))

# ================================================================== 四、縣市界與分檔
t = gpd.read_file(TOWN)[['COUNTYNAME', 'geometry']].to_crs(3826)
t = t[~t.COUNTYNAME.isin(OFF_ISLAND)].copy()
t['geometry'] = t.geometry.clip_by_rect(*MAIN_CLIP.bounds)
t = t[~t.geometry.is_empty]
county = t.dissolve('COUNTYNAME')
county['geometry'] = shapely.make_valid(county.geometry.values)
log('本島縣市：', len(county))

sizes = {}


def wjson(fn, obj):
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
    open(fn, 'w', encoding='utf-8').write(s)
    sizes[os.path.basename(fn)] = len(s.encode('utf-8'))
    return len(s.encode('utf-8'))


ABOUT = {
    '來源': SRC,
    '收什麼': 'power=line（輸電線；power=minor_line、power=cable 不收，location=underground 的不收）；power=tower（只收剛好是這些線頂點的）；power=plant、power=substation 的面（有名字的；OSM 畫成封閉線的也收，轉成面）。',
    '電壓分級': '照 voltage 標籤：有 345000 算 345 千伏；否則有 161000 算 161；否則有 69000 算 69；沒寫或寫法不是這三種的算電壓不明。一條線寫好幾個值的，照最高的那個分。',
    '缺口': 'OSM 是志願者畫的：低電壓的支線缺很多；地下電纜（市區很多）幾乎沒有。缺的地方是資料沒有，不代表沒有電線。',
    '發電廠挑選': '名字有「預定地、施工處、訓練中心、服務所、港區」的不收；名字只是「太陽能電站、太陽能、漁電共生、活動中心、焚化爐、水力發電廠、變電所、solar panels」這種通稱又沒寫容量的不收；同名、相距 3 公里內的合成一個；另外，同類型、相距 1.5 公里內、名字互相包含的（例如「台電大潭發電廠」與「大潭發電廠」）也併成一個，名字用最短的那個。同一個廠區、名字寫法差太多的兩組照人工清單併成一個：麥寮（麥寮發電廠、Mailiao Formosa Petrochemical Power Plant、Mailiao RF-CFB Power Station）、興達（興達發電廠、3900MW興達複循環燃煤電廠），名字與類型照前面那個。',
    '類型': '照 OSM plant:source；名字有「抽蓄」的算抽蓄；沒寫 plant:source 的照名字（核能、水力、火力、風力、光電、太陽）判斷，都沒有就算其他。',
    '容量分級': '照裝置容量分三級：未滿 100 MW、100–1000 MW、1000 MW 以上；先用 OSM 寫的，OSM 沒寫才用對上名字的台電清單。都沒有的不分級。不是排名。',
    '台電清單': '台灣電力公司「水火力發電廠位置及機組設備」（只有台電的水力、火力）、「再生能源各場址」（只有台電自己的）、「二次變電所主變裝置容量」，政府資料開放授權條款第 1 版；只用名字對 OSM，對不上的不補。台電清單沒有座標，不拿來定位。',
}

# P1（2026-11-26）：公開前，發電廠、變電所的名字若含私人單位字樣，改成類型，不留原名。
# 公營單位（台電、中油、台水、台糖、臺鐵、高鐵、捷運等）不算；對上台電清單（tp）或台電再生能源場址（rs）的也不算。
# 只改輸出的名字欄；比對、合併、排序都照原名先做完，數字與順序不變。
PRIV_CO = ['股份有限公司', '有限公司', '公司', '企業', '工業', '科技', '鋼鐵', '廣場',
           'Petrochemical', 'Corporation', 'Corp.', 'Co.,', 'Ltd', 'Inc.', 'Company', 'Steel', 'Industr', 'Technolog']
PRIV_PV = ['光電']
PUBLIC = ['台電', '臺電', '台灣電力', '臺灣電力', '中油', '台水', '臺水', '自來水', '台糖', '臺糖', '臺鐵', '台鐵', '高鐵', '捷運']
PLACE_OK = ['工業區', '科技園區', '科學園區']   # 地名裡的字，不算私人單位


def priv_kind(nm):
    s = nm
    for w in PLACE_OK:
        s = s.replace(w, '')
    if any(w in s for w in PUBLIC):
        return None
    if any(w in s for w in PRIV_CO):
        return 'co'
    if any(w in s for w in PRIV_PV):
        return 'pv'
    return None


pub_renamed = []


def pub_plant(r):
    if r.get('tp') or r.get('rs'):
        return r['n'], r['aka']
    aka = [x for x in (r['aka'] or []) if not priv_kind(x)] or None
    k = priv_kind(r['n'])
    if k:
        nm = '民營發電廠' if k == 'co' else '太陽光電場'
        pub_renamed.append(['發電廠', nm])
        return nm, None
    return r['n'], aka


def pub_sub(n):
    if priv_kind(n):
        pub_renamed.append(['變電所', '用戶變電所'])
        return '用戶變電所'
    return n


ABOUT['發電廠挑選'] = ABOUT['發電廠挑選'].replace('麥寮（麥寮發電廠、Mailiao Formosa Petrochemical Power Plant、Mailiao RF-CFB Power Station）', '麥寮（麥寮發電廠與兩塊英文名的區塊）')
ABOUT['名字'] = '名字含私人單位字樣（公司、企業、工業、科技、鋼鐵、光電、廣場等；台電、中油、台水、台糖、臺鐵、高鐵、捷運等公營單位不算；對上台電清單的不算）的發電廠、變電所，名字改寫成類型（民營發電廠、太陽光電場、用戶變電所），不列原名。'
for _p in plants:
    _p['n'], _p['aka'] = pub_plant(_p)
for _s in subs:
    _s['n'] = pub_sub(_s['n'])
summary['plants']['mergedSimilar'] = [[('（名字不列）' if priv_kind(x) else x) for x in g] for g in merged_log]
summary['plants']['skipped'] = [('（名字不列）' if priv_kind(x) else x) for x in summary['plants']['skipped']]
log('P1：名字改成類型的：', len(pub_renamed), '個', dict(Counter(tuple(x) for x in pub_renamed)))

isl = dict(about=ABOUT, kinds=KINDS, vcls=VCLS,
           lines=[line_rec(l) for l in LN if l['c'] == 0],
           plants=[[r['n'], r['x'], r['y'], r['k'], r['cap'], r['tier'], r['src'], r['kby'], r['parts'], r.get('tp'), r.get('rs'), r['tierBy'], r['aka']] + ([1] if r.get('man') else []) for r in plants],
           subs=[[s['n'], s['x'], s['y'], s['v']] for s in subs],
           townSubs=dict(sorted(town_n.items())),
           tpSubsMeta=dict(count=len(tp_sb['substations']), dataTime=tp_sb['meta'].get('dataTime'), note='台電公開主變容量的二次變電所清單（依名稱判斷是二次變電所），不是全部變電所；位置只到鄉鎮，不拿來定位'),
           national=dict(unit='萬瓩', rows=[[y['roc'], y['year'], y['wind'], y['solar'], y['other'], y['total']] for y in nat['years']], dataTime=nat['meta'].get('dataTime'), note=nat['meta'].get('unit')),
           summary=summary)

# 各縣市檔
cty_files = {}
for name, row in county.iterrows():
    poly = row.geometry.buffer(CTY_BUF)
    pp = shapely.prepared.prep(poly)
    recs = []
    nt_c = 0
    kmc = 0.0
    for ln in LN:
        ins = [pp.contains(Point(x, y)) for x, y in ln['xy']]
        if not any(ins):
            # 兩個頂點都在外面、但中間穿過縣市（長跨距）
            if not shapely.LineString(ln['xy']).intersects(poly):
                continue
            ins = [True] * len(ins)
        n = len(ins)
        keep = [False] * n
        for i in range(n):
            if ins[i] or (i > 0 and ins[i - 1]) or (i + 1 < n and ins[i + 1]):
                keep[i] = True
        i = 0
        while i < n:
            if not keep[i]:
                i += 1
                continue
            j = i
            while j < n and keep[j]:
                j += 1
            if j - i >= 2:
                recs.append(line_rec(ln, i, j))
                nt_c += sum(ln['t'][i:j])
                kmc += sum(math.dist(ln['xy'][q], ln['xy'][q + 1]) for q in range(i, j - 1)) / 1000
            i = j
    obj = dict(county=name, vcls=VCLS, lines=recs)
    b = wjson(f'{OUT}/{name}.json', obj)
    cty_files[name] = dict(bytes=b, runs=len(recs), towers=nt_c, km=round(kmc, 1))
    log(f'{name}：{b} bytes，線段 {len(recs)}，鐵塔 {nt_c}，約 {kmc:.0f} 公里')

isl['countyFiles'] = {k: v['bytes'] for k, v in sorted(cty_files.items())}
b = wjson(f'{OUT}/island.json', isl)
tot = b + sum(v['bytes'] for v in cty_files.values())
log('全島檔 island.json：', b, 'bytes；345 千伏線', len(isl['lines']), '條；發電廠', len(isl['plants']), '；變電所', len(isl['subs']))
log('合計（全島＋各縣市檔）：', tot, 'bytes；最大的縣市檔', max(cty_files.items(), key=lambda kv: kv[1]['bytes']))
os.makedirs(os.path.dirname(LOGF), exist_ok=True)
open(LOGF, 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')
print(f'完成，{time.time()-T0:.1f} 秒')
