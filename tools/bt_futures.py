import sys, os, datetime as dt
import pandas as pd, yfinance as yf
sys.path.insert(0, "src")  # run from repo root. Var A = hold to stop/target, var B = flat at 21:00 UTC
import engine
def get(sym, tf, period):
    df = yf.download(sym, period=period, interval=tf, progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex): df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[["open","high","low","close","volume"]].dropna()
    df.index = pd.to_datetime(df.index, utc=True); return df
def sess(t):
    m = t.hour*60+t.minute; return t.weekday()<5 and 14*60+30 <= m < 21*60
out = {"A": [], "B": []}
for sym in ["NQ=F", "ES=F"]:
    H = get(sym, "1h", "730d"); M = get(sym, "5m", "60d")
    cur = {}
    def fake(symbol, kind, tf, n=300, retries=3):
        df = H if tf == "1h" else M
        return df[df.index < cur["t"]].tail(n)
    engine.candles = fake
    for var in "AB":
        open_until = None; ST = {}
        for t in M.index[300:]:
            if not sess(t): continue
            if open_until is not None and t <= open_until: continue
            cur["t"] = t
            s = engine.find_entry(sym, "future", "1h", "5m", "scalp", ST)
            if not s: continue
            ST.setdefault("used_zones", []).append(s["zone"]["key"])
            fut = M[M.index >= t]; res, exit_t, px = "open", fut.index[-1], None
            for ts, b in fut.iterrows():
                if var == "B" and not sess(ts) and ts > t:
                    res, exit_t, px = "session", ts, b["open"]; break
                L = s["side"] == "long"
                if (b["low"] <= s["stop"]) if L else (b["high"] >= s["stop"]): res, exit_t = "stop", ts; break
                if (b["high"] >= s["target"]) if L else (b["low"] <= s["target"]): res, exit_t = "target", ts; break
            open_until = exit_t
            risk = abs(s["entry"] - s["stop"])
            R = s["rr"] if res == "target" else (-1 if res == "stop" else ((px - s["entry"]) * (1 if s["side"]=="long" else -1) / risk if px else 0))
            out[var].append((sym, str(t)[:16], s["side"], round(s["entry"],2), round(s["stop"],2), round(s["target"],2), s["rr"], res, str(exit_t)[:16], round(float(R),2)))
for var in "AB":
    print("VAR", var)
    for r in out[var]: print(r)
    print("TRADES", len(out[var]), "wins", sum(r[7]=="target" for r in out[var]), "sumR", round(sum(r[-1] for r in out[var]),2))
