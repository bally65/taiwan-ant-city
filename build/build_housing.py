"""鄉鎮房屋資料 → data/housing.json（縣市地圖檔裡的「房價／搬遷／屋齡」鏡頭）。

只輸出群體統計，不輸出任何單筆交易或單棟建物。
少於 10 筆（或 10 人）的格子一律輸出 null，頁面塗灰。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_housing.py
來源：../../warehouse/taiwan_region.sqlite（見 warehouse/README.md）、
      ../../data/boundary/town_1140318.zip（內政部鄉鎮界 1140318 版）。
"""
import json
import sqlite3
import statistics
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Polygon, MultiPolygon

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # realestate_lvr/
DB = ROOT / "warehouse" / "taiwan_region.sqlite"
TOWN = f"zip://{ROOT / 'data' / 'boundary' / 'town_1140318.zip'}!TOWN_MOI_1140318.shp"
OUT = HERE / "data" / "housing.json"
MIN_N = 10
Q_MIN_N = 30   # T22b：四分位數只在樣本 30 筆以上才寫
SIMPLIFY_M = 60

# 期間（與 warehouse 的 district_metrics 一致）
RECENT = ("2025-07-01", "2026-06-30")       # 近一年（與 scripts/analyze.py 的 REC 相同；2026Q3 有登記落後）
THREE_Y = ("2023-10-01", "2026-09-30")      # 近三年（屋齡用，樣本較多）
POP_MONTH = "11509"                          # 人口、年齡：民國 115 年 9 月
MIG_MONTHS = ("11410", "11509")              # 搬遷：114 年 10 月～115 年 9 月（含頭尾 12 個月）
INCOME_YEAR = 112
# 前兩年的窗與各自的分母（當年 12 月人口；今年的分母是 POP_MONTH）
MIG_HIST = (("11210", "11309", "11212"), ("11310", "11409", "11312"))
ROLL_POP = ("11212", "11312", "11412", "11509")  # T9 縮時的分母候選：手上只有這四個月份的人口
FLAG_DEV = 15   # ‰，事先定的門檻（T1 卡 4.1）
FLAG_Z = 3


