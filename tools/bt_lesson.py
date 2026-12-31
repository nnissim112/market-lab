"""30.12: test the lesson options one at a time, against the live rules.
python tools/bt_lesson.py futures|stocks|crypto   (run from repo root)
Unlike the older bt files, a candle is visible only after it CLOSED (a daily candle used to be visible, whole,
from its first minute = look-ahead), results are in R after fees, and open trades are marked to the last price."""
import sys, os, time, json, pickle, datetime as dt
from concurrent.futures import ProcessPoolExecutor
import pandas as pd
sys.path.insert(0, "src")
import engine

VARS = {"BASE": {}, "SEC_TREND": {"SEC_TREND": True}, "SEC_FILTER": {"SEC_FILTER": True},
        "BIGCAP_MID": {"BIGCAP_MID": True}, "ADAPT_TF": {"ADAPT_TF": True}, "TWIN": {"TWIN": True}}
LESSON = ["RETEST_ABOVE", "ZONE_OVER", "ASIA_OUT", "LATE", "SHARED_EXIT", "TWIN_EDGE"]
LIVE = {"BIGCAP_MID": True, "TWIN": True}          # what already runs since 30.12
VARS |= {"LIVE": LIVE} | {k: {**LIVE, k: True} for k in LESSON}
VARS["NO_ASIA"] = {**LIVE, **{k: True for k in LESSON if k != "ASIA_OUT"}}
VARS["ALL"] = {**LIVE, **{k: True for k in LESSON}}
FOR = {"futures": ["BASE", "SEC_TREND", "SEC_FILTER", "TWIN", "LIVE"] + LESSON + ["NO_ASIA", "ALL"],
       "stocks": ["BASE", "SEC_TREND", "SEC_FILTER", "BIGCAP_MID", "ADAPT_TF", "LIVE", "RETEST_ABOVE", "ZONE_OVER", "NO_ASIA"],
       "crypto": ["BASE", "SEC_TREND", "SEC_FILTER", "ADAPT_TF", "RETEST_ABOVE", "ZONE_OVER", "NO_ASIA"]}
DUR = {"5m": 5, "15m": 15, "1h": 60, "1d": 1440}
CACHE = os.environ.get("BT_CACHE", "/tmp/bt_cache"); os.makedirs(CACHE, exist_ok=True)

def yf_get(sym, tf, period):
    import yfinance as yf
    df = yf.download(sym, period=period, interval=tf, progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex): df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
    df.index = pd.to_datetime(df.index, utc=True); return df

def cb_get(sym, tf, days):
    import urllib.request
    end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    s, out, step = end - dt.timedelta(days=days), [], dt.timedelta(minutes=DUR[tf] * 299)
    while s < end:
        e = min(s + step, end)
        u = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity={DUR[tf]*60}&start={s:%Y-%m-%dT%H:%M:%SZ}&end={e:%Y-%m-%dT%H:%M:%SZ}"
        for k in range(4):
            try:
                out += json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "bt"}), timeout=20).read()); break
            except Exception:
                if k == 3: raise
                time.sleep(2)
        s = e; time.sleep(0.12)
    df = pd.DataFrame(out, columns=["t", "low", "high", "open", "close", "volume"]).drop_duplicates("t")
    df["t"] = pd.to_datetime(df["t"], unit="s", utc=True)
    return df.sort_values("t").set_index("t")[["open", "high", "low", "close", "volume"]]

def get(kind, sym, tf):
    f = f"{CACHE}/{sym}_{tf}.pkl"
    if not os.path.exists(f):
        if kind == "crypto": df = cb_get(sym, tf, 700 if tf == "1d" else 200)
        else: df = yf_get(sym, tf, {"1d": "5y", "1h": "720d", "15m": "60d", "5m": "60d"}[tf])
        pickle.dump(df, open(f, "wb"))
    return pickle.load(open(f, "rb"))

def sess(t):
    m = t.hour * 60 + t.minute; return t.weekday() < 5 and 870 <= m < 1260

