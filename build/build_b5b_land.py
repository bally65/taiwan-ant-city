"""B5b 土地在做什麼（T25）：把 staging 整理好的兩個檔轉成頁面用的小檔。只用 Python 標準函式庫。

輸入（只讀）：
  theory_layer/staging/T25/landuse_town.json   國土利用現況調查，鄉鎮 93 類面積（內政部國土測繪中心）
  theory_layer/staging/T25/worldcover_400m.json ESA WorldCover 2021，400 公尺格的主要覆蓋類別（和 terrain_400m 同一套格子）
  taiwan_3d/data/housing.json                    只用來確認鄉鎮 key
輸出：
  taiwan_3d/data/t25/landuse.json  鄉鎮 14 大類的百分比與公頃、農田三小類（「土地」鏡頭讀）
  taiwan_3d/data/t25/cover.json    400 公尺格的覆蓋類別 RLE（抽屜「地表覆蓋（衛星分類）」讀）

照 staging/T25/說明.md：14 大類照原檔代碼前綴併；新竹市、嘉義市用 pageMerged；塗掉 0 格（面積不是筆數或人數）。
不重算 staging 的數字：groupPct 照抄；另外由 93 類公頃加總出各大類公頃，和 groupPct 對照（差超過 0.06 個百分點就停）。

用法（在 game_proto/ 底下）：
  /usr/bin/python3 -I taiwan_3d/build_b5b_land.py [--out 輸出資料夾]
跑兩次輸出要相同（cmp）。
"""
import json, os, sys, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
GP = os.path.dirname(HERE)
ST = os.path.join(GP, 'theory_layer', 'staging', 'T25')
OUT = os.path.join(HERE, 'data', 't25')
if '--out' in sys.argv:
    OUT = sys.argv[sys.argv.index('--out') + 1]

# P2：授權欄改成和 LICENSES.md 一致（資料集頁授權欄查到）
LIC_OLD = '（依平台慣例判斷，條款全文沒打開）'
LIC_NEW = '（資料集頁授權欄查到；條款：https://data.gov.tw/license）'


def sha12(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()[:12]


def dump(name, obj):
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, name)
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'), sort_keys=False)
        f.write('\n')
    return p, os.path.getsize(p)


def stop(msg):
    print('停：' + msg)
    sys.exit(1)


