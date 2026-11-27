#!/usr/bin/env python3
"""T19 天文館：把 d3-celestial 的三個資料檔縮成頁面用的 data/sky.json。

原始檔（不改）：realestate_lvr/data/sky/d3_celestial/
  stars.6.json、constellations.lines.json、constellations.json、LICENSE
  來源：https://raw.githubusercontent.com/ofrohn/d3-celestial/master/（2026-11-16 下載）
  授權：BSD 3-Clause，Copyright (c) 2015, Olaf Frohn（全文在 LICENSE）
  原始出處（d3-celestial readme，網頁上讀到）：星表＝XHIP: An Extended Hipparcos Compilation
  （Anderson & Francis 2012，VizieR V/137D）；星座連線與位置＝IAU Constellation page，
  名稱位置與部分連線由 d3-celestial 作者調整；其他語言的名稱來自 Wikipedia。

只用 json 解析讀檔，不執行任何下載回來的內容。
執行：<家目錄>/.local/share/light-skills/venv/bin/python -I build_sky.py
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.normpath(os.path.join(HERE, '..', '..', 'data', 'sky', 'd3_celestial'))
OUT = os.path.join(HERE, 'data', 'sky.json')

MAG_MAX = 5.5   # 亮於（數字小於等於）5.5 等才留

# 最亮的星的中文通用名（HIP 編號 → 名稱、傳統星名、出處）。
# 出處 W1＝中文維基百科「最亮恆星列表」（臺灣正體，2026-11-16 網頁上讀表）；
# 出處 W2＝中文維基百科「北極星」條目（「現在的北極星是小熊座α星（勾陳一）」，2026-11-16）。
# 「天狼星」「老人星」「大角星」等表上直接寫的名字照抄；「織女星」「牛郎星」「北極星」是通俗叫法，括號裡放表上的傳統星名。
# 編號對得上的判準：資料檔裡這個 HIP 的赤經赤緯與星等，和表上同一顆星相符（腳本最後會印出來檢查）。
NAMES = {
    32349: ('天狼星', '', 'W1'),          # 大犬座α
    30438: ('老人星', '', 'W1'),          # 船底座α
    71683: ('南門二', '', 'W1'),          # 半人馬座α
    69673: ('大角星', '', 'W1'),          # 牧夫座α
    91262: ('織女星', '織女一', 'W1'),     # 天琴座α
    24608: ('五車二', '', 'W1'),          # 御夫座α
    24436: ('參宿七', '', 'W1'),          # 獵戶座β
    37279: ('南河三', '', 'W1'),          # 小犬座α
    27989: ('參宿四', '', 'W1'),          # 獵戶座α
    7588:  ('水委一', '', 'W1'),          # 波江座α
    68702: ('馬腹一', '', 'W1'),          # 半人馬座β
    97649: ('牛郎星', '河鼓二', 'W1'),     # 天鷹座α
    60718: ('十字架二', '', 'W1'),        # 南十字座α
    21421: ('畢宿五', '', 'W1'),          # 金牛座α
    80763: ('心宿二', '', 'W1'),          # 天蠍座α
    65474: ('角宿一', '', 'W1'),          # 室女座α
    37826: ('北河三', '', 'W1'),          # 雙子座β
    113368: ('北落師門', '', 'W1'),       # 南魚座α
    102098: ('天津四', '', 'W1'),         # 天鵝座α
    62434: ('十字架三', '', 'W1'),        # 南十字座β
    49669: ('軒轅十四', '', 'W1'),        # 獅子座α
    33579: ('弧矢七', '', 'W1'),          # 大犬座ε
    36850: ('北河二', '', 'W1'),          # 雙子座α
    85927: ('尾宿八', '', 'W1'),          # 天蠍座λ
    61084: ('十字架一', '', 'W1'),        # 南十字座γ
    25336: ('參宿五', '', 'W1'),          # 獵戶座γ
    25428: ('五車五', '', 'W1'),          # 金牛座β
    26311: ('參宿二', '', 'W1'),          # 獵戶座ε
    62956: ('玉衡', '', 'W1'),            # 大熊座ε
    26727: ('參宿一', '', 'W1'),          # 獵戶座ζ
    54061: ('天樞', '', 'W1'),            # 大熊座α
    15863: ('天船三', '', 'W1'),          # 英仙座α
    11767: ('北極星', '勾陳一', 'W2'),     # 小熊座α
}
NAME_SRC = {
    'W1': '中文維基百科「最亮恆星列表」（2026-11-16 網頁上讀）',
    'W2': '中文維基百科「北極星」條目（2026-11-16 網頁上讀）',
}
# 原檔中文名裡唯一的簡體字（「飛鱼座」）改成正體
ZH_FIX = {'飛鱼座': '飛魚座'}


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()


def ra360(lon):
    return lon + 360 if lon < 0 else lon


def main():
    files = ['stars.6.json', 'constellations.lines.json', 'constellations.json', 'LICENSE']
    meta_files = []
    for fn in files:
        p = os.path.join(SRC, fn)
        meta_files.append({'file': fn, 'bytes': os.path.getsize(p), 'sha256': sha(p)})
    with open(os.path.join(SRC, 'stars.6.json'), encoding='utf-8') as f:
        stars = json.load(f)['features']
    with open(os.path.join(SRC, 'constellations.lines.json'), encoding='utf-8') as f:
        lines = json.load(f)['features']
    with open(os.path.join(SRC, 'constellations.json'), encoding='utf-8') as f:
        cons = json.load(f)['features']
    with open(os.path.join(SRC, 'LICENSE'), encoding='utf-8') as f:
        lic = f.read()
    lic_notice = lic.split('Redistribution')[0].strip().replace('\n', ' ')

    out_stars = []
    for ft in stars:
        m = ft['properties']['mag']
        if m is None or m > MAG_MAX:
            continue
        lon, dec = ft['geometry']['coordinates']
        try:
            bv = round(float(ft['properties'].get('bv')), 2)
        except (TypeError, ValueError):
            bv = None
        out_stars.append([int(ft['id']), round(ra360(lon), 3), round(dec, 3), round(m, 2), bv])
    out_stars.sort(key=lambda s: s[3])   # 亮的在前

    have = {s[0]: s for s in out_stars}
    names = {}
    for hip, (nm, trad, src) in NAMES.items():
        if hip not in have:
            print('缺星', hip, nm, file=sys.stderr)
            sys.exit(1)
        names[str(hip)] = [nm, trad, src]

    zh = {}
    labels = []
    for ft in cons:
        p = ft['properties']
        z = ZH_FIX.get(p.get('zh', ''), p.get('zh', ''))
        lon, dec = ft['geometry']['coordinates']
        labels.append([ft['id'], z, p.get('name', ''), round(ra360(lon), 2), round(dec, 2)])
        zh[ft['id']] = z
    out_lines = []
    for ft in lines:
        polys = []
        for seg in ft['geometry']['coordinates']:
            polys.append([[round(ra360(a), 2), round(b, 2)] for a, b in seg])
        out_lines.append([ft['id'], polys])

    doc = {
        'note': ('T19 天文館用的星表與星座。由 build_sky.py 從 d3-celestial 的資料檔縮成；'
                 '星：亮於（小於等於）%.1f 等的 %d 顆，每顆 [HIP 編號, 赤經（度）, 赤緯（度）, 星等, B−V 色指數]，'
                 '座標是 J2000.0 歷元（頁面裡再做歲差換到觀看的年份）。星座：%d 筆連線（巨蛇座分頭尾兩筆）與名稱位置。'
                 % (MAG_MAX, len(out_stars), len(out_lines))),
        'source': 'https://github.com/ofrohn/d3-celestial（data/ 底下三個檔，2026-11-16 下載）',
        'origin': ('星表：XHIP: An Extended Hipparcos Compilation（Anderson & Francis 2012，VizieR V/137D）；'
                   '星座連線與名稱位置：IAU Constellation page，經 d3-celestial 作者調整；中文星座名取自原檔的 zh 欄位'
                   '（「飛鱼座」一字改正體）。以上依 d3-celestial readme，XHIP 與 IAU 頁的原文未讀。'),
        'license': 'BSD 3-Clause License. ' + lic_notice,
        'license_full_file': 'realestate_lvr/data/sky/d3_celestial/LICENSE',
        'epoch': 'J2000.0',
        'mag_max': MAG_MAX,
        'files': meta_files,
        'name_src': NAME_SRC,
        'stars': out_stars,
        'names': names,
        'lines': out_lines,
        'labels': labels,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, separators=(',', ':'))
    size = os.path.getsize(OUT)
    print(json.dumps({'out': OUT, 'bytes': size, 'stars': len(out_stars), 'named': len(names),
                      'lines': len(out_lines), 'labels': len(labels),
                      'brightest5': [[s[0], names.get(str(s[0]), ['?'])[0], s[1], s[2], s[3]] for s in out_stars[:5]],
                      'checks': {nm: have[h][1:4] for h, (nm, _, _) in NAMES.items() if nm in ('天狼星', '織女星', '心宿二', '北極星')}},
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
