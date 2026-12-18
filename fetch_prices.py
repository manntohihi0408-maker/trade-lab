import json
import os
import time
import datetime as dt
import numpy as np
import requests
import pandas as pd

KEY = os.environ["JQUANTS_API_KEY"]
HEAD = {"x-api-key": KEY}
BARS = "https://api.jquants.com/v2/equities/bars/daily"
MASTER = "https://api.jquants.com/v2/equities/master"


def fetch_all(url, base_params):
    rows, pk = [], None
    while True:
        params = dict(base_params)
        if pk:
            params["pagination_key"] = pk
        r = None
        for _ in range(5):
            r = requests.get(url, headers=HEAD, params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(15)
                continue
            break
        if r.status_code != 200:
            print(url, base_params, r.status_code, r.text[:200], flush=True)
            return rows
        j = r.json()
        rows += j.get("data", [])
        pk = j.get("pagination_key")
        time.sleep(1.1)
        if not pk:
            return rows


master = pd.DataFrame(fetch_all(MASTER, {}))
print("master", len(master), flush=True)

today = dt.date.today()
all_rows = []
for n in range(0, 380):
    d = today - dt.timedelta(days=n)
    if d.weekday() >= 5:
        continue
    rows = fetch_all(BARS, {"date": d.strftime("%Y%m%d")})
    all_rows += rows
    print(d, len(rows), flush=True)

df = pd.DataFrame(all_rows)[["Date", "Code", "AdjH", "AdjL", "AdjC", "AdjVo", "Va"]]
df["Date"] = pd.to_datetime(df["Date"])
df = df.drop_duplicates(["Date", "Code"])


def pv(col):
    return df.pivot(index="Date", columns="Code", values=col).sort_index()


H, L, C, V, A = pv("AdjH"), pv("AdjL"), pv("AdjC"), pv("AdjVo"), pv("Va")
latest = H.index[-1]
close = C.iloc[-1]
ma25 = C.rolling(25).mean()


def hi_flag(n):
    return H >= H.shift(1).rolling(n, min_periods=int(n * 0.6)).max()


def since(flag):
    base = np.arange(len(flag))[:, None] * np.ones((1, flag.shape[1]))
    pos = pd.DataFrame(base, index=flag.index, columns=flag.columns).where(flag)
    return (len(flag) - 1) - pos.ffill().iloc[-1]


out = pd.DataFrame({
    "p": close,
    "g": (C.iloc[-1] / C.iloc[-2] - 1) * 100,
    "v": V.iloc[-1] / V.iloc[-21:-1].mean(),
    "t": A.iloc[-21:-1].mean() / 1e8,
    "r5": (C.iloc[-1] / C.iloc[-6] - 1) * 100,
    "r20": (C.iloc[-1] / C.iloc[-21] - 1) * 100,
    "dd": (close / H.iloc[-250:].max() - 1) * 100,
    "bu": (H.iloc[:-1] < H.iloc[-1]).iloc[::-1].astype(int).cumprod().sum(),
    "s20": since(hi_flag(20)),
    "s60": since(hi_flag(60)),
    "s120": since(hi_flag(120)),
    "s250": since(hi_flag(250)),
    "sl": since(L <= L.shift(1).rolling(60, min_periods=40).min()).fillna(999),
    "x25": since((C > ma25) & (C.shift(1) <= ma25.shift(1))),
    "m25": (close / ma25.iloc[-1] - 1) * 100,
})
hd = pd.Series(0, index=H.columns)
for n in (20, 60, 120, 250):
    hd[H.iloc[-1] >= H.iloc[-(n + 1):-1].max()] = n
out["h"] = hd
out = out[out["p"].notna() & (out["t"] >= 0.3)]

m = master.drop_duplicates("Code").set_index("Code")
out["n"] = out.index.map(m["CoName"])
out["s"] = out.index.map(m["S33Nm"])
out["m"] = out.index.map(m["MktNm"])
out["c"] = [x[:4] for x in out.index]

sec = out["s"].dropna()
ret = C[sec.index].pct_change()
grp = ret.T.groupby(sec).mean().T


def sret(k):
    return ((1 + grp.iloc[-k:].fillna(0)).prod() - 1) * 100


tbl = pd.DataFrame({"r1": sret(1), "r5": sret(5), "r20": sret(20)})
va = A[sec.index].T.groupby(sec).sum().T
tbl["va"] = va.iloc[-1] / va.iloc[-21:-1].mean()
tbl["n"] = sec.value_counts()
tbl.index.name = "s"
idx = ((1 + grp.iloc[-60:].fillna(0)).cumprod() * 100).round(1)

payload = {
    "date": str(latest.date()),
    "rows": json.loads(out.round(2).to_json(orient="records", force_ascii=False)),
    "sectors": json.loads(tbl.round(2).reset_index().to_json(orient="records", force_ascii=False)),
    "series": {
        "dates": [d.strftime("%m/%d") for d in idx.index],
        "data": {k: [float(v) for v in idx[k]] for k in idx.columns},
    },
}
with open("data.json", "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
print("rows", len(out), latest.date())

rg5 = ((H.iloc[-5:].max() - L.iloc[-5:].min()) / close * 100).reindex(out.index)
for row, w in zip(payload["rows"], rg5):
    row["w5"] = None if pd.isna(w) else round(float(w), 2)
with open("data.json", "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

try:
    FIN = "https://api.jquants.com/v2/fins/summary"
    EDATE = "https://api.jquants.com/v2/fins/earnings-date"
    cc = C.iloc[-60:][out.index]
    dates = [x.strftime("%Y-%m-%d") for x in cc.index]
    closes = {}
    for code5 in cc.columns:
        closes[code5[:4]] = [None if pd.isna(v) else round(float(v), 1)
                             for v in cc[code5]]
    wanted = set(closes)
    ev = {}
    shown = False
    for day in cc.index:
        rows = fetch_all(FIN, {"date": day.strftime("%Y%m%d")})
        if rows and not shown:
            print("fins sample", rows[0], flush=True)
            shown = True
        for r in rows:
            code = str(r.get("Code", ""))[:4]
            if code not in wanted:
                continue
            item = [day.strftime("%Y-%m-%d"), str(r.get("DocType") or "決算・財務開示")]
            if item not in ev.setdefault(code, []):
                ev[code].append(item)
        print("fins", day.date(), len(rows), flush=True)
    up = {}
    for n in range(0, 21):
        day = today + dt.timedelta(days=n)
        if day.weekday() >= 5:
            continue
        rows = fetch_all(EDATE, {"scheduled_date": day.strftime("%Y%m%d")})
        for r in rows:
            code = str(r.get("Code", ""))[:4]
            if code in wanted:
                up[code] = day.strftime("%Y-%m-%d")
    with open("charts.json", "w", encoding="utf-8") as f:
        json.dump({"d": dates, "c": closes, "ev": ev, "up": up}, f,
                  ensure_ascii=False, separators=(",", ":"))
    print("charts", len(closes), len(ev), len(up), flush=True)
except Exception as e:
    print("charts failed", e, flush=True)
