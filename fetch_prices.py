import os
import time
import datetime as dt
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

df = pd.DataFrame(all_rows)[["Date", "Code", "AdjH", "AdjC", "AdjVo", "Va"]]
df["Date"] = pd.to_datetime(df["Date"])
df = df.drop_duplicates(["Date", "Code"])

H = df.pivot(index="Date", columns="Code", values="AdjH").sort_index()
C = df.pivot(index="Date", columns="Code", values="AdjC").sort_index()
V = df.pivot(index="Date", columns="Code", values="AdjVo").sort_index()
A = df.pivot(index="Date", columns="Code", values="Va").sort_index()
latest = H.index[-1]

close = C.iloc[-1]
out = pd.DataFrame({
    "p": close,
    "g": (C.iloc[-1] / C.iloc[-2] - 1) * 100,
    "v": V.iloc[-1] / V.iloc[-21:-1].mean(),
    "t": A.iloc[-21:-1].mean() / 1e8,
    "r5": (C.iloc[-1] / C.iloc[-6] - 1) * 100,
    "r20": (C.iloc[-1] / C.iloc[-21] - 1) * 100,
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

js = out.round(2).to_json(orient="records", force_ascii=False)
open("data.json", "w", encoding="utf-8").write(
    '{"date":"%s","rows":%s}' % (latest.date(), js))
print("rows", len(out), latest.date())
