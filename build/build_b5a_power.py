"""B5a：用電（T26）→ data/t26/town.json、data/t26/county.json（頁面選了「用電」鏡頭才讀）。

輸入（只讀；都是 theory_layer/staging/T26 整理好、核對過的檔；不讀 raw、不下載）：
  staging/T26/t26_town_month_114.json  台電各鄉鎮市區售電量，民國 114 年 1–12 月，只有表燈非營業用（res）、表燈營業用（com）
  staging/T26/t26_county_month.json    台電各縣市住宅、服務業、農林漁牧、工業售電量，105-01～115-09
  taiwan_3d/data/housing.json          只用來確認鄉鎮 key 和頁面一樣（不寫進輸出）

輸出：
  data/t26/town.json    每個鄉鎮：res、com 各 6 個兩個月加總（1+2 月…11+12 月）、全年加總、12 個月的用戶數（戶）。
                        單月度數不輸出（度數記在計費月份，單月一高一低，照 staging 說明只用兩個月加總比季節）。
  data/t26/county.json  每個縣市：住宅一類的逐年加總（民國 105–114 年，12 個月都在的年份）。
                        115 年只有 1–9 月，不輸出；服務業、農林漁牧、工業不輸出（小縣市可能只有少數用戶，檔裡看不出來）。

照 staging/T26/說明.md 與 staging/_核對/電.md：
  - null＝用戶數 * 或少於 10 戶，用戶數與度數都 null；含 null 月份的加總也是 null。這裡再檢查一次：
    任何一個月用戶數不是 null 但少於 10，就把那個月和含它的加總改成 null（staging 已經做了，預期 0 格）。
  - 不用縣市數減回鄉鎮、不輸出小計與總計。
用法：/usr/bin/python3 -I build_b5a_power.py [輸出資料夾，預設 data/t26]
可重跑：同一份輸入跑兩次，輸出逐位元組相同（鍵排序固定）。
"""
import hashlib, json, os, sys

ROOT = '<資料根目錄>/game_proto'
ST = f'{ROOT}/theory_layer/staging/T26'
OUT = sys.argv[1] if len(sys.argv) > 1 else f'{ROOT}/taiwan_3d/data/t26'
MIN_CUST = 10

# P2：授權欄改成和 LICENSES.md 一致（資料集頁授權欄查到）
LIC_OLD = '（依平台慣例判斷，條款全文沒打開）'
LIC_NEW = '（資料集頁授權欄查到；條款：https://data.gov.tw/license）'


def sha12(fn):
    return hashlib.sha256(open(fn, 'rb').read()).hexdigest()[:12]


def dump(obj, fn):
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    with open(fn, 'w', encoding='utf-8') as f:
        f.write(s + '\n')
    return len(s.encode('utf-8')) + 1


