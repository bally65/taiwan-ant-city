"""鄉鎮房價 × 到市中心直線距離 → data/bidrent.json（全島「距離與房價」鏡頭，T2 卡）。

只讀 data/housing.json（與其他鏡頭的房價同一份）和兩個國土測繪中心車站圖層，不碰資料庫。
擬合只用來畫一條參考線，殘差是「和曲線的差距」，不是價格高低的評價。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_bidrent.py
定義（T2 卡 4.1，寫死）：
  distKm      鄉鎮 label 座標（EPSG:3826）到中心的直線距離 ÷1000
  擬合        ln(price) = a + b·distKm，最小平方法，不加權
  slopePct10km = 100·(exp(10b) − 1)
  r2          上面那條的 R²（status 只看它）
  r2Age       ln(price) ~ distKm + age 的 R²
  fit         exp(a + b·distKm)；residPct = 100·(price/fit − 1)
  residAdjPct 同上，用加屋齡的擬合；age 為 null 時 null
  flag        status 為 ok/mid、priceN≥100、|residAdjPct|≥30
"""
import json
import math
from pathlib import Path

import geopandas as gpd
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # realestate_lvr/
HOUSING = HERE / "data" / "housing.json"
OUT = HERE / "data" / "bidrent.json"
RAIL = ROOT / "data" / "transport" / "nlsc_rail"
TRA = f"zip://{RAIL / 'MARK_臺鐵車站_1150109.zip'}!MARK_臺鐵車站.shp"
MRT = f"zip://{RAIL / '捷運車站_1150409.zip'}!MARK_捷運車站_1150409.shp"

# 卡上第 2 節的中心座標（只拿來核對圖層讀出的值，差 >200 m 就停）
METROS = [
    dict(id="tp", name="台北", counties=["臺北市", "新北市", "基隆市"], layer="tra", station="臺鐵臺北車站", expect=(302144, 2771129)),
    dict(id="ty", name="桃園", counties=["桃園市"], layer="tra", station="臺鐵桃園車站", expect=(281744, 2764573)),
    dict(id="hc", name="新竹", counties=["新竹市", "新竹縣"], layer="tra", station="臺鐵新竹車站", expect=(247132, 2743794)),
    dict(id="tc", name="台中", counties=["臺中市"], layer="tra", station="臺鐵臺中車站", expect=(218179, 2670240)),
    dict(id="tn", name="台南", counties=["臺南市"], layer="tra", station="臺鐵臺南車站", expect=(169267, 2544188)),
    dict(id="kh", name="高雄", counties=["高雄市"], layer="mrt", station="高雄捷運美麗島站_O5,R10", expect=(178244, 2503628)),
]
MAX_OFF_M = 200
FLAG_N = 100
FLAG_RESID = 30


def status_of(n, r2):
    if n < 10:
        return "few"
    if n >= 15 and r2 >= 0.7:
        return "ok"
    if r2 >= 0.4:
        return "mid"
    return "no"


def ols(X, y):
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ beta
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return beta, pred, 1 - ss_res / ss_tot


