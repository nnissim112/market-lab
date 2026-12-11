import sys, json, time, urllib.request, datetime as dt
import pandas as pd
sys.path.insert(0, "src")
import engine, smc, data
# 11.12: timing timeframe is now an argument (default 15m = what engine.py runs live); before, bt.py tested 1h only
# 4.12: shorts were scored with the long rule (low <= stop), so every short counted as an instant stop

def cb_range(sym, gran, start, end):
    out = []; s = start
    step = dt.timedelta(seconds=gran * 300)
    while s < end:
        e = min(s + step, end)
        url = f"https://api.exchange.coinbase.com/products/{sym}/candles?granularity={gran}&start={s.isoformat()}&end={e.isoformat()}"
        rows = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bt"}), timeout=20).read())
        out += rows; s = e; time.sleep(0.25)
    df = pd.DataFrame(out, columns=["t", "low", "high", "open", "close", "volume"]).drop_duplicates("t")
    df["t"] = pd.to_datetime(df["t"], unit="s", utc=True)
    return df.sort_values("t").set_index("t")[["open", "high", "low", "close", "volume"]]

TTF = sys.argv[2] if len(sys.argv) > 2 else "15m"
GRAN = {"15m": 900, "1h": 3600}[TTF]
SYMS = sys.argv[3].split(",") if len(sys.argv) > 3 else ["BTC-USD", "ETH-USD", "SOL-USD"]
end = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
results = []
for sym in SYMS:
    D = cb_range(sym, 86400, end - dt.timedelta(days=700), end)
    H = cb_range(sym, GRAN, end - dt.timedelta(days=int(sys.argv[1]) if len(sys.argv)>1 else 200), end)
    cur = {}
    def fake(symbol, kind, tf, n=300, retries=3):
        t = cur["t"]
        df = D if tf == "1d" else H
        return df[df.index < t].tail(n)
    engine.candles = fake
    open_until = None; ST = {}
    for t in H.index[300:]:
        if open_until is not None and t <= open_until: continue
        cur["t"] = t
        s = engine.find_entry(sym, "crypto", "1d", TTF, "swing", ST)
        if s: ST.setdefault("used_zones",[]).append(s["zone"]["key"])
        if not s: continue
        fut = H[H.index >= t]
        res, exit_t = "open", fut.index[-1]
        L = s["side"] == "long"
        for ts, b in fut.iterrows():
            if (b["low"] <= s["stop"]) if L else (b["high"] >= s["stop"]): res, exit_t = "stop", ts; break
            if (b["high"] >= s["target"]) if L else (b["low"] <= s["target"]): res, exit_t = "target", ts; break
        open_until = exit_t
        R = s["rr"] if res == "target" else (-1 if res == "stop" else 0)
        results.append((sym, str(t)[:16], s["side"], s["trigger"], s["rr"], res, R))
        print(results[-1], flush=True)
print("TF", TTF, "TRADES", len(results), "WINS", sum(1 for r in results if r[-1] > 0), "sumR", round(sum(r[-1] for r in results), 2))
