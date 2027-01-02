"""2.1.2027: "Mikol model" for NQ / ES scalps, closer to the course than engine.find_entry (see the gap review).
Zones come from the Asia range (02:00-07:00 Israel), not from the 1h trend:
  Asia High / Mid / Low, and deviation levels beyond it: Low - k*R and High + k*R (R = range height).
  Inside the range: no entries.
Entry (long; short is the mirror), on 2m candles built from 1m:
  1. throw: price reaches a deviation level (low <= level + tol) in a trading session
  2. the drop left a bearish FVG (2m); price closes back above it (IFVG)
  3. retest from above: 2+ closes above max(FVG top, level + tol), then a candle whose low touches that line and
     closes green above it -> enter at its close
  stop = lowest low of the throw - 2 ticks (set once, never widened); skip if the stop is over the cap
  (Mikol: the indication may be at most 50 points on NQ, 15 on ES).
  target = braking points above: the shallower deviation levels, Asia Low, Mid, High. First one at >= 2R.
  first target (for the trailing stop) = nearest braking point at >= 1R, below the target.
  the level is spent for the day once price reaches the next deeper level before the entry ("the zone is over").
  twin: the other index must have been at / beyond its own Asia edge in the same minutes (Mikol: both at a braking point).
Exits on 1m: stop, target, or flat at 22:50 Israel (TPT closes about 23:50; the bot is flat at the NY close).
A candle is used only after it closed. Parameters are fixed before the run; variants are run side by side.

python tools/bt_asia.py <data dir with NQ_1m.csv.gz, ES_1m.csv.gz> <out prefix> [years]
"""
import sys, os, csv, itertools
import numpy as np, pandas as pd
from concurrent.futures import ProcessPoolExecutor

IL = "Asia/Jerusalem"
TICK = 0.25
TOL = {"NQ=F": 6.0, "ES=F": 2.0}          # points: "slightly beyond the line" (AMBIGUOUS in the course)
CAP = {"NQ=F": 50.0, "ES=F": 15.0}        # max stop in points
FEE = 0.0001                              # same % fee as engine.FEES["future"], so bt_report can remove it again
TWIN = {"NQ=F": "ES=F", "ES=F": "NQ=F"}
NAME = {"NQ=F": "NQ", "ES=F": "ES"}
VARIANTS = {   # name: (deviation multiples k, sessions in Israel time, twin required, FVG at the line required)
    "A_dev1-2-2.5": ((1.0, 2.0, 2.5), ((9, 0, 12, 0), (14, 0, 22, 45)), True, False),
    "B_dev0.5-1-1.5": ((0.5, 1.0, 1.5), ((9, 0, 12, 0), (14, 0, 22, 45)), True, False),
    "C_A_no_twin": ((1.0, 2.0, 2.5), ((9, 0, 12, 0), (14, 0, 22, 45)), False, False),
    "D_A_ny_only": ((1.0, 2.0, 2.5), ((16, 30, 22, 45),), True, False),
    "E_A_zone_fvg": ((1.0, 2.0, 2.5), ((9, 0, 12, 0), (14, 0, 22, 45)), True, True),
}
DATA = {}


def load(d):
    if DATA:
        return
    for s, n in NAME.items():
        df = pd.read_csv(os.path.join(d, f"{n}_1m.csv.gz"))
        df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("t"), unit="s", utc=True)).tz_convert(IL)
        DATA[s] = df[~df.index.duplicated()].sort_index()


def fvgs(h, l):
    """3-candle gaps on arrays: list of (i, side, bottom, top), i = middle candle."""
    out = []
    for i in range(1, len(h) - 1):
        if l[i + 1] > h[i - 1]:
            out.append((i, "bull", h[i - 1], l[i + 1]))
        elif h[i + 1] < l[i - 1]:
            out.append((i, "bear", h[i + 1], l[i - 1]))
    return out


def in_sess(ts, sess):
    m = ts.hour * 60 + ts.minute
    return any(a * 60 + b <= m < c * 60 + d for a, b, c, d in sess)


def asia(df):
    a = df[(df.index.hour >= 2) & (df.index.hour < 7)]
    if len(a) < 200:
        return None
    H, L = float(a["high"].max()), float(a["low"].min())
    return (H, L, (H + L) / 2, H - L) if H > L else None


