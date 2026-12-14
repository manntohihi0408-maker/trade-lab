import time
import pandas as pd
import yfinance as yf

codes = [f"{c}.T" for c in range(1301, 10000)]
BATCH = 200
data = []

for i in range(0, len(codes), BATCH):
    chunk = codes[i:i + BATCH]
    try:
        df = yf.download(chunk, period="1y", auto_adjust=False,
                         group_by="ticker", threads=True, progress=False)
    except Exception as e:
        print("download error", e)
        continue
    for t in chunk:
        try:
            d = df[t][["High", "Close", "Volume"]].dropna()
        except Exception:
            continue
        if len(d) >= 60:
            data.append((t, d))
    print(i, len(data), flush=True)
    time.sleep(1)

latest = max(d.index[-1] for _, d in data)
rows = []
for t, d in data:
    if d.index[-1] != latest:
        continue
    close = d["Close"].iloc[-1]
    prev_close = d["Close"].iloc[-2]
    high_1y_before = d["High"].iloc[:-1].max()
    vol_avg = d["Volume"].iloc[-21:-1].mean()
    if vol_avg <= 0:
        continue
    turnover = close * vol_avg / 1e8
    rows.append({
        "code": t.replace(".T", ""),
        "close": close,
        "chg": (close / prev_close - 1) * 100,
        "new_high": d["High"].iloc[-1] >= high_1y_before,
        "vol_ratio": d["Volume"].iloc[-1] / vol_avg,
        "turnover": turnover,
    })

r = pd.DataFrame(rows)
r = r[r["turnover"] >= 1.0]
pick = r[r["new_high"] & (r["vol_ratio"] >= 2)].sort_values("vol_ratio", ascending=False)

lines = [
    f"# スクリーニング結果 {latest.date()}",
    "",
    f"対象 {len(r)} 銘柄（20日平均売買代金1億円以上）",
    "条件: 1年来高値を更新 かつ 出来高が20日平均の2倍以上",
    f"該当 {len(pick)} 銘柄",
    "",
    "| コード | 終値 | 前日比% | 出来高倍率 | 売買代金(億) |",
    "|---|---|---|---|---|",
]
for _, x in pick.head(50).iterrows():
    lines.append(f"| {x.code} | {x.close:.0f} | {x.chg:+.1f} | {x.vol_ratio:.1f} | {x.turnover:.1f} |")

open("results.md", "w", encoding="utf-8").write("\n".join(lines))
print("\n".join(lines[:15]))