def med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if len(vals) >= MIN_N else None


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = lambda sql, *a: con.execute(sql, a).fetchall()

    towns = q("select towncode, 縣市, 鄉鎮市區, 區 from dim_town")
    code2key = {c: k for c, _, _, k in towns}
    key_info = {}
    for c, cty, name, k in towns:
        d = key_info.setdefault(k, dict(county=cty, names=[], codes=[]))
        d["names"].append(name)
        d["codes"].append(c)

    # 房價：warehouse 已算好的近一年中位數與品質調整漲跌（單位：萬元／坪）
    price = {}
    for k, n1, med1, chg, lo, hi in q(
        'select 區, n近一年, 中位數近一年, "品質調整變動%", "下界%", "上界%" from district_metrics'
    ):
        if n1 is not None and n1 >= MIN_N and med1 is not None:
            price[k] = dict(price=round(med1, 1), priceN=int(n1),
                            chg=None if chg is None else round(chg, 1),
                            chgLo=None if lo is None else round(lo, 1),
                            chgHi=None if hi is None else round(hi, 1))

    # 屋齡：近三年成交房子的屋齡中位數（只算有成交的，不是全部房子）
    ages = {}
    for k, a in q("select 區, 屋齡 from sale_tx where 日期 between ? and ? and 屋齡 is not null", *THREE_Y):
        ages.setdefault(k, []).append(a)
    age = {k: dict(age=round(m, 1), ageN=len(v)) for k, v in ages.items() if (m := med(v)) is not None}

    # T22b：四分位數（Q1、中位數、Q3），只在樣本 30 筆以上才寫；四分位用線性內插（statistics 的 inclusive，等於 pandas 預設）
    # 房價：和 warehouse 的中位數同一批成交（近一年成屋，sale_tx）；只給 price 有值的鄉鎮（warehouse 要兩年都 30 筆以上才算中位數）
    sale_rec = {}
    for k, v in q("select 區, 單價坪 from sale_tx where 日期 between ? and ? and 單價坪 is not null", *RECENT):
        sale_rec.setdefault(k, []).append(v)
    price_q, q_bad = {}, []
    for k, d in price.items():
        v = sale_rec.get(k, [])
        if len(v) != d["priceN"]:
            q_bad.append((k, "筆數", len(v), d["priceN"]))
            continue
        if len(v) < Q_MIN_N:
            continue
        q1, q2, q3 = statistics.quantiles(v, n=4, method="inclusive")
        if round(q2 / 1e4, 1) != d["price"]:
            q_bad.append((k, "中位數", round(q2 / 1e4, 1), d["price"]))
            continue
        price_q[k] = [round(q1 / 1e4, 1), d["price"], round(q3 / 1e4, 1)]
    age_q = {}
    for k, v in ages.items():
        if len(v) >= Q_MIN_N and k in age:
            q1, q2, q3 = statistics.quantiles(v, n=4, method="inclusive")
            if round(q2, 1) != age[k]["age"]:
                q_bad.append((k, "屋齡中位數", round(q2, 1), age[k]["age"]))
                continue
            age_q[k] = [round(q1, 1), age[k]["age"], round(q3, 1)]
    if q_bad:
        raise SystemExit(f"四分位數和既有中位數或筆數對不上：{q_bad[:10]}（共 {len(q_bad)}）")

    # 租金：近一年每坪月租中位數（元）
    rents = {}
    for k, r in q("select 區, 月租坪 from rent_tx where 日期 between ? and ? and 月租坪 > 0 and 出租型態='整棟(戶)出租'", *RECENT):
        rents.setdefault(k, []).append(r)
    rent = {k: dict(rent=round(m), rentN=len(v)) for k, v in rents.items() if (m := med(v)) is not None}

    # 人口與 65 歲以上（村里加總到鄉鎮）
    pop, old = {}, {}
    for vc, p, o in q("select villcode, 人口, `65歲以上` from age_village where statistic_yyymm=?", POP_MONTH):
        k = code2key.get(vc[:8])
        if k:
            pop[k] = pop.get(k, 0) + (p or 0)
            old[k] = old.get(k, 0) + (o or 0)

    # 搬遷：12 個月淨遷入（遷入－遷出，村里加總；同鄉鎮內的里間搬遷正負相消）
    mig_net, mig_tot = {}, {}
    for vc, i, o in q(
        "select villcode, in_total, out_total from migration_village_month where statistic_yyymm between ? and ?",
        *MIG_MONTHS,
    ):
        k = code2key.get(vc[:8])
        if k:
            mig_net[k] = mig_net.get(k, 0) + (i or 0) - (o or 0)
            mig_tot[k] = mig_tot.get(k, 0) + (i or 0) + (o or 0)

    # 柱子可信度（T1）：今年和自己前兩年比。三個「10 月到隔年 9 月」的窗。
    # 逐月淨遷入與逐月「遷入＋遷出」，鍵＝(鄉鎮, 月份)
    mon_net, mon_tot = {}, {}
    for ym, vc, i, o in q(
        "select statistic_yyymm, villcode, in_total, out_total from migration_village_month where statistic_yyymm between ? and ?",
        MIG_HIST[0][0], MIG_MONTHS[1],
    ):
        k = code2key.get(vc[:8])
        if k:
            mon_net[(k, ym)] = mon_net.get((k, ym), 0) + (i or 0) - (o or 0)
            mon_tot[(k, ym)] = mon_tot.get((k, ym), 0) + (i or 0) + (o or 0)
    hist_pop = {}  # (鄉鎮, 人口月份) → 人口（T9 起四個月份都讀，縮時的分母要用）
    for ym, vc, p in q(
        "select statistic_yyymm, villcode, 人口 from age_village where statistic_yyymm in (?, ?, ?, ?)",
        *ROLL_POP,
    ):
        k = code2key.get(vc[:8])
        if k and p is not None:
            hist_pop[(k, ym)] = hist_pop.get((k, ym), 0) + p
    all_months = sorted({ym for _, ym in mon_net})
    prior_months = [m for m in all_months if m < MIG_MONTHS[0]]
    cur_months = [m for m in all_months if MIG_MONTHS[0] <= m <= MIG_MONTHS[1]]
    if len(prior_months) != 24 or len(cur_months) != 12:
        raise SystemExit(f"遷徙月份數不對：前 {len(prior_months)} 個月、今年 {len(cur_months)} 個月")

    def mig_hist(k, mig_now, mig_net_now):
        """回傳 T1 新欄位；任一年分母或分子缺資料就全部 null。"""
        empty = dict(migY1=None, migY2=None, migDev=None, migZ=None, migMonthly=None, migFlag=None)
        if mig_now is None:
            return empty
        ys = []
        for a, b, pm in MIG_HIST:
            months = [m for m in all_months if a <= m <= b]
            if any((k, m) not in mon_net for m in months):
                return empty
            p = hist_pop.get((k, pm))
            if not p or p < MIN_N:
                return empty
            ys.append(round(sum(mon_net[(k, m)] for m in months) / p * 1000, 1))
        if any((k, m) not in mon_net for m in cur_months):
            return empty
        y1, y2 = ys
        dev = round(mig_now - (y1 + y2) / 2, 1)
        prior = [mon_net[(k, m)] for m in prior_months]
        sd = statistics.stdev(prior)  # 樣本標準差 ddof=1
        z_raw = None if sd == 0 else (mig_net_now - statistics.mean(prior) * 12) / (sd * 12 ** 0.5)
        z = None if z_raw is None else round(z_raw, 2)  # 門檻用未四捨五入的值比（南澳 2.998 不該算到 3）
        monthly = [mon_net[(k, m)] for m in cur_months]
        if any(mon_tot[(k, m)] < MIN_N for m in cur_months):
            monthly = None  # 整欄遮：只遮一格可以用總數倒推
        flag = None
        if z_raw is not None and dev >= FLAG_DEV and z_raw >= FLAG_Z:
            flag = "up"
        elif z_raw is not None and dev <= -FLAG_DEV and z_raw <= -FLAG_Z:
            flag = "down"
        return dict(migY1=y1, migY2=y2, migDev=dev, migZ=z, migMonthly=monthly, migFlag=flag)

    # 縮時（T9）：25 個「連續 12 個月」的窗，結束月份 11309 → 11509 逐月。
    # 分母＝結束月份當月或之前、最近的一次人口（四個月份裡挑），
    # 這樣第 1、13、25 個窗剛好用 migY1、migY2、mig 的分母（11212、11312、11509）。
    roll_ends = all_months[11:]
    if len(roll_ends) != 25 or roll_ends[0] != "11309" or roll_ends[-1] != MIG_MONTHS[1]:
        raise SystemExit(f"縮時窗不對：{roll_ends[:1]}…{roll_ends[-1:]}，共 {len(roll_ends)}")

    def roll_pop_month(end):
        return max(pm for pm in ROLL_POP if pm <= end)

    def mig_roll(k, mig_now):
        if mig_now is None:
            return None
        vals = []
        for j, end in enumerate(roll_ends):
            months = all_months[j:j + 12]
            if any((k, m) not in mon_net for m in months):
                return None
            if sum(mon_tot[(k, m)] for m in months) < MIN_N:
                return None  # 任何一個窗遷入加遷出不到 10 人就整欄 null
            p = hist_pop.get((k, roll_pop_month(end)))
            if not p or p < MIN_N:
                return None
            vals.append(round(sum(mon_net[(k, m)] for m in months) / p * 1000, 1))
        return vals

    # 在全台的位置（T4）：扶養比（age_village 的年齡段）與五歲組金字塔（age_village_single_year，男女合計）
    young, old_d, pop_d = {}, {}, {}
    for vc, p, a, b, c, o in q(
        "select villcode, 人口, `0-5歲`, `6-11歲國小`, `12-14歲國中`, `65歲以上` from age_village where statistic_yyymm=?", POP_MONTH
    ):
        k = code2key.get(vc[:8])
        if k:
            young[k] = young.get(k, 0) + (a or 0) + (b or 0) + (c or 0)
            old_d[k] = old_d.get(k, 0) + (o or 0)
            pop_d[k] = pop_d.get(k, 0) + (p or 0)

    def dep_of(y, o, p):
        w = p - y - o
        return round((y + o) / w * 100, 1) if p >= MIN_N and w >= MIN_N else None

    sy_cols = [r[1] for r in q("pragma table_info(age_village_single_year)") if r[1].startswith("people_age_")]
    band_of = {c: min((100 if c.split("_")[2].startswith("100") else int(c.split("_")[2])) // 5, 17) for c in sy_cols}
    if len(sy_cols) != 202:
        raise SystemExit(f"單一年齡欄數不對：{len(sy_cols)}")
    bands = {}
    for row in q(f"select villcode, {', '.join(sy_cols)} from age_village_single_year where statistic_yyymm=?", POP_MONTH):
        k = code2key.get(row[0][:8])
        if k:
            bb = bands.setdefault(k, [0] * 18)
            for c, v in zip(sy_cols, row[1:]):
                bb[band_of[c]] += v or 0

    def pyr_of(bb):
        s = sum(bb)
        if s < MIN_N or min(bb) < MIN_N:
            return None  # 任何一組不到 10 人就整欄 null（只遮一組可以用總數倒推）
        return [round(v / s * 100, 1) for v in bb]

    nat_bands = [sum(bb[i] for bb in bands.values()) for i in range(18)]

    # 所得：財政資料中心「合計」列的中位數（千元）；新竹市、嘉義市合併成一區，沒有單一中位數 → null
    inc = {}
    for raw, m in q("select 區名原始, 中位數千元 from income_village_year where 年度=? and 村里='合計'", INCOME_YEAR):
        inc[raw] = m

    g = gpd.read_file(TOWN)[["TOWNCODE", "geometry"]].to_crs(3826)
    g["key"] = g["TOWNCODE"].map(code2key)
    missing = g[g["key"].isna()]
    if len(missing):
        raise SystemExit(f"鄉鎮代碼對不上 dim_town：{missing['TOWNCODE'].tolist()}")
    g = g.dissolve(by="key", as_index=False)

    out = []
    for _, row in g.iterrows():
        k = row["key"]
        info = key_info[k]
        geom = row["geometry"].simplify(SIMPLIFY_M, preserve_topology=True)
        polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms) if isinstance(geom, MultiPolygon) else []
        poly_out = []
        for p in polys:
            if p.area < 0.05e6:
                continue
            rings = [[[int(round(x)), int(round(y))] for x, y in p.exterior.coords]]
            rings += [[[int(round(x)), int(round(y))] for x, y in r.coords] for r in p.interiors if Polygon(r).area >= 0.1e6]
            poly_out.append(rings)
        if not poly_out:
            continue
        c = row["geometry"].representative_point()
        name = info["names"][0] if len(info["names"]) == 1 else info["county"]
        p_ = pop.get(k, 0)
        t = dict(key=k, county=info["county"], name=name, polygons=poly_out, label=[int(c.x), int(c.y)],
                 pop=p_ if p_ >= MIN_N else None)
        t.update(price.get(k, dict(price=None, priceN=None, chg=None, chgLo=None, chgHi=None)))
        t.update(age.get(k, dict(age=None, ageN=None)))
        t.update(rent.get(k, dict(rent=None, rentN=None)))
        if p_ >= MIN_N and mig_tot.get(k, 0) >= MIN_N:
            t["mig"] = round(mig_net[k] / p_ * 1000, 1)      # 每千人淨遷入
            t["migNet"] = mig_net[k]
        else:
            t["mig"] = t["migNet"] = None
        t["old65"] = round(old.get(k, 0) / p_ * 100, 1) if p_ >= MIN_N else None
        t["inc"] = inc.get(k) if len(info["codes"]) == 1 else None
        t.update(mig_hist(k, t["mig"], t["migNet"]))
        # T4：一間 30 坪約等於幾年所得（萬元／坪 × 300 ÷ 千元）；成交少於 30 筆或沒所得 → null
        t["pti"] = (round(t["price"] * 300 / t["inc"], 1)
                    if t["price"] is not None and t["priceN"] is not None and t["priceN"] >= 30 and t["inc"] else None)
        t["dep"] = dep_of(young.get(k, 0), old_d.get(k, 0), pop_d.get(k, 0))
        t["pyr"] = pyr_of(bands[k]) if k in bands else None
        t["migRoll"] = mig_roll(k, t["mig"])  # T9：放在最後，原有欄位的順序不變
        t["priceQ"] = price_q.get(k)  # T22b：[Q1, 中位數, Q3]，萬元／坪；放在最後，原有欄位不動
        t["ageQ"] = age_q.get(k)      # T22b：[Q1, 中位數, Q3]，年
        out.append(t)

    meta = dict(
        built="2026-11-09",
        rules="只呈現鄉鎮群體統計；少於 10 筆或 10 人為 null（頁面塗灰）；不接單筆交易、不接單棟建物；不是預測。",
        price=dict(period="2025-07～2026-06", unit="萬元／坪", what="成屋成交單價中位數，不含預售屋（也排除預售交屋、特殊關係、增建、車位未拆價）；漲跌是與前一年（2024-07～2025-06）比的品質調整變動，附區間"),
        age=dict(period="2023-10～2026-09", unit="年", what="近三年有成交的房子的屋齡中位數，不是全部房子"),
        rent=dict(period="2025-07～2026-06", unit="元／坪／月", what="整戶出租、經仲介或包租代管的租賃案件每坪月租中位數；私下出租未涵蓋"),
        mig=dict(period="2025-10～2026-09（民國 114 年 10 月～115 年 9 月）", unit="每千人", what="戶籍遷入減遷出，除以 115 年 9 月人口；戶籍不等於實際居住"),
        migHist=dict(
            period="前兩年：2023-10～2024-09、2024-10～2025-09（民國 112 年 10 月～113 年 9 月、113 年 10 月～114 年 9 月）；今年同 mig",
            unit="migY1／migY2／migDev：每千人；migZ：無單位；migMonthly：人",
            what=("戶籍淨遷入跟自己前兩年比。migY1、migY2 的分母是當年 12 月人口（民國 112、113 年 12 月），今年的分母是 115 年 9 月人口；"
                  "migDev＝今年 − 前兩年平均；migZ＝（今年 12 個月淨遷入 − 前 24 個月月平均×12）÷（前 24 個月逐月淨遷入的樣本標準差×√12），"
                  "沒考慮月與月的相關，會標出偏多；migFlag＝|migDev|≥15 且 |migZ|≥3 同向，只是提醒看一下，不是檢定，也看不出原因；"
                  "只有三年資料；migMonthly 只要有一個月遷入加遷出不到 10 人就整欄 null；村里調整人數不含在內；戶籍不等於實際居住"),
        ),
        old65=dict(period="民國 115 年 9 月", unit="%", what="65 歲以上人口比例"),
        inc=dict(period=f"民國 {INCOME_YEAR} 年度", unit="千元", what="綜合所得中位數（以納稅單位計，不是家戶可支配所得）；新竹市、嘉義市不分區，無單一中位數"),
        pti=dict(period="房價 2025-07～2026-06；所得民國 112 年度", unit="年",
                 what=("成屋每坪單價中位數（萬元）× 30 坪 ÷ 綜合所得中位數（千元），換成年；成交少於 30 筆或沒有單一所得中位數為 null。"
                       "所得是納稅單位的綜合所得中位數，不是家戶可支配所得，也不是任何一個人；房價和所得年份不同")),
        dep=dict(period="民國 115 年 9 月", unit="每 100 個 15–64 歲的人",
                 what="（0–14 歲＋65 歲以上）÷ 15–64 歲 × 100；戶籍人口，在外地念書工作沒遷戶口、或設籍不住的人都會讓年齡結構失真（離島特別明顯）"),
        pyr=dict(period="民國 115 年 9 月", unit="%",
                 what="五歲組（0–4 … 80–84、85 以上，共 18 組）各占戶籍人口的百分比，男女合計；任何一組不到 10 人整欄 null；戶籍不等於實際居住"),
        migRoll=dict(
            period="25 個窗：結束月份民國 113 年 9 月 → 115 年 9 月逐月（2024-09 → 2026-09），每個窗是到結束月份為止的連續 12 個月",
            unit="每千人",
            what=("戶籍遷入減遷出的 12 個月合計（和 mig 同一種算法），除以結束月份當月或之前最近的一次人口"
                  "（手上只有民國 112、113、114 年 12 月與 115 年 9 月四個月份）；第 1、13、25 個數就是 migY1、migY2、mig；"
                  "任何一個窗遷入加遷出不到 10 人整欄 null；2025 年 2、3、5 月全台戶籍遷移量特別多，原因沒有驗證，"
                  "包含這幾個月的窗會受影響；縮時只是把過去的窗一格一格播出來，不是預測；戶籍不等於實際居住"),
        ),
        natDep=dep_of(sum(young.values()), sum(old_d.values()), sum(pop_d.values())),
        natPyr=pyr_of(nat_bands),
        source="實價登錄、內政部戶政司、財政資料中心、內政部鄉鎮界 1140318（彙整於 warehouse/taiwan_region.sqlite，來源細節見 meta_source 表）",
        # T22b 新增（放在最後，原有的 meta 鍵與值不動）
        priceQ=dict(period="2025-07～2026-06", unit="萬元／坪",
                    what=("[Q1, 中位數, Q3]：和 price 同一批成屋成交的每坪單價，四分位用線性內插；中位數就是 price。"
                          "只在 price 有值（warehouse 要近一年與前一年都 30 筆以上才算中位數）而且樣本 30 筆以上才寫，其餘 null")),
        ageQ=dict(period="2023-10～2026-09", unit="年",
                  what="[Q1, 中位數, Q3]：和 age 同一批近三年成交房子的屋齡，四分位用線性內插；中位數就是 age；樣本 30 筆以上才寫，其餘 null"),
        popChg="沒有：warehouse 的戶籍人口只有民國 112、113、114 年 12 月與 115 年 9 月四個月份，沒有每月人口，算不出近一年（2025-09→2026-09）的增減",
        builtT22b="2026-11-16",
    )
    OUT.write_text(json.dumps(dict(meta=meta, towns=out), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = len(out)
    cnt = lambda f: sum(1 for t in out if t[f] is not None)
    print(f"towns={n} price={cnt('price')} age={cnt('age')} rent={cnt('rent')} mig={cnt('mig')} old65={cnt('old65')} inc={cnt('inc')} migY1={cnt('migY1')} migMonthly={cnt('migMonthly')} "
          f"flagUp={sum(t['migFlag'] == 'up' for t in out)} flagDown={sum(t['migFlag'] == 'down' for t in out)} "
          f"pti={cnt('pti')} dep={cnt('dep')} pyr={cnt('pyr')} migRoll={cnt('migRoll')} priceQ={cnt('priceQ')} ageQ={cnt('ageQ')} natDep={meta['natDep']} bytes={OUT.stat().st_size}")


if __name__ == "__main__":
    main()