def walk(m1, side, entry, stop, target, t1, flat, trail, k=2):
    """1m exit walk, same logic as engine.walk_exit (stop before target in one candle; trail only after t1)."""
    L = side == "long"
    st, armed = stop, False
    hi, lo, op, idx = m1["high"].values, m1["low"].values, m1["open"].values, m1.index
    for j in range(len(m1)):
        if idx[j] >= flat:
            return float(op[j]), "session_close", idx[j]
        if (lo[j] <= st) if L else (hi[j] >= st):
            return st, ("trail_stop" if st != stop else "stop"), idx[j]
        if (hi[j] >= target) if L else (lo[j] <= target):
            return target, "target", idx[j]
        if trail and t1 is not None and not armed and ((hi[j] >= t1) if L else (lo[j] <= t1)):
            armed = True
            for c in range(j - k, k - 1, -1):
                if L and lo[c] == lo[c - k:c + k + 1].min():
                    st = max(st, lo[c] - TICK); break
                if not L and hi[c] == hi[c - k:c + k + 1].max():
                    st = min(st, hi[c] + TICK); break
        elif armed and j >= 2 * k:
            c = j - k
            if L and lo[c] == lo[c - k:c + k + 1].min():
                st = max(st, lo[c] - TICK)
            elif not L and hi[c] == hi[c - k:c + k + 1].max():
                st = min(st, hi[c] + TICK)
    return float(m1["close"].iloc[-1]), "data_end", idx[-1]


