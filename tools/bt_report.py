"""2.1.2027: read the signals of tools/bt_big.py and answer three questions.
1. Trailing the stop after the first target (grill 1): R with and without, on the trades the daily rules allow.
2. SMT (grill 2, measuring only): do signals with SMT do better than those without?
3. TPT: how often would a 50K Test account pass with this sequence of trades, at several risk sizes?

python tools/bt_report.py signals.csv [more.csv ...]
TPT 50K Test (checked 2.1.2027 on TPT's help pages and 3 guides; re-check before buying):
profit target 3,000$; end-of-day trailing drawdown 2,000$ that stops trailing at the starting balance;
no daily loss limit on the Classic Test; best day < 50% of the profit (consistency); at least 5 trading days;
flat before the close, no overnight; up to 60 micros. MNQ = 2$ a point, MES = 5$ a point."""
import sys, math
import pandas as pd

PT = {"NQ=F": 2.0, "ES=F": 5.0}          # micro contract, $ per index point
COST = {"NQ=F": 1.5, "ES=F": 2.0}        # $ per micro round trip: commission + 1 tick slippage each side (APPROX)
MAXT = pd.Timestamp.max.tz_localize("UTC")
FEE = 0.0001                             # engine.FEES["future"], already inside R


def daily_rules(df, col, max_per_day=2, stop_after_win=True):
    """What the live bot does with them: 2 scalps a day over NQ and ES together, none after a win that day."""
    keep, n, won = [], {}, {}
    for i, r in df.iterrows():
        d = r["day"]
        if n.get(d, 0) >= max_per_day or (stop_after_win and won.get(d, MAXT) <= r["time"]):
            continue
        keep.append(i); n[d] = n.get(d, 0) + 1
        if r[col] > 0:
            won[d] = min(won.get(d, MAXT), pd.Timestamp(r["exit_time" if col == "R" else "exit_time_trail"]).tz_convert("UTC"))
    return df.loc[keep]


def stats(R):
    R = pd.Series(R, dtype=float)
    if R.empty:
        return "0 trades"
    se = R.std(ddof=1) / math.sqrt(len(R)) if len(R) > 1 else float("nan")
    gw, gl = R[R > 0].sum(), -R[R < 0].sum()
    return (f"{len(R)} trades, win {100 * (R > 0).mean():.0f}%, sum {R.sum():+.1f}R, avg {R.mean():+.3f}R "
            f"(+-{1.96 * se:.3f}), PF {gw / gl if gl else float('inf'):.2f}")


def dollars(r, col, risk_usd):
    """Micros for risk_usd at this stop; P&L in $ from points (the engine's % fee is replaced by real micro costs)."""
    n = int(risk_usd // (r["stop_pts"] * PT[r["symbol"]]))
    if n < 1:
        return None, 0
    n = min(n, 60)
    gross_R = r[col] + 2 * FEE * r["entry"] / r["stop_pts"]
    return gross_R * r["stop_pts"] * PT[r["symbol"]] * n - COST[r["symbol"]] * n, n


def tpt(trades, col, risk_usd, day_cap=None, target=3000.0, dd=2000.0, min_days=5, start=50000.0):
    """Start a new Test on every trading day of the sample; follow it until pass / fail / end of data."""
    rows = []
    for _, r in trades.iterrows():
        pnl, n = dollars(r, col, risk_usd)
        if pnl is not None:
            rows.append((r["day"], pnl))
    if not rows:
        return "no trade fits this risk"
    t = pd.DataFrame(rows, columns=["day", "pnl"]).groupby("day")["pnl"].sum()
    if day_cap:
        t = t.clip(lower=-day_cap)
    days = list(t.index)
    out = {"pass": 0, "fail": 0, "open": 0}; took = []
    for s in range(len(days)):
        bal, peak, best, nd = start, start, 0.0, 0
        res = "open"
        for k, d in enumerate(days[s:]):
            p = float(t[d]); bal += p; nd += 1; best = max(best, p)
            floor = min(start, peak - dd)
            if bal <= floor:
                res = "fail"; break
            peak = max(peak, bal)
            prof = bal - start
            if prof >= target and nd >= min_days and best < 0.5 * prof:
                res = "pass"; took.append(nd); break
        out[res] += 1
    tot = sum(out.values())
    med = sorted(took)[len(took) // 2] if took else None
    return (f"risk {risk_usd:.0f}$/trade: pass {100 * out['pass'] / tot:.0f}%, fail {100 * out['fail'] / tot:.0f}%, "
            f"unfinished {100 * out['open'] / tot:.0f}% of {tot} starts; median {med} trading days to pass")


if __name__ == "__main__":
    df = pd.concat([pd.read_csv(f) for f in sys.argv[1:]]).sort_values("time")
    df["time"] = pd.to_datetime(df["time"], utc=True)
    print("SIGNALS", len(df), "from", df["day"].min(), "to", df["day"].max())
    for col, name in (("R", "stop fixed"), ("R_trail", "stop trails after first target")):
        print(f"\n== {name}: all signals:", stats(df[col]))
        d = daily_rules(df, col)
        print(f"   with the daily rules (2/day, stop after a win):", stats(d[col]))
        for y, g in d.groupby(d["time"].dt.year):
            print(f"   {y}: {stats(g[col])}")
    print("\n== trail vs fixed, same trades:", "no first target on", int(df["t1"].isna().sum()), "signals;",
          "changed", int((df["R"] != df["R_trail"]).sum()), ", diff sum", round(float((df["R_trail"] - df["R"]).sum()), 2), "R")
    print("\n== SMT (only measured, never a trigger)")
    for k, g in df.groupby(df["smt"].astype(str)):
        print(f"   smt={k}: {stats(g['R'])}")
    d = daily_rules(df, "R_trail")
    print("\n== TPT 50K Test (trail on, daily rules): target 3,000$, drawdown 2,000$")
    for risk in (60, 120, 200, 300, 400):
        print("  ", tpt(d, "R_trail", risk))
    print("\n== TPT 25K Test, the account in Mikol's lesson: target 1,500$, drawdown 1,000$")
    for risk in (60, 120, 200):
        print("  ", tpt(d, "R_trail", risk, target=1500.0, dd=1000.0, start=25000.0))
    print("END")
