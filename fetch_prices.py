import os
import time
import datetime as dt
import requests
import pandas as pd

KEY = os.environ["JQUANTS_API_KEY"]
HEAD = {"x-api-key": KEY}
URL = "https://api.jquants.com/v2/equities/bars/daily"


def get_day(d):
    rows, pk = [], None
    while True:
        params = {"date": d.strftime("%Y%m%d")}
        if pk:
            params["pagination_key"] = pk
        r = None
        for _ in range(5):
            r = requests.get(URL, headers=HEAD, params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(15)
                continue
            break
        if r.status_code != 200:
            print(d, r.status_code, r.text[:200], flush=True)
            return rows
        j = r.json()
        rows += j.get("data", [])
        pk = j.get("pagination_key")
        time.sleep(1.1)
        if not pk:
            return rows


today = dt.date.today()
all_rows = []
days_ok = 0
for n in range(0, 380):
    d = today - dt.timedelta(days=n)
    if d.weekday() >= 5:
        continue
    rows = get_day(d)
    if rows:
        days_ok += 1
        all_rows += rows
    print(d, len(rows), flush=True)

df = pd.DataFrame(all_rows)[["Date", "Code", "AdjH", "AdjC", "AdjVo", "Va"]]
df["Date"] = pd.to_datetime(df["Date"])
df = df.sort_values(["Code", "Date"])
latest = df["Date"].max()

g = df.groupby("Code")
df["prev_close"] = g["AdjC"].shift(1)
df["hi_prev"] = g["AdjH"].transform(
    lambda s: s.shift(1).rolling(250, min_periods=120).max())
df["vo_avg"] = g["AdjVo"].transform(lambda s: s.shift(1).rolling(20).mean())
df["va_avg"] = g["Va"].transform(lambda s: s.shift(1).rolling(20).mean())

t = df[df["Date"] == latest].copy()
t["chg"] = (t["AdjC"] / t["prev_close"] - 1) * 100
t["vol_ratio"] = t["AdjVo"] / t["vo_avg"]
t["new_high"] = t["AdjH"] >= t["hi_prev"]
t["turnover"] = t["va_avg"] / 1e8
t = t[t["turnover"] >= 1.0]

pick = t[t["new_high"] & (t["chg"] > 0) & (t["vol_ratio"] >= 2)]
pick = pick.sort_values("vol_ratio", ascending=False)
highs = t[t["new_high"]].sort_values("turnover", ascending=False)


def table(x, n):
    out = ["| コード | 終値 | 前日比% | 出来高倍率 | 売買代金(億) |",
           "|---|---|---|---|---|"]
    for _, r in x.head(n).iterrows():
        out.append(f"| {r.Code[:4]} | {r.AdjC:.0f} | {r.chg:+.1f} | "
                   f"{r.vol_ratio:.1f} | {r.turnover:.1f} |")
    return out


lines = [
    f"# スクリーニング結果 {latest.date()}",
    "",
    f"取得できた営業日数: {days_ok}",
    f"対象 {len(t)} 銘柄（20日平均売買代金1億円以上）",
    "",
    f"## 新高値 かつ 前日比プラス かつ 出来高2倍以上（{len(pick)}銘柄）",
    "",
] + table(pick, 50) + [
    "",
    f"## 1年来高値更新（売買代金の大きい順・上位30／全{len(highs)}銘柄）",
    "",
] + table(highs, 30)

open("results.md", "w", encoding="utf-8").write("\n".join(lines))
print("\n".join(lines[:12]))
