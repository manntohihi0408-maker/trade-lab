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

try:
    bt = pd.DataFrame(all_rows)[["Date", "Code", "AdjO", "AdjH", "AdjL", "AdjC", "AdjVo", "Va"]]
    for c in ["AdjO", "AdjH", "AdjL", "AdjC", "AdjVo", "Va"]:
        bt[c] = pd.to_numeric(bt[c], errors="coerce")
    bt["Date"] = pd.to_datetime(bt["Date"])
    bt = bt.drop_duplicates(["Date", "Code"])

    def P(col):
        return bt.pivot(index="Date", columns="Code", values=col).sort_index()

    bC = P("AdjC")
    bO, bH, bL, bV, bA = [P(c).reindex_like(bC) for c in ["AdjO", "AdjH", "AdjL", "AdjVo", "Va"]]
    prevH = bH.shift(1)
    hi20 = prevH.rolling(20, min_periods=15).max()
    hi60 = prevH.rolling(60, min_periods=40).max()
    tov = bA.shift(1).rolling(20, min_periods=15).mean() / 1e8
    vr = bV / bV.shift(1).rolling(20, min_periods=15).mean()
    chg = (bC / bC.shift(1) - 1) * 100
    m25 = (bC / bC.rolling(25, min_periods=20).mean() - 1) * 100
    entry = bO.shift(-1)
    locked = (entry == bH.shift(-1)) & (bH.shift(-1) == bL.shift(-1)) & (entry > bC * 1.03)
    ok = entry.notna() & ~locked & (tov >= 1.0)
    ev = (bH >= hi20) & ok
    ks = [1, 3, 5, 10, 20]
    rets = {k: (bC.shift(-k) / entry - 1) * 100 for k in ks}

    def flat(x):
        return x.to_numpy().ravel()

    n = bC.shape[1]
    mask = flat(ev).astype(bool)
    E = pd.DataFrame({
        "date": np.repeat(bC.index.to_numpy(), n)[mask],
        "vr": flat(vr)[mask], "chg": flat(chg)[mask],
        "m25": flat(m25)[mask], "tov": flat(tov)[mask],
        "h60": flat(bH >= hi60)[mask].astype(bool),
    })
    for k in ks:
        E["r%d" % k] = flat(rets[k])[mask]
    okm = flat(ok).astype(bool)
    base = {k: flat(rets[k])[okm] for k in ks}

    def st(v):
        v = np.asarray(v, dtype=float)
        v = v[~np.isnan(v)]
        if len(v) < 30:
            return None
        return len(v), (v > 0).mean() * 100, v.mean(), float(np.median(v)), float(np.quantile(v, 0.1))

    def line(name, v5, v10):
        a, b = st(v5), st(v10)
        if a is None:
            return None
        s = "| %s | %d | %.0f%% | %+.2f | %+.2f | " % (name, a[0], a[1], a[2], a[3])
        s += ("%.0f%% | %+.2f | %+.2f |" % (b[1], b[2], b[3])) if b else "- | - | - |"
        return s

    HEAD = ["| 区分 | 件数 | 5日勝率 | 5日平均% | 5日中央値% | 10日勝率 | 10日平均% | 10日中央値% |",
            "|---|---|---|---|---|---|---|---|"]
    ud = np.sort(E["date"].unique())
    mid = ud[len(ud) // 2]
    L = ["# 検証：20日高値を更新した銘柄のその後", "",
         "- 期間: %s 〜 %s（イベント %d 件）" % (pd.Timestamp(ud[0]).date(), pd.Timestamp(ud[-1]).date(), len(E)),
         "- 条件: その日に20日高値を更新（直近20日平均売買代金1億円以上）",
         "- 買い: 翌営業日の寄り付き。売り: 買った日から数えて◯日後の引け",
         "- 寄りからストップ高張り付きで買えない日は除外。手数料・金利は未考慮",
         "- 勝率は、プラスで終わった割合。中央値が極端な値の影響を受けにくい",
         "- 市場平均は、同じ期間・同じ流動性の全銘柄を毎日買った場合",
         "", "## 保有日数ごとの成績", "",
         "| 保有日数 | 件数 | 勝率 | 平均% | 中央値% | 下位10%点 | 市場平均% | 平均の差 |",
         "|---|---|---|---|---|---|---|---|"]
    for k in ks:
        a = st(E["r%d" % k])
        b = base[k][~np.isnan(base[k])]
        if a:
            L.append("| %d日 | %d | %.0f%% | %+.2f | %+.2f | %+.2f | %+.2f | %+.2f |" % (
                k, a[0], a[1], a[2], a[3], a[4], b.mean(), a[2] - b.mean()))
    L += ["", "## 全体と市場平均", ""] + HEAD
    L.append(line("20日高値の翌日買い", E["r5"], E["r10"]))
    L.append(line("市場平均（全銘柄）", base[5], base[10]))
    L += ["", "## 前半と後半（同じ傾向が続くかの確認）", ""] + HEAD
    for nm, g in [("前半", E[E["date"] < mid]), ("後半", E[E["date"] >= mid])]:
        L.append(line(nm, g["r5"], g["r10"]))

    groups = [
        ("出来高倍率", "vr", [(0, 1, "1倍未満"), (1, 2, "1〜2倍"), (2, 3, "2〜3倍"), (3, 1e9, "3倍以上")]),
        ("当日の前日比%", "chg", [(-100, 0, "マイナス"), (0, 3, "0〜3%"), (3, 7, "3〜7%"), (7, 1e9, "7%以上")]),
        ("25日線からの乖離%", "m25", [(-100, 5, "5%未満"), (5, 10, "5〜10%"), (10, 20, "10〜20%"), (20, 1e9, "20%以上")]),
        ("売買代金（億・20日平均）", "tov", [(1, 3, "1〜3億"), (3, 10, "3〜10億"), (10, 1e9, "10億以上")]),
    ]
    for title, col, bins in groups:
        L += ["", "## " + title + "別", ""] + HEAD
        for lo, hi, nm in bins:
            g = E[(E[col] >= lo) & (E[col] < hi)]
            L.append(line(nm, g["r5"], g["r10"]))
    L += ["", "## 60日高値も同時に更新したか", ""] + HEAD
    L.append(line("同時に更新", E[E["h60"]]["r5"], E[E["h60"]]["r10"]))
    L.append(line("20日高値のみ", E[~E["h60"]]["r5"], E[~E["h60"]]["r10"]))
    L += ["", "## 組み合わせの例", ""] + HEAD
    combos = [
        ("出来高2倍以上 かつ 前日比3%以上", (E["vr"] >= 2) & (E["chg"] >= 3)),
        ("上記 かつ 25日線乖離10%未満", (E["vr"] >= 2) & (E["chg"] >= 3) & (E["m25"] < 10)),
        ("出来高2倍未満 かつ 前日比3%未満", (E["vr"] < 2) & (E["chg"] < 3)),
    ]
    for nm, m_ in combos:
        L.append(line(nm, E[m_]["r5"], E[m_]["r10"]))
    open("backtest.md", "w", encoding="utf-8").write("\n".join(x for x in L if x is not None))
    print("backtest done", len(E), flush=True)
except Exception as e:
    print("backtest failed", e, flush=True)

try:
    FIN2 = "https://api.jquants.com/v2/fins/summary"
    disc = {}
    for day in bC.index:
        rows = fetch_all(FIN2, {"date": day.strftime("%Y%m%d")})
        for r in rows:
            disc.setdefault(str(r.get("Code", ""))[:4], set()).add(day)
        print("fin", day.date(), len(rows), flush=True)
    col4 = [c[:4] for c in bC.columns]
    Dm = pd.DataFrame(False, index=bC.index, columns=sorted(set(col4)))
    for code, days in disc.items():
        if code in Dm.columns:
            Dm.loc[list(days), code] = True
    Dm = Dm.reindex(columns=col4)
    Dm.columns = bC.columns
    idx = pd.Series(np.arange(len(bC)), index=bC.index)
    pos = pd.DataFrame(np.arange(len(bC))[:, None] * np.ones((1, n)),
                       index=bC.index, columns=bC.columns).where(Dm)
    dsince = pos.ffill().rsub(idx, axis=0)

    msec = master.drop_duplicates("Code").set_index("Code")["S33Nm"]
    sser = pd.Series([msec.get(c) for c in bC.columns], index=bC.columns).fillna("__none__")
    keep = (tov.iloc[-1] >= 0.3) & (sser != "__none__")

    def secmean(x):
        return x.loc[:, keep].T.groupby(sser[keep]).mean().T

    sec20 = secmean(bC / bC.shift(20) - 1) * 100
    sec5 = secmean(bC / bC.shift(5) - 1) * 100
    vsum = bA.loc[:, keep].T.groupby(sser[keep]).sum().T
    secva = vsum.rolling(5).mean() / vsum.shift(5).rolling(20).mean()
    secrk = sec20.rank(axis=1, pct=True)

    def tostock(x):
        return x.reindex(columns=list(sser.values)).to_numpy().ravel()

    E2 = pd.DataFrame({
        "date": np.repeat(bC.index.to_numpy(), n)[mask],
        "r5": flat(rets[5])[mask], "r10": flat(rets[10])[mask],
        "ds": flat(dsince)[mask],
        "s20": tostock(sec20)[mask], "s5": tostock(sec5)[mask],
        "rk": tostock(secrk)[mask], "sv": tostock(secva)[mask],
    })
    ds, s20, s5, rk, sv = E2["ds"], E2["s20"], E2["s5"], E2["rk"], E2["sv"]
    allm = pd.Series(True, index=E2.index)
    e5 = ds <= 5
    e20 = ds <= 20
    p20 = s20 > 0
    p520 = (s5 > 0) & (s20 > 0)
    top = rk >= 2 / 3
    mid3 = (rk >= 1 / 3) & (rk < 2 / 3)
    bot = rk < 1 / 3
    vup = (sv > 1) & p20

    sets_a = [("決算から0〜5営業日", e5), ("決算から6〜20営業日", (ds > 5) & (ds <= 20)),
              ("決算から21営業日以上・不明", ~e20)]
    sets_b = [("業種20日プラス", p20), ("業種20日マイナス", s20 <= 0),
              ("業種5日・20日ともプラス", p520), ("業種20日 上位1/3", top),
              ("業種20日 中位1/3", mid3), ("業種20日 下位1/3", bot),
              ("業種の売買代金増 かつ 20日プラス", vup)]
    sets_c = [("決算20営業日以内 × 業種20日プラス", e20 & p20),
              ("決算5営業日以内 × 業種20日プラス", e5 & p20),
              ("決算20営業日以内 × 業種20日 上位1/3", e20 & top),
              ("決算5営業日以内 × 業種20日 上位1/3", e5 & top),
              ("決算20営業日以内 × 業種5日・20日ともプラス", e20 & p520)]
    first = E2["date"] < mid

    L2 = ["# 検証2：決算の直後・業種の資金フローで絞ると", "",
          "- 前回と同じ: 20日高値を更新した日の翌営業日寄りで買い、5日後・10日後の引けで売り",
          "- 決算＝財務情報の開示（業績予想の修正などを含む可能性があります）",
          "- 業種＝東証33業種。業種の騰落率は、売買代金0.3億円以上の銘柄の単純平均",
          "- 比較用に、全体と市場平均の行も入れています",
          "", "## 比較用", ""] + HEAD
    L2.append(line("20日高値の翌日買い（全体）", E2["r5"], E2["r10"]))
    L2.append(line("市場平均（全銘柄）", base[5], base[10]))
    for title, sets in [("決算からの日数別", sets_a), ("業種の資金フロー別", sets_b),
                        ("組み合わせ", sets_c)]:
        L2 += ["", "## " + title, ""] + HEAD
        for nm, c_ in sets:
            g = E2[c_]
            L2.append(line(nm, g["r5"], g["r10"]))
    L2 += ["", "## 前半と後半（同じ傾向が続くかの確認）", ""] + HEAD
    for nm, c_ in [("全体", allm)] + sets_c:
        L2.append(line(nm + "【前半】", E2[c_ & first]["r5"], E2[c_ & first]["r10"]))
        L2.append(line(nm + "【後半】", E2[c_ & ~first]["r5"], E2[c_ & ~first]["r10"]))
    open("backtest2.md", "w", encoding="utf-8").write(
        "\n".join(x for x in L2 if x is not None))
    print("backtest2 done", len(E2), flush=True)
except Exception as e:
    print("backtest2 failed", e, flush=True)

try:
    TH = HEAD
    HEAD = {"x-api-key": KEY}
    FIN2 = "https://api.jquants.com/v2/fins/summary"
    disc = {}
    for day in bC.index:
        rows = fetch_all(FIN2, {"date": day.strftime("%Y%m%d")})
        for r in rows:
            disc.setdefault(str(r.get("Code", ""))[:4], set()).add(day)
        print("fin", day.date(), len(rows), flush=True)
    col4 = [c[:4] for c in bC.columns]
    Dm = pd.DataFrame(False, index=bC.index, columns=sorted(set(col4)))
    for code, days in disc.items():
        if code in Dm.columns:
            Dm.loc[list(days), code] = True
    Dm = Dm.reindex(columns=col4)
    Dm.columns = bC.columns
    idx = pd.Series(np.arange(len(bC)), index=bC.index)
    pos = pd.DataFrame(np.arange(len(bC))[:, None] * np.ones((1, n)),
                       index=bC.index, columns=bC.columns).where(Dm)
    dsince = pos.ffill().rsub(idx, axis=0)

    msec = master.drop_duplicates("Code").set_index("Code")["S33Nm"]
    sser = pd.Series([msec.get(c) for c in bC.columns], index=bC.columns).fillna("__none__")
    keep = (tov.iloc[-1] >= 0.3) & (sser != "__none__")

    def secmean(x):
        return x.loc[:, keep].T.groupby(sser[keep]).mean().T

    sec20 = secmean(bC / bC.shift(20) - 1) * 100
    sec5 = secmean(bC / bC.shift(5) - 1) * 100
    vsum = bA.loc[:, keep].T.groupby(sser[keep]).sum().T
    secva = vsum.rolling(5).mean() / vsum.shift(5).rolling(20).mean()
    secrk = sec20.rank(axis=1, pct=True)

    def tostock(x):
        return x.reindex(columns=list(sser.values)).to_numpy().ravel()

    E2 = pd.DataFrame({
        "date": np.repeat(bC.index.to_numpy(), n)[mask],
        "r5": flat(rets[5])[mask], "r10": flat(rets[10])[mask],
        "ds": flat(dsince)[mask],
        "s20": tostock(sec20)[mask], "s5": tostock(sec5)[mask],
        "rk": tostock(secrk)[mask], "sv": tostock(secva)[mask],
    })
    ds, s20, s5, rk, sv = E2["ds"], E2["s20"], E2["s5"], E2["rk"], E2["sv"]
    allm = pd.Series(True, index=E2.index)
    e5 = ds <= 5
    e20 = ds <= 20
    p20 = s20 > 0
    p520 = (s5 > 0) & (s20 > 0)
    top = rk >= 2 / 3
    mid3 = (rk >= 1 / 3) & (rk < 2 / 3)
    bot = rk < 1 / 3
    vup = (sv > 1) & p20

    sets_a = [("決算から0〜5営業日", e5), ("決算から6〜20営業日", (ds > 5) & (ds <= 20)),
              ("決算から21営業日以上・不明", ~e20)]
    sets_b = [("業種20日プラス", p20), ("業種20日マイナス", s20 <= 0),
              ("業種5日・20日ともプラス", p520), ("業種20日 上位1/3", top),
              ("業種20日 中位1/3", mid3), ("業種20日 下位1/3", bot),
              ("業種の売買代金増 かつ 20日プラス", vup)]
    sets_c = [("決算20営業日以内 × 業種20日プラス", e20 & p20),
              ("決算5営業日以内 × 業種20日プラス", e5 & p20),
              ("決算20営業日以内 × 業種20日 上位1/3", e20 & top),
              ("決算5営業日以内 × 業種20日 上位1/3", e5 & top),
              ("決算20営業日以内 × 業種5日・20日ともプラス", e20 & p520)]
    first = E2["date"] < mid

    L2 = ["# 検証2：決算の直後・業種の資金フローで絞ると", "",
          "- 前回と同じ: 20日高値を更新した日の翌営業日寄りで買い、5日後・10日後の引けで売り",
          "- 決算＝財務情報の開示（業績予想の修正などを含む可能性があります）",
          "- 業種＝東証33業種。業種の騰落率は、売買代金0.3億円以上の銘柄の単純平均",
          "- 比較用に、全体と市場平均の行も入れています",
          "", "## 比較用", ""] + TH
    L2.append(line("20日高値の翌日買い（全体）", E2["r5"], E2["r10"]))
    L2.append(line("市場平均（全銘柄）", base[5], base[10]))
    for title, sets in [("決算からの日数別", sets_a), ("業種の資金フロー別", sets_b),
                        ("組み合わせ", sets_c)]:
        L2 += ["", "## " + title, ""] + TH
        for nm, c_ in sets:
            g = E2[c_]
            L2.append(line(nm, g["r5"], g["r10"]))
    L2 += ["", "## 前半と後半（同じ傾向が続くかの確認）", ""] + TH
    for nm, c_ in [("全体", allm)] + sets_c:
        L2.append(line(nm + "【前半】", E2[c_ & first]["r5"], E2[c_ & first]["r10"]))
        L2.append(line(nm + "【後半】", E2[c_ & ~first]["r5"], E2[c_ & ~first]["r10"]))
    open("backtest2.md", "w", encoding="utf-8").write(
        "\n".join(x for x in L2 if x is not None))
    print("backtest2 done", len(E2), flush=True)
except Exception as e:
    print("backtest2 retry failed", e, flush=True)

try:
    import traceback
    US = [("XLK", "情報技術"), ("XLF", "金融"), ("XLE", "エネルギー"), ("XLV", "ヘルスケア"),
          ("XLY", "一般消費財"), ("XLP", "生活必需品"), ("XLI", "資本財"), ("XLB", "素材"),
          ("XLU", "公益"), ("XLRE", "不動産"), ("XLC", "通信"), ("SMH", "半導体"),
          ("SPY", "S&P500"), ("QQQ", "ナスダック100")]
    ser = {}
    for sym, nm in US:
        for _try in range(3):
            try:
                r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/%s" % sym,
                                 params={"range": "1y", "interval": "1d"},
                                 headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
                if r.status_code != 200:
                    print("us status", sym, r.status_code, flush=True)
                    time.sleep(3)
                    continue
                res = r.json()["chart"]["result"][0]
                ts = res["timestamp"]
                adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") \
                    or res["indicators"]["quote"][0]["close"]
                s_ = pd.Series(adj, index=pd.to_datetime(ts, unit="s").normalize(), dtype=float)
                ser[sym] = s_[~s_.index.duplicated(keep="last")]
                break
            except Exception as e:
                print("us fail", sym, e, flush=True)
                time.sleep(3)
        time.sleep(1)
    dfu = pd.DataFrame(ser).sort_index().ffill().dropna(how="all").tail(250)
    names = dict(US)
    outu = {"d": [d_.strftime("%Y-%m-%d") for d_ in dfu.index], "s": {}}
    for sym in dfu.columns:
        outu["s"][sym] = {"n": names[sym],
                          "c": [None if pd.isna(x) else round(float(x), 2) for x in dfu[sym]]}
    json.dump(outu, open("us.json", "w", encoding="utf-8"), ensure_ascii=False)
    print("us ok", len(ser), len(dfu), flush=True)
except Exception as e:
    print("us failed", e, flush=True)
    print(traceback.format_exc()[-500:], flush=True)