def main():
    lu_p = os.path.join(ST, 'landuse_town.json')
    wc_p = os.path.join(ST, 'worldcover_400m.json')
    hs_p = os.path.join(HERE, 'data', 'housing.json')
    T = json.load(open(lu_p, encoding='utf-8'))
    W = json.load(open(wc_p, encoding='utf-8'))
    H = json.load(open(hs_p, encoding='utf-8'))
    keys = [t['key'] for t in H['towns']]
    groups = T['meta']['groups']
    gi = {g: i for i, g in enumerate(groups)}
    cls = T['classes']
    farm3 = [i for i, c in enumerate(cls) if c['code'] in ('010101', '010102', '010103')]
    if [cls[i]['name'] for i in farm3] != ['水田', '旱田', '果園']:
        stop('農田三小類的代碼對不上')

    def pack(rec):
        ha = rec['ha']
        tot = rec['totalHa']
        if abs(sum(ha) - tot) > 0.05:
            stop('%s 93 類加總 %.2f 和 totalHa %.2f 不同' % (rec['pageKey'], sum(ha), tot))
        gha = [0.0] * len(groups)
        for i, c in enumerate(cls):
            gha[gi[c['group']]] += ha[i]
        gha = [round(x, 2) for x in gha]
        pct = rec['groupPct']
        for j, g in enumerate(groups):
            mine = 100.0 * gha[j] / tot if tot > 0 else 0.0
            if abs(mine - pct[j]) > 0.06:
                stop('%s %s 百分比 %.3f 對 staging %.1f' % (rec['pageKey'], g, mine, pct[j]))
        f3 = [round(100.0 * ha[i] / tot, 1) if tot > 0 else 0.0 for i in farm3]
        return {'ha': round(tot, 2), 'p': pct, 'g': gha, 'f3': f3}

    towns = {}
    merged = {m['pageKey']: m for m in T['pageMerged']}
    for t in T['towns']:
        k = t['pageKey']
        if k in merged:
            continue
        if k in towns:
            stop('重複的 key ' + k)
        towns[k] = pack(t)
    for k, m in merged.items():
        towns[k] = pack(m)
        towns[k]['merged'] = sum(1 for t in T['towns'] if t['pageKey'] == k)
    miss = [k for k in keys if k not in towns]
    extra = [k for k in towns if k not in keys]
    if miss or extra:
        stop('鄉鎮 key 對不上：缺 %s；多 %s' % (miss, extra))
    towns = {k: towns[k] for k in keys}   # 照頁面 housing.json 的順序
    m = T['meta']
    meta = {
        'title': m['title'], 'agency': m['agency'], 'dataset': m['dataset'], 'sourceFile': m['sourceFile'],
        'sourceSha256_12': m['sourceSha256_12'], 'dataTime': m['dataTime'], 'license': m['license'].replace(LIC_OLD, LIC_NEW),
        'unit': 'ha＝公頃（93 類加總出來的大類面積）；p＝占該鄉鎮 93 類合計的百分比（staging 的 groupPct，小數 1 位，加總在 99.6–100.3 之間）；f3＝水田、旱田、果園各占的百分比',
        'groups': groups, 'groupDef': m['groupDef'], 'farm3': ['水田', '旱田', '果園'],
        'knownGaps': m['knownGaps'], 'suppressed': 0, 'suppressedNote': m['suppressedNote'],
        'built': 'taiwan_3d/build_b5b_land.py（B5b），輸入 staging/T25/landuse_town.json sha256 前 12 碼 ' + sha12(lu_p),
        'merged': '新竹市、嘉義市頁面不分區，用全市合計（staging 的 pageMerged）',
    }
    p1, n1 = dump('landuse.json', {'meta': meta, 'towns': towns})

    wm = W['meta']
    g = wm['grid']
    rle = W['rle']
    n = sum(rle[1::2])
    if n != g['cols'] * g['rows']:
        stop('RLE 展開 %d 格，不等於 %d×%d' % (n, g['cols'], g['rows']))
    tj = json.load(open(os.path.join(HERE, 'data', 'terrain_400m.json'), encoding='utf-8'))
    for a, b in (('cols', 'cols'), ('rows', 'rows'), ('originX', 'originX'), ('originY', 'originY'), ('cellMetres', 'cellMetres')):
        if g[a] != tj[b]:
            stop('格子和 terrain_400m 不同：' + a)
    cnt = {}
    for i in range(0, len(rle), 2):
        cnt[rle[i]] = cnt.get(rle[i], 0) + rle[i + 1]
    cmeta = {
        'title': wm['title'], 'agency': wm['agency'], 'dataset': wm['dataset'], 'sourceFiles': wm['sourceFiles'],
        'dataTime': wm['dataTime'], 'license': wm['license'], 'legend': wm['legend'], 'unit': wm['unit'],
        'grid': {k: g[k] for k in ('crs', 'cellMetres', 'cols', 'rows', 'originX', 'originY', 'origin', 'rowOrder', 'sameAs', 'crsException')},
        'encoding': wm['encoding'], 'aggregation': wm['aggregation'], 'knownGaps': wm['knownGaps'],
        'cellCount': {str(k): cnt[k] for k in sorted(cnt)},
        'suppressed': 0, 'suppressedNote': wm['suppressedNote'],
        'built': 'taiwan_3d/build_b5b_land.py（B5b），照抄 staging/T25/worldcover_400m.json（sha256 前 12 碼 ' + sha12(wc_p) + '）的 rle，沒有重算',
    }
    p2, n2 = dump('cover.json', {'meta': cmeta, 'rle': rle})
    print(p1, n1)
    print(p2, n2)
    print('合計', n1 + n2, '位元組；鄉鎮', len(towns), '；格子', n, '；各類格數', cmeta['cellCount'])


if __name__ == '__main__':
    main()