def one(a):
    grp, kind, sym, macro_tf, ttf, style, var = a
    for k in ["SEC_TREND", "SEC_FILTER", "BIGCAP_MID", "ADAPT_TF", "TWIN"] + LESSON: setattr(engine, k, False)   # workers are reused: clear flags of the previous job
    for k, v in VARS[var].items(): setattr(engine, k, v)
    engine.LESSON_STYLES = {"scalp", "swing"}   # test the lesson rules on every market
    data, cur = {}, {}
    def fake(symbol, k, tf, n=300, retries=3):
        if (symbol, tf) not in data:
            d = get(k, symbol, tf)
            data[symbol, tf] = (d, d.index + pd.Timedelta(minutes=DUR[tf]))
        d, close = data[symbol, tf]
        j = close.searchsorted(cur["t"], side="right")
        return d.iloc[max(0, j - n):j]
    engine.candles = fake
    M = get(kind, sym, ttf); fine = M; st, out, until, day_n, lost = {}, [], None, {}, set()
    for t in M.index[300:]:
        if style == "scalp" and not sess(t): continue
        if until is not None and t <= until: continue
        d = t.strftime("%Y-%m-%d")
        if style == "scalp" and (day_n.get(d, 0) >= engine.MAX_SCALP_PER_DAY or (engine.STOP_AFTER_SCALP_LOSS and d in lost)): continue
        cur["t"] = t
        s = engine.find_entry(sym, kind, macro_tf, ttf, style, st)
        if not s: continue
        w = engine.twin_factor(sym, s["side"]) if engine.TWIN else 1.0
        if w == 0: continue
        st["used_zones"].append(s["zone"]["key"]); day_n[d] = day_n.get(d, 0) + 1
        L, risk = s["side"] == "long", abs(s["entry"] - s["stop"])
        res, px, until = "open", None, fine.index[-1]
        for ts, b in fine[fine.index >= t].iterrows():
            if style == "scalp" and not sess(ts): res, px, until = "session", b["open"], ts; break
            if (b["low"] <= s["stop"]) if L else (b["high"] >= s["stop"]): res, px, until = "stop", s["stop"], ts; break
            if (b["high"] >= s["target"]) if L else (b["low"] <= s["target"]): res, px, until = "target", s["target"], ts; break
            if engine.SHARED_EXIT and style == "scalp" and (b["close"] > s["entry"]) == L:
                cur["t"] = ts + pd.Timedelta(minutes=DUR[ttf])
                if engine.shared_hit(sym, s["side"], t, s["entry"]) is not None: res, px, until = "shared", b["close"], ts; break
        if px is None: px = fine["close"].iloc[-1]
        R = ((px - s["entry"]) * (1 if L else -1) - 2 * engine.FEES[kind] * s["entry"]) / risk * w
        if R < 0: lost.add(d)
        out.append((var, sym, str(t)[:16], s["side"], s.get("route", "ifvg"), s["rr"], res, w, round(float(R), 2)))
    return var, out

if __name__ == "__main__":
    grp = sys.argv[1]
    U = [u for u in engine.UNIVERSE if u[1] == {"futures": "future", "stocks": "stock", "crypto": "crypto"}[grp]]
    for u in U:
        for tf in {u[2], u[3], "5m"} if grp != "futures" else {u[2], u[3]}: get(u[1], u[0], tf)
    jobs = [(grp, u[1], u[0], u[2], u[3], u[4], v) for u in U for v in FOR[grp]]
    allr = {v: [] for v in FOR[grp]}
    with ProcessPoolExecutor(int(os.environ.get("BT_CPU", "6"))) as ex:
        for v, r in ex.map(one, jobs): allr[v] += r
    for v, r in allr.items():
        for x in r: print(x)
        R = [x[-1] for x in r]
        print("==", grp, v, "TRADES", len(R), "WINS", sum(x > 0 for x in R), "sumR", round(sum(R), 2))
    print("END")
