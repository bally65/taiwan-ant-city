"""國道 24 小時車次占比 → data/hourly_share.json（全島車流鏡頭「先選再看」，T3 卡）。

只讀資料庫表 tdcs_od_hour（唯讀），條件寫死（T3 卡 4.1）：
  日期 between '2026-09-01' and '2026-09-14'（該期間的 10 個平日）
  起點門架 <> 終點門架（同一門架進出的旅次排除）
占比 = 各小時 10 天合計車次 ÷ 10 天全部車次；shareMin/shareMax = 逐日占比的最低／最高。
car = 車種 31（小客車）；truck = 車種 32、42、5（小貨車、大貨車、聯結車）合計；41 大客車兩邊都不算。
不輸出名次，名次由頁面從 share 算。

用法：<家目錄>/.local/share/light-skills/venv/bin/python -I build_hourly_share.py
"""
import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # realestate_lvr/
DB = ROOT / "warehouse" / "taiwan_region.sqlite"
OUT = HERE / "data" / "hourly_share.json"
D0, D1 = "2026-09-01", "2026-09-14"
CAR = ("31",)
TRUCK = ("32", "42", "5")


def shares(tot):
    s = sum(tot)
    return [round(t / s, 6) for t in tot]


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute(
        "select 日期, 小時, 車種, sum(旅次) from tdcs_od_hour "
        "where 日期 between ? and ? and 起點門架 <> 終點門架 group by 1, 2, 3", (D0, D1)).fetchall()
    same, allt = con.execute(
        "select sum(case when 起點門架 = 終點門架 then 旅次 else 0 end), sum(旅次) from tdcs_od_hour "
        "where 日期 between ? and ?", (D0, D1)).fetchone()
    con.close()

    days = sorted({r[0] for r in rows})
    tot = [0] * 24
    car = [0] * 24
    trk = [0] * 24
    byday = {d: [0] * 24 for d in days}
    for d, h, v, t in rows:
        h = int(h)
        tot[h] += t
        byday[d][h] += t
        if str(v) in CAR:
            car[h] += t
        elif str(v) in TRUCK:
            trk[h] += t
    dshare = {d: [x / sum(v) for x in v] for d, v in byday.items()}
    out = {
        "days": len(days),
        "dates": days,
        "period": f"{D0} 至 {D1} 的平日",
        "avgTripsPerDay": round(sum(tot) / len(days)),
        "share": shares(tot),
        "shareMin": [round(min(dshare[d][h] for d in days), 6) for h in range(24)],
        "shareMax": [round(max(dshare[d][h] for d in days), 6) for h in range(24)],
        "car": shares(car),
        "truck": shares(trk),
        "meta": {
            "unit": "share 等為各小時車次占全日車次的比例（0–1）；avgTripsPerDay 為每個平日平均旅次",
            "source": "交通部高速公路局 TDCS M08A（門架對門架旅次），資料庫表 tdcs_od_hour",
            "filter": f"日期 {D0} 至 {D1}（{len(days)} 個平日）；排除起點門架等於終點門架的旅次，"
                      f"占該期間全部旅次的 {100 * same / allt:.1f}%",
            "vehicle": "car＝車種 31 小客車；truck＝車種 32 小貨車、42 大貨車、5 聯結車合計；41 大客車兩邊都不算",
            "hour": "M08A 第一欄「時間」取小時（realestate_lvr/scripts/tdcs.py 第 33 行）；"
                    "這一欄是不是車輛進入國道的時間，未確認",
            "limits": [
                "只有 2026 年 9 月 10 個平日，不代表假日與整年",
                "只有車次，沒有車速，也沒有旅行時間",
                "沒有每趟車的目的",
                "一趟旅次整筆算在它記錄的那個小時",
            ],
        },
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    print("days", len(days), days)
    print("avgTripsPerDay", out["avgTripsPerDay"], "excluded same-gantry %.2f%%" % (100 * same / allt))
    order = sorted(range(24), key=lambda h: -tot[h])
    for h in order[:3]:
        print(f"top h={h:2d} {100 * out['share'][h]:.2f}%  day range {100 * out['shareMin'][h]:.2f}-{100 * out['shareMax'][h]:.2f}%")
    lo = order[-1]
    print(f"min h={lo} {100 * out['share'][lo]:.2f}%  ratio max/min {tot[order[0]] / tot[lo]:.2f}")
    print("peak hour per day", [max(range(24), key=lambda h: byday[d][h]) for d in days])
    for k in ("car", "truck"):
        s = out[k]
        o = sorted(range(24), key=lambda h: -s[h])
        print(k, "top", [(h, round(100 * s[h], 2)) for h in o[:4]], "h18", round(100 * s[18], 2), "h19", round(100 * s[19], 2),
              "h7", round(100 * s[7], 2), "h17", round(100 * s[17], 2))
    print("sums", round(sum(out["share"]), 6), round(sum(out["car"]), 6), round(sum(out["truck"]), 6))


if __name__ == "__main__":
    main()
