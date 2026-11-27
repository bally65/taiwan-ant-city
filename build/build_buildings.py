"""OSM 建物 → 每個縣市一個精簡積木檔（給地圖檔用）。

輸入：data/osm/taiwan-latest.osm.pbf（Geofabrik，ODbL）、鄉鎮界線、warehouse 的 sale_tx_hist（只用區層級統計）。
輸出：taiwan_3d/data/bld/<縣市>.bin、.b64.txt、bld_meta.json。
每棟 9 bytes（小端）：x,y uint16（origin＋值×unit，公尺）；w,l uint8（×2 公尺）；angle uint8（×180/256 度）；
floors uint8；flags uint8（bit0＝樓層是估計，bit1–3＝種類 0 住宅 1 商業 2 工業倉儲 3 公共 4 其他）。
形狀是與原輪廓等面積的旋轉矩形，不是原輪廓。成交資料只取區層級中位數，不接到單棟。

用 light-skills venv 的 python -I 跑。
"""
import base64, json, os, re, sqlite3, struct, sys
import geopandas as gpd, numpy as np, pandas as pd, pyogrio, shapely

ROOT = '<資料根目錄>'
PBF = f'{ROOT}/data/osm/taiwan-latest.osm.pbf'
OUT = f'{ROOT}/game_proto/taiwan_3d/data/bld'
MIN_GROUP = 10
os.makedirs(OUT, exist_ok=True)

def tag(s, k):
    if not isinstance(s, str): return None
    m = re.search(r'"%s"=>"([^"]*)"' % re.escape(k), s)
    return m.group(1) if m else None

g = pyogrio.read_dataframe(PBF, layer='multipolygons', columns=['building', 'other_tags'], where='building IS NOT NULL')
raw = len(g)
g = g[~g.building.isin(['no', 'ruins', 'construction', 'collapsed', 'demolished'])].copy()
g['lvl'] = pd.to_numeric(g.other_tags.map(lambda s: tag(s, 'building:levels')), errors='coerce')
g['h'] = pd.to_numeric(g.other_tags.map(lambda s: tag(s, 'height')), errors='coerce')
g = g.drop(columns='other_tags').to_crs(3826)
g = g[g.geometry.is_valid | True].copy()
g['area'] = g.geometry.area
small = int((g.area < 20).sum())
g = g[g.area >= 20].copy()

t = gpd.read_file(f'zip://{ROOT}/data/boundary/town_1140318.zip', layer='TOWN_MOI_1140318').to_crs(3826)[['COUNTYNAME', 'TOWNNAME', 'geometry']]
pts = gpd.GeoDataFrame(g.drop(columns='geometry'), geometry=g.representative_point(), crs=3826)
j = gpd.sjoin(pts, t, predicate='within', how='left')
j = j[~j.index.duplicated()]
g['county'] = j.COUNTYNAME
g['town'] = j.TOWNNAME
outside = int(g.county.isna().sum())
g = g[g.county.notna()].copy()

# 區層級的典型樓層（只留成交數夠多的組）
con = sqlite3.connect(f'file:{ROOT}/warehouse/taiwan_region.sqlite?mode=ro', uri=True)
s = pd.read_sql('select 區, 建物型態, 總樓層數 f from sale_tx_hist where 總樓層數 is not null', con)
con.close()
CN = dict(zip('一二三四五六七八九', range(1, 10)))
def parse_floor(v):
    v = str(v).replace('層', '').strip()
    if re.fullmatch(r'\d+(\.0+)?', v): return float(v)
    if not v or any(c not in '一二三四五六七八九十' for c in v): return float('nan')
    if '十' not in v: return float(CN[v]) if len(v) == 1 else float('nan')
    a, _, b = v.partition('十')
    return float((CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0))
s['f'] = s.f.map(parse_floor)
s = s[s.f.between(1, 120)]
print(s.建物型態.value_counts().to_string())
def med(mask):
    x = s[mask].groupby('區').f.agg(['median', 'size'])
    return x[x['size'] >= MIN_GROUP]['median'].to_dict()
HOUSE = med(s.建物型態.astype(str).str.contains('透天'))
APT = med(s.建物型態.astype(str).str.contains('公寓|華廈|住宅大樓'))
def key(c, tw):
    return (c + tw).replace('台', '臺') if c not in ('新竹市', '嘉義市') else c

RES = {'house', 'terrace', 'detached', 'residential', 'apartments', 'semidetached_house', 'dormitory', 'farm', 'bungalow'}
COM = {'commercial', 'retail', 'office', 'hotel', 'supermarket', 'kiosk'}
IND = {'industrial', 'warehouse', 'storage_tank', 'factory', 'manufacture', 'hangar', 'greenhouse', 'barn', 'shed', 'farm_auxiliary', 'garage', 'garages', 'parking', 'service'}
PUB = {'school', 'university', 'college', 'kindergarten', 'hospital', 'public', 'government', 'civic', 'temple', 'church', 'shrine', 'train_station', 'transportation', 'stadium', 'sports_hall', 'mosque', 'religious'}
def cls(b):
    return 0 if b in RES else 1 if b in COM else 2 if b in IND else 3 if b in PUB else 4