def main():
    tin = f'{ST}/t26_town_month_114.json'
    cin = f'{ST}/t26_county_month.json'
    T = json.load(open(tin, encoding='utf-8'))
    C = json.load(open(cin, encoding='utf-8'))
    page = {t['key'] for t in json.load(open(f'{ROOT}/taiwan_3d/data/housing.json', encoding='utf-8'))['towns']}

    towns, extra_mask, nulls = {}, 0, []
    for key in sorted(T['towns']):
        t = T['towns'][key]
        if key not in page:
            raise SystemExit(f'鄉鎮 key 不在頁面：{key}')
        o = {}
        for p in ('res', 'com'):
            cust = list(t[p + 'Cust'])
            k2 = list(t[p + 'Kwh2m'])
            yr = t[p + 'KwhYear']
            for m, c in enumerate(cust):
                if c is not None and c < MIN_CUST:
                    cust[m] = None
                    extra_mask += 1
            for i in range(6):
                if cust[2 * i] is None or cust[2 * i + 1] is None:
                    k2[i] = None
            if any(c is None for c in cust):
                yr = None
            # 對照：兩個月加總要等於 staging 的單月相加（只在兩個月都有數字時）
            for i in range(6):
                a, b = t[p + 'Kwh'][2 * i], t[p + 'Kwh'][2 * i + 1]
                if k2[i] is not None and k2[i] != a + b:
                    raise SystemExit(f'{key} {p} 第 {i} 組兩個月加總對不上')
            if yr is not None and yr != sum(k2):
                raise SystemExit(f'{key} {p} 全年對不上')
            o[p + '2m'] = k2
            o[p + 'Yr'] = yr
            o[p + 'Cust'] = cust
            if yr is None:
                nulls.append(f'{key}（{p}）')
        towns[key] = o
    missing = sorted(page - set(towns))

    months = C['meta']['months']
    years = sorted({m.split('-')[0] for m in months})
    full = [y for y in years if sum(1 for m in months if m.startswith(y + '-')) == 12]
    counties = {}
    for name in sorted(C['counties']):
        a = C['counties'][name]['住宅']
        by = []
        for y in full:
            v = [a[i] for i, m in enumerate(months) if m.startswith(y + '-')]
            by.append(None if any(x is None for x in v) else sum(v))
        counties[name] = {'res': by}

    tm = T['meta']
    town_out = {
        'meta': {
            'source': '台灣電力公司',
            'dataset': tm['dataset'],
            'license': tm['license'].replace(LIC_OLD, LIC_NEW),
            'sha256_12': tm['sha256_12'],
            'stagingSha12': sha12(tin),
            'period': tm['period'],
            'periods2m': ['1–2 月', '3–4 月', '5–6 月', '7–8 月', '9–10 月', '11–12 月'],
            'unit': '度（kWh）；用戶數是電表戶（戶），不是家戶、不是人',
            'what': 'res＝表燈非營業用（最接近住宅，含公家機關等，不是住宅）；com＝表燈營業用',
            'billing': '度數記在抄表計費的月份；單月一高一低的鄉鎮很多，一種解釋是兩個月抄一次表；所以只給兩個月加總與全年',
            'masking': '用戶數 * 或少於 10 戶：用戶數與度數都 null，含它的加總也 null；不是 0',
            'maskedTowns': nulls,
            'extraMaskedHere': extra_mask,
            'unmatchedZips': tm['unmatchedZips'],
            'pageTownsWithoutData': missing,
            'notOutput': '單月度數、高壓、特高壓、低壓綜合、低壓電力、臨時用電、小計、總計（小鄉鎮可能指向單一大用戶）',
        },
        'towns': towns,
    }
    cm = C['meta']
    county_out = {
        'meta': {
            'source': '台灣電力公司',
            'dataset': cm['dataset'],
            'license': cm['license'].replace(LIC_OLD, LIC_NEW),
            'sha256_12': cm['sha256_12'],
            'stagingSha12': sha12(cin),
            'years': [int(y) for y in full],
            'yearsAD': [int(y) + 1911 for y in full],
            'what': '住宅（縣市檔的分類）每年 12 個月加總；和鄉鎮檔的表燈非營業用是不同的分類，不能相減',
            'notOutput': '115 年（只到 9 月）；服務業、農林漁牧、工業（小縣市可能只有少數用戶，檔裡沒有用戶數，看不出來）',
        },
        'counties': counties,
    }
    os.makedirs(OUT, exist_ok=True)
    n1 = dump(town_out, f'{OUT}/town.json')
    n2 = dump(county_out, f'{OUT}/county.json')
    print(f'town.json {n1} B，{len(towns)} 個鄉鎮，null：{nulls}，這裡另外塗 {extra_mask} 格，頁面沒資料的鄉鎮 {missing}')
    print(f'county.json {n2} B，{len(counties)} 個縣市，年份 {full}')
    print(f'合計 {n1 + n2} B')


if __name__ == '__main__':
    main()
