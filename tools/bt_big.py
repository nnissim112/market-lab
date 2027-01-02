"""2.1.2027: a big sample for the scalp rules. 5 years of 1-minute Dukascopy candles (Nasdaq-100 / S&P 500 CFDs,
free, downloaded by backtests/duka_dl.py) instead of 60 days of Yahoo 5m.
Same engine code as the live bot (find_entry, twin_factor, smt, walk_exit); a candle is visible only after it closed.
Every signal is kept (no daily caps here), with its exit both without and with the stop trailing (TRAIL),
and its SMT tag. tools/bt_report.py applies the daily rules, the TPT account rules and the SMT comparison.

python tools/bt_big.py <data dir> <out.csv> [rules=lesson|old] [year]      (run from the repo root)
"""
import sys, os, csv, gzip, datetime as dt
from concurrent.futures import ProcessPoolExecutor
import numpy as np, pandas as pd
sys.path.insert(0, "src")
import engine

DUR = {"5m": 5, "1h": 60}
SYMS = {"NQ=F": "NQ", "ES=F": "ES"}
DATA = {}


def load(data_dir, name):
    df = pd.read_csv(os.path.join(data_dir, f"{name}_1m.csv.gz"))
    df.index = pd.to_datetime(df.pop("t"), unit="s", utc=True)
    df = df[~df.index.duplicated()].sort_index()
    out = {}
    for tf, rule in (("5m", "5min"), ("1h", "1h")):
        r = df.resample(rule, label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        out[tf] = (r, (r.index + pd.Timedelta(minutes=DUR[tf])).values)
    return out


def sess(t):
    m = t.hour * 60 + t.minute
    return t.weekday() < 5 and 870 <= m < 1260 and not ((t.month, t.day) >= (12, 24) or (t.month, t.day) <= (1, 2))


def job(a):
    data_dir, sym, rules, year = a
    if not DATA:
        for s, n in SYMS.items():
            DATA[s] = load(data_dir, n)
    cur = {}

    def fake(symbol, kind, tf, n=300, retries=3):
        d, close = DATA[symbol][tf]
        j = close.searchsorted(np.datetime64(cur["t"].tz_convert(None)), side="right")
        return d.iloc[max(0, j - n):j]
    engine.candles = fake
    engine.RULES_ON = rules == "lesson"
    engine.LESSON_STYLES = {"scalp"}
    fine, _ = DATA[sym]["5m"]
    times = fine.index[(fine.index.year == year)] + pd.Timedelta(minutes=5)      # decide at each candle close
    st, rows, until = {"used_zones": []}, [], None
    for t in times:
        if not sess(t) or (until is not None and t <= until):
            continue
        cur["t"] = t
        try:
            s = engine.find_entry(sym, "future", "1h", "5m", "scalp", st)
        except Exception as e:
            print("err", sym, t, e, flush=True); continue
        if not s:
            continue
        w = engine.twin_factor(sym, s["side"]) if engine.TWIN else 1.0
        if w == 0:
            continue
        sm = engine.smt(sym, s["side"])
        st["used_zones"].append(s["zone"]["key"])
        flat_at = engine.session_end(t)
        cur["t"] = flat_at
        both = engine.shared_hit(sym, s["side"], t, s["entry"]) if engine.SHARED_EXIT and engine.RULES_ON else None
        after = fine[(fine.index >= t) & (fine.index < flat_at + pd.Timedelta(minutes=5))]
        res = {}
        for tr in (False, True):
            engine.TRAIL = tr
            px, why, ts = engine.walk_exit(s, after, flat_at, both)
            if px is None:
                px, why, ts = float(after["close"].iloc[-1]), "data_end", after.index[-1]
            risk = abs(s["entry"] - s["stop"])
            R = ((px - s["entry"]) * (1 if s["side"] == "long" else -1) - 2 * engine.FEES["future"] * s["entry"]) / risk
            res[tr] = (round(float(R), 3), why, ts)
        until = max(res[False][2], res[True][2])
        rows.append(dict(symbol=sym, time=str(t), day=str(t.date()), side=s["side"], entry=round(s["entry"], 2),
                         stop=round(s["stop"], 2), target=round(s["target"], 2), t1=None if s.get("t1") is None else round(s["t1"], 2),
                         rr=s["rr"], trigger=s["trigger"], twin=w, smt=sm, lesson=s.get("lesson"),
                         stop_pts=round(abs(s["entry"] - s["stop"]), 2),
                         R=res[False][0], exit=res[False][1], exit_time=str(res[False][2]),
                         R_trail=res[True][0], exit_trail=res[True][1], exit_time_trail=str(res[True][2])))
    print("done", sym, year, rules, len(rows), flush=True)
    return rows


if __name__ == "__main__":
    data_dir, out = sys.argv[1], sys.argv[2]
    rules = sys.argv[3] if len(sys.argv) > 3 else "lesson"
    years = [int(sys.argv[4])] if len(sys.argv) > 4 else list(range(2023, 2027))
    jobs = [(data_dir, s, rules, y) for s in SYMS for y in years]
    allrows = []
    with ProcessPoolExecutor(int(os.environ.get("BT_CPU", os.cpu_count() or 2))) as ex:
        for r in ex.map(job, jobs):
            allrows += r
    allrows.sort(key=lambda x: x["time"])
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(allrows[0].keys()) if allrows else ["symbol"])
        w.writeheader(); w.writerows(allrows)
    print("END", len(allrows))