def main():
    # 圖層是 TWD97[2020] TM2 121°（與 EPSG:3826 同投影參數）；下面用卡上座標核對
    layers = {"tra": gpd.read_file(TRA), "mrt": gpd.read_file(MRT)}
    towns = json.loads(HOUSING.read_text(encoding="utf-8"))["towns"]

    metros_out, towns_out = [], []
    for m in METROS:
        g = layers[m["layer"]]
        hit = g[g["MARKNAME1"] == m["station"]]
        if len(hit) != 1:
            raise SystemExit(f"{m['station']} 在圖層裡找到 {len(hit)} 筆，不是 1 筆")
        cx, cy = float(hit.geometry.iloc[0].x), float(hit.geometry.iloc[0].y)
        off = math.hypot(cx - m["expect"][0], cy - m["expect"][1])
        if off > MAX_OFF_M:
            raise SystemExit(f"{m['station']} 圖層座標 ({cx:.0f},{cy:.0f}) 和卡上差 {off:.0f} m，停下回報")

        sub = [t for t in towns if t["county"] in m["counties"] and t["price"] is not None]
        n = len(sub)
        d = np.array([math.hypot(t["label"][0] - cx, t["label"][1] - cy) / 1000 for t in sub])
        lp = np.log(np.array([t["price"] for t in sub], dtype=float))
        (a, b), pred, r2 = ols(np.column_stack([np.ones(n), d]), lp)

        has_age = [i for i, t in enumerate(sub) if t["age"] is not None]
        ia = np.array(has_age)
        age = np.array([sub[i]["age"] for i in has_age], dtype=float)
        betaA, predA, r2a = ols(np.column_stack([np.ones(len(ia)), d[ia], age]), lp[ia])
        predA_full = {int(i): float(p) for i, p in zip(ia, predA)}

        st = status_of(n, r2)
        metros_out.append(dict(
            id=m["id"], name=m["name"],
            center=dict(name=m["station"].split("_")[0], xy=[round(cx), round(cy)]),
            counties=m["counties"], n=n, a=round(float(a), 5), b=round(float(b), 6),
            slopePct10km=round(100 * (math.exp(10 * b) - 1), 1),
            r2=round(r2, 3), r2Age=round(r2a, 3), status=st,
        ))
        for i, t in enumerate(sub):
            fit = math.exp(pred[i])
            resid = 100 * (t["price"] / fit - 1)
            if i in predA_full:
                residA = 100 * (t["price"] / math.exp(predA_full[i]) - 1)
            else:
                residA = None
            flag = (st in ("ok", "mid") and t["priceN"] >= FLAG_N
                    and residA is not None and abs(residA) >= FLAG_RESID)
            towns_out.append(dict(
                key=t["key"], metro=m["id"], distKm=round(float(d[i]), 2), price=t["price"],
                priceN=t["priceN"], age=t["age"], fit=round(fit, 1), residPct=round(resid, 1),
                residAdjPct=None if residA is None else round(residA, 1), flag=bool(flag),
            ))

    meta = dict(
        built="2026-11-15",
        rules="只呈現鄉鎮群體統計（房價沿用 housing.json：少於 10 筆為 null，不納入）；不接單筆交易；曲線只是參考線，不是價格高低的評價。",
        price="成屋成交單價中位數，2025-07～2026-06，萬元／坪，不含預售屋（同 housing.json）",
        age="近三年有成交的房子的屋齡中位數（2023-10～2026-09），不是全部房子",
        dist="鄉鎮代表點（內政部鄉鎮界 1140318 的 representative point）到中心車站的直線距離，公里；沒算山、河和路",
        center="國土測繪中心 臺鐵車站點位 1150109、捷運車站點位 1150409",
        fit="ln(房價) = a + b·距離，最小平方法、不加權；r2Age 另加成交屋齡為自變數",
        flag=f"都會 status 為 ok 或 mid、成交筆數 ≥{FLAG_N}、加屋齡後與曲線差距 ≥{FLAG_RESID}%",
        status="few：鄉鎮少於 10；ok：n≥15 且 R²≥0.7；mid：R²≥0.4；no：R²<0.4",
    )
    OUT.write_text(json.dumps(dict(meta=meta, metros=metros_out, towns=towns_out), ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    for mo in metros_out:
        print(f"{mo['id']} {mo['name']} n={mo['n']} slope10km={mo['slopePct10km']}% r2={mo['r2']} r2Age={mo['r2Age']} "
              f"status={mo['status']} center={mo['center']['name']}{mo['center']['xy']}")
    fl = [t for t in towns_out if t["flag"]]
    names = {t["key"]: t["name"] for t in towns}
    print(f"flag={len(fl)}")
    for t in fl:
        print(f"  {t['metro']} {names[t['key']]} priceN={t['priceN']} age={t['age']} residPct={t['residPct']} residAdjPct={t['residAdjPct']}")
    print(f"towns={len(towns_out)} bytes={OUT.stat().st_size}")


if __name__ == "__main__":
    main()