def estimate(b, area, k):
    h = HOUSE.get(k, 3.0); a = APT.get(k, 5.0)
    if b in ('house', 'terrace', 'detached', 'semidetached_house', 'farm', 'bungalow'): return h
    if b in ('apartments', 'dormitory'): return a if area >= 150 else h
    if b == 'residential': return a if area >= 250 else h
    if b == 'yes': return min(a, 6) if area >= 400 else 2
    if b in IND: return 1
    if b in ('school', 'university', 'college', 'hospital', 'government', 'public', 'office', 'hotel'): return 4
    if b in COM: return 3
    return 2

known = g.lvl.where(g.lvl.between(1, 163))
fromh = (g.h.where(g.h.between(3, 600)) / 3.2).round()
g['floors'] = known.fillna(fromh)
# 標得離譜的樓層（超過 50 層，該區成交最高卻不到 20 層）改當估計，例如海邊小鎮的 78 層
SALE_MAX = s.groupby('區').f.max().to_dict()
g['_k'] = [key(c, tw) for c, tw in zip(g.county, g.town)]
odd = (g.floors > 50) & (g._k.map(SALE_MAX).fillna(10) < 20)
print('suspicious tagged floors reset:', g[odd][['county', 'town', 'floors', 'building']].to_string())
g.loc[odd, 'floors'] = np.nan
g['est'] = g.floors.isna()
idx = g.est
g.loc[idx, 'floors'] = [estimate(b, a, key(c, tw)) for b, a, c, tw in zip(g.building[idx], g.area[idx], g.county[idx], g.town[idx])]
g['floors'] = g.floors.round().clip(1, 163).astype(int)
g['cls'] = g.building.map(cls)

rect = shapely.oriented_envelope(g.geometry.values)
co = shapely.get_coordinates(rect).reshape(-1, 5, 2)
e1 = co[:, 1] - co[:, 0]; e2 = co[:, 2] - co[:, 1]
L1 = np.hypot(*e1.T); L2 = np.hypot(*e2.T)
ang = np.degrees(np.arctan2(e1[:, 1], e1[:, 0])) % 180
sc = np.sqrt(g.area.values / np.maximum(L1 * L2, 1e-6))
g['ctrx'] = co[:, :4, 0].mean(1); g['ctry'] = co[:, :4, 1].mean(1)
g['w'] = L1 * sc; g['l'] = L2 * sc; g['ang'] = ang

SKIP = {'澎湖縣', '金門縣', '連江縣'}
meta = {'source': 'OpenStreetMap 貢獻者，Geofabrik taiwan-latest.osm.pbf，ODbL', 'dataDate': '2026-11-07', 'rawBuildings': raw, 'droppedSmallUnder20m2': small, 'droppedOutsideTowns': outside,
        'format': 'x,y uint16; w,l uint8(×2 m); angle uint8(×180/256 度); floors uint8; flags uint8 (bit0 估計; bit1-3 種類)', 'minSaleGroup': MIN_GROUP, 'classes': ['住宅', '商業', '工業倉儲', '公共', '其他'], 'counties': {}}
tot = 0
for c, d in g.groupby('county'):
    if c in SKIP: continue
    x0, y0 = float(np.floor(d.ctrx.min())), float(np.floor(d.ctry.min()))
    unit = max(2.0, np.ceil(max(d.ctrx.max() - x0, d.ctry.max() - y0) / 65535 * 100) / 100)
    b = np.zeros(len(d), dtype=[('x', '<u2'), ('y', '<u2'), ('w', 'u1'), ('l', 'u1'), ('a', 'u1'), ('f', 'u1'), ('k', 'u1')])
    b['x'] = np.round((d.ctrx.values - x0) / unit); b['y'] = np.round((d.ctry.values - y0) / unit)
    b['w'] = np.clip(np.round(d.w.values / 2), 1, 255); b['l'] = np.clip(np.round(d.l.values / 2), 1, 255)
    b['a'] = np.round(d.ang.values / 180 * 256) % 256
    b['f'] = d.floors.values
    b['k'] = d.est.values.astype(int) | (d.cls.values << 1)
    bin_ = b.tobytes()
    open(f'{OUT}/{c}.bin', 'wb').write(bin_)
    open(f'{OUT}/{c}.b64.txt', 'wb').write(base64.b64encode(bin_))
    meta['counties'][c] = {'n': int(len(d)), 'originX': x0, 'originY': y0, 'unit': unit, 'knownFloors': int((~d.est).sum()), 'knownPct': round(float((~d.est).mean() * 100), 1), 'maxFloors': int(d.floors.max())}
    tot += len(bin_)
json.dump(meta, open(f'{OUT}/bld_meta.json', 'w'), ensure_ascii=False, indent=0)
print('kept', len(g), 'raw', raw, 'small', small, 'outside', outside, 'bin bytes', tot, 'b64', tot * 4 // 3)
print(pd.DataFrame(meta['counties']).T[['n', 'knownPct', 'maxFloors', 'unit']].to_string())
print('estimated floors dist', g[g.est].floors.value_counts().sort_index().head(14).to_dict())
top = g.sort_values('floors', ascending=False).head(6)
print(top[['county', 'town', 'floors', 'est', 'building', 'area']].to_string())
print('oversize w/l>510', int((g.w > 510).sum() + (g.l > 510).sum()), 'area sum check km2', round(g.area.sum() / 1e6, 1), 'rect area', round((np.clip(np.round(g.w / 2), 1, 255) * 2 * np.clip(np.round(g.l / 2), 1, 255) * 2).sum() / 1e6, 1))