def day_signals(sym, day, var):
    ks, sess, need_twin, need_fvg = VARIANTS[var]
    own, tw = DATA[sym], DATA[TWIN[sym]]
    d0 = pd.Timestamp(day, tz=IL)
    d1 = d0 + pd.Timedelta(days=1)
    o = own.iloc[own.index.searchsorted(d0):own.index.searchsorted(d1)]
    t = tw.iloc[tw.index.searchsorted(d0):tw.index.searchsorted(d1)]
    ra, rt = asia(o), asia(t)
    if ra is None or rt is None:
        return []
    H, L, M, R = ra
    tol, cap = TOL[sym], CAP[sym]
    after = o[o.index >= d0 + pd.Timedelta(hours=7)]
    if len(after) < 60:
        return []
    m2 = after.resample("2min", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    m5 = after.resample("5min", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    flat = d0 + pd.Timedelta(hours=22, minutes=50)
    out, used = [], set()
    for side in ("long", "short"):
        g = 1 if side == "long" else -1
        # mirror shorts: work on -price so "long" code serves both (Invert Scale, like engine.flip)
        if g == 1:
            hh, ll, cc, oo = m2["high"].values, m2["low"].values, m2["close"].values, m2["open"].values
            h5, l5 = m5["high"].values, m5["low"].values
            lv = [L - k * R for k in ks]                    # deviation levels, shallow to deep
            ladder = sorted([L, M, H] + lv)                 # braking points
            edge, tw_edge = L, rt[1]
        else:
            hh, ll, cc, oo = -m2["low"].values, -m2["high"].values, -m2["close"].values, -m2["open"].values
            h5, l5 = -m5["low"].values, -m5["high"].values
            lv = [-(H + k * R) for k in ks]
            ladder = sorted([-H, -M, -L] + lv)
            edge, tw_edge = -H, -rt[0]
        idx = m2.index
        for n, lvl in enumerate(lv):
            deeper = lv[n + 1] if n + 1 < len(lv) else None
            touch = [i for i in range(len(m2)) if ll[i] <= lvl + tol and in_sess(idx[i], sess)]
            if not touch:
                continue
            i0 = touch[0]
            if deeper is not None and ll[:i0].min(initial=np.inf) <= deeper:
                continue                                    # price was already deeper: this zone is over
            if need_fvg:
                j5 = m5.index.searchsorted(idx[i0], side="right")
                zs = fvgs(h5[max(0, j5 - 13):j5], l5[max(0, j5 - 13):j5])
                if not any(b - tol <= lvl <= tp + tol for _, _, b, tp in zs):
                    continue
            entered = False
            low_i = i0
            for i in range(i0 + 1, min(len(m2), i0 + 60)):  # up to 2 hours after the throw
                if ll[i] < ll[low_i]:
                    low_i = i
                if deeper is not None and ll[i] <= deeper:
                    break                                   # reached the next zone before an entry
                drop = [f for f in fvgs(hh[max(0, low_i - 15):low_i + 1], ll[max(0, low_i - 15):low_i + 1]) if f[1] == "bear"]
                if not drop:
                    continue
                f = drop[-1]
                line = max(f[3], lvl + tol)
                closes = cc[low_i + 1:i]
                if (closes > line).sum() >= 2 and ll[i] <= line < cc[i] and cc[i] > oo[i] and in_sess(idx[i], sess):
                    entry, stop = float(cc[i]), float(ll[low_i]) - TICK
                    risk = entry - stop
                    if risk <= 0 or risk > cap or entry > edge:           # an entry back inside the Asia range is not allowed
                        break
                    ups = [p for p in ladder if p > entry]
                    target = next((p for p in ups if p - entry >= 2 * risk), None)
                    if target is None:
                        break
                    t1 = next((p for p in ups if risk <= p - entry < target - entry), None)
                    et = idx[i] + pd.Timedelta(minutes=2)          # the entry candle has closed
                    # twin: at / beyond its own Asia edge in the window of this throw
                    tseg = t[(t.index >= idx[i0] - pd.Timedelta(minutes=10)) & (t.index < et)]
                    if tseg.empty:
                        break
                    tw_ext = float(tseg["low"].min()) if g == 1 else -float(tseg["high"].max())
                    twin_ok = tw_ext <= tw_edge + TOL[TWIN[sym]]
                    if need_twin and not twin_ok:
                        break
                    own_broke = ll[low_i] < edge
                    smt = bool(own_broke != (tw_ext < tw_edge))
                    m1 = o[o.index >= et]
                    rs = {}
                    for tr in (False, True):
                        px, why, ts = walk(m1 if g == 1 else m1.assign(high=-m1["low"], low=-m1["high"], open=-m1["open"], close=-m1["close"]),
                                           "long", entry, stop, target, t1, flat, tr)
                        R = ((px - entry) - 2 * FEE * abs(entry)) / risk
                        rs[tr] = (round(float(R), 3), why, ts)
                    out.append(dict(symbol=sym, time=str(et.tz_convert("UTC")), day=str(day), side=side, level=n,
                                    entry=round(g * entry, 2), stop=round(g * stop, 2), target=round(g * target, 2),
                                    t1=None if t1 is None else round(g * t1, 2), rr=round((target - entry) / risk, 2),
                                    trigger=1, twin=1.0 if twin_ok else 0.0, smt=smt, lesson=True, stop_pts=round(risk, 2),
                                    R=rs[False][0], exit=rs[False][1], exit_time=str(rs[False][2].tz_convert("UTC")),
                                    R_trail=rs[True][0], exit_trail=rs[True][1], exit_time_trail=str(rs[True][2].tz_convert("UTC"))))
                    entered = True
                    break
            if entered:
                break                                       # one trade per side per day from this model
    return out


def job(a):
    d, sym, var, year = a
    load(d)
    days = sorted({x.date() for x in DATA[sym].index if x.year == year and x.weekday() < 5})
    rows = []
    for day in days:
        if (day.month, day.day) >= (12, 24) or (day.month, day.day) <= (1, 2):
            continue
        try:
            rows += day_signals(sym, day, var)
        except Exception as e:
            print("err", sym, day, e, flush=True)
    print("done", var, sym, year, len(rows), flush=True)
    return var, rows


if __name__ == "__main__":
    d, prefix = sys.argv[1], sys.argv[2]
    years = [int(y) for y in sys.argv[3].split(",")] if len(sys.argv) > 3 else [2023, 2024, 2025, 2026]
    jobs = [(d, s, v, y) for v in VARIANTS for s in NAME for y in years]
    res = {v: [] for v in VARIANTS}
    with ProcessPoolExecutor(int(os.environ.get("BT_CPU", os.cpu_count() or 2))) as ex:
        for v, r in ex.map(job, jobs):
            res[v] += r
    for v, rows in res.items():
        rows.sort(key=lambda x: x["time"])
        with open(f"{prefix}_{v}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["symbol"])
            w.writeheader(); w.writerows(rows)
        print("VARIANT", v, len(rows))
    print("END")
