"""Demo trading engine: 3 virtual accounts (risk 0.5% / 0.75% / 1% of equity, per מיקול),
entries only by the course rules, every trade journaled with the reason and a lesson."""
import json, os, time, datetime as dt
import pandas as pd
from data import candles
import smc

ROOT = os.environ.get("JOURNAL_DIR", "journal")
ACCOUNTS = {"A_0.5%": 0.005, "B_0.75%": 0.0075, "C_1%": 0.01}
START_EQUITY = 5000.0
MIN_RR = 2.0
FEES = {"crypto": 0.00055, "stock": 0.0002, "future": 0.0001}   # per side, APPROX
MAX_LEV = {"crypto": 10, "stock": 1, "future": 20}
MAX_SCALP_PER_DAY = 2   # 30.12: 1-2 scalps per NY day, NQ and ES together (6.12 it was 2 per contract)
MAX_DAILY_RISK_USD = 120.0   # 30.12: all scalps of one NY day together may risk up to $120 per account
STOP_AFTER_SCALP_LOSS = False  # 31.12: a second scalp is allowed after a loss, inside what is left of the $120 (30.12 it stopped the day)
MIN_STOP_ATR = float(os.environ.get("MIN_STOP_ATR", "0"))   # 25.12: OFF. Option: scalp stop >= N x ATR(14) of the 1h chart. Backtest NQ+ES 60d: flat-at-close -2.17R -> -2.01R, hold -0.62R -> -0.93R, same 7 trades = no evidence
# 30.12 lesson options, tested one at a time by tools/bt_lesson.py (60 days futures / stocks, 200 days crypto, R after fees).
# Tiny samples: ON means "worth practising in the demo", not "proven".
# futures: base 6 trades -2.27R | SEC_TREND 8, -2.01R | SEC_FILTER 5, -1.50R | TWIN 5, -0.69R (all at half risk)
# stocks:  base 7 trades +3.99R | SEC_TREND 8, +2.98R | SEC_FILTER 5, -1.31R | BIGCAP_MID 15, +18.12R | ADAPT_TF 7, +4.09R
# crypto:  base 2 trades -2.11R | SEC_TREND 5, -5.21R | SEC_FILTER 2, -2.11R | ADAPT_TF 2, -2.11R
SEC_TREND = os.environ.get("SEC_TREND", "0") == "1"   # second way in: wait for a secondary trend out of the zone, enter on its correction
SEC_FILTER = os.environ.get("SEC_FILTER", "0") == "1" # IFVG entries only when a secondary trend already left the zone
BIGCAP_MID = os.environ.get("BIGCAP_MID", "1") == "1" # mega caps may turn at 0.5 + FVG, not only at 0.705
ADAPT_TF = os.environ.get("ADAPT_TF", "0") == "1"     # fewer than 5 candles in the zone -> one timeframe lower (never 1 minute)
TWIN = os.environ.get("TWIN", "1") == "1"             # NQ/ES confirm each other: both in zone = full risk, twin near a braking point = half, else no trade
# Written summary of the 30.12 lesson (31.12). ON for scalps: they are the course's own index rules. Whatever they block is
# followed "as if" under the old rules, so the journal shows whether they help. Tiny samples (60 days, R after fees):
# futures: before 5 trades -0.69R | RETEST_ABOVE 4, -0.57R | ZONE_OVER 5, -0.69R | ASIA_OUT 5, -0.69R | LATE 3, -0.83R
#          SHARED_EXIT 6, -0.24R | TWIN_EDGE 5, -1.07R | all together 1, +0.11R
# stocks:  before 16 trades +18.13R | RETEST_ABOVE 17, +1.42R | ZONE_OVER 12, +15.42R -> not used for swing, only tagged ("lesson")
LESSON_STYLES = {"scalp"}
RULES_ON = True      # switched off for a moment to find the "as if" trade of the old rules
RETEST_ABOVE = os.environ.get("RETEST_ABOVE", "1") == "1"   # retest from the far side of the WHOLE zone, after 2+ closes there, on a candle in our direction
ZONE_OVER = os.environ.get("ZONE_OVER", "1") == "1"         # price already reached the next zone -> the previous zone is finished
ASIA_OUT = os.environ.get("ASIA_OUT", "1") == "1"           # scalp only after price left the Asia range (02:00-07:00 Israel), never inside it
LATE = os.environ.get("LATE", "1") == "1"                   # both indices already reached a range point since the zone -> too late to join
SHARED_EXIT = os.environ.get("SHARED_EXIT", "1") == "1"     # both indices at a range point while the scalp is in profit -> take the profit
TWIN_EDGE = os.environ.get("TWIN_EDGE", "1") == "1"         # edge of the twin's Asia range counts as a braking point too
# 2.1.2027 (grill, ניסים: yes): lesson 30.12 - the stop is set before the entry and never widened; it moves only after
# the FIRST target (a braking point), to just under the last correction, and keeps following the corrections.
# Backtest 2.1.2027, 1-minute HistData NQ/ES 2023-11.2026, realistic micro costs: live rules 44 trades -0.287R -> -0.274R
# with TRAIL; Mikol Asia model 795 trades -0.075R -> -0.088R; NY-only 543 trades -0.025R -> -0.080R. No gain -> OFF.
TRAIL = os.environ.get("TRAIL", "0") == "1"
BIGCAPS = {"NVDA", "AAPL", "MSFT", "AMZN", "META", "GOOGL", "TSLA"}
TWINS = {"NQ=F": "ES=F", "ES=F": "NQ=F"}
UNIVERSE = [
    # symbol, kind, macro tf, timing tf, style
    ("BTC-USD", "crypto", "1d", "15m", "swing"),
    ("ETH-USD", "crypto", "1d", "15m", "swing"),
    ("SOL-USD", "crypto", "1d", "15m", "swing"),
    ("NQ=F", "future", "1h", "5m", "scalp"),
    ("ES=F", "future", "1h", "5m", "scalp"),
] + [(s, "stock", "1d", "15m", "swing") for s in
     ["NVDA", "TSLA", "AAPL", "MSFT", "AMZN", "META", "AMD", "GOOGL",   # US most traded
      "TEVA", "NICE", "CHKP", "WIX", "ESLT", "MBLY"]]                   # Israeli, US-listed

def now():
    return dt.datetime.now(dt.timezone.utc)

def ny_session(t=None):
    """NY cash session 14:30-21:00 UTC, Mon-Fri (winter; summer is 13:30-20:00, close enough for futures)."""
    t = t or now()
    m = t.hour * 60 + t.minute
    return t.weekday() < 5 and 14 * 60 + 30 <= m < 21 * 60


def scalp_pause(t=None):
    """26.12: no scalps in the holiday weeks (24.12 to 2.1), when the exchange is closed, or on a short day. Swing goes on."""
    d = (t or now()).date()
    if (d.month, d.day) >= (12, 24) or (d.month, d.day) <= (1, 2):
        return True
    try:
        import pandas_market_calendars as mcal
        day = mcal.get_calendar("NYSE").schedule(start_date=d, end_date=d)
        return day.empty or (day["market_close"].iloc[0] - day["market_open"].iloc[0]) < pd.Timedelta(hours=6, minutes=30)
    except Exception as e:
        print("calendar error", e)
        return False


def stocks_open(t=None):
    """30.12: runs are now around the clock, so stocks may be entered only while the exchange is really open
    (at night the last price is stale and nobody could have bought at it)."""
    t = pd.Timestamp(t or now())
    try:
        import pandas_market_calendars as mcal
        day = mcal.get_calendar("NYSE").schedule(start_date=t.date(), end_date=t.date())
        return not day.empty and bool(day["market_open"].iloc[0] <= t < day["market_close"].iloc[0])
    except Exception as e:
        print("calendar error", e)
        return ny_session(t)


def auto_plan(t=None):
    """30.12: GitHub starts scheduled runs hours late, so many triggers fire and each decides on arrival.
    Returns (seconds to wait, minutes to run)."""
    t = t or now()
    start, end = t.replace(hour=14, minute=30, second=0), t.replace(hour=21, minute=0, second=0)
    if t.weekday() >= 5 or t >= end or scalp_pause(t):
        return 0, 1                                    # one quick swing check
    wait = max(0, (start - t).total_seconds())
    if wait > 3600:
        return 0, 1
    return int(wait), max(1, int(min(345 - wait / 60, (end - max(t, start)).total_seconds() / 60)))


def session_end(t):
    """End of the NY session (21:00 UTC) on the day the scalp was opened."""
    e = t.normalize() + pd.Timedelta(hours=21)
    return e if t < e else e + pd.Timedelta(days=1)


def scalp_block(st, t=None):
    """30.12 discipline: 1-2 scalps a day over NQ and ES together, and done for the day after a win (31.12: a loss no longer ends the day).
    Returns the reason, or None. A blocked signal is still followed as an "as if" trade, with no money."""
    day = (t or now()).strftime("%Y-%m-%d")
    if sum(st.get("scalp_entries", {}).get(day, {}).values()) >= MAX_SCALP_PER_DAY:
        return "daily trade limit"
    if STOP_AFTER_SCALP_LOSS and st.get("scalp_lost", {}).get(day):
        return "already lost today"
    if st.get("scalp_won", {}).get(day):
        return "already won today"
    return None


def load():
    p = f"{ROOT}/state.json"
    if os.path.exists(p):
        return json.load(open(p))
    return {"accounts": {k: {"equity": START_EQUITY, "open": {}} for k in ACCOUNTS},
            "watch": {}, "trades": []}

def save(st):
    os.makedirs(ROOT, exist_ok=True)
    json.dump(st, open(f"{ROOT}/state.json", "w"), indent=1, default=str)

def quality(z, trigger):
    """Risk inside the account's band varies with the trade (ניסים, Q9): full-burn trigger 1
    with liquidity = full risk; weaker setups take less (מיקול: trigger 2 = reduced risk)."""
    q = 1.0 if trigger == 1 else 0.6
    if not (z.get("liquidity_above") or z.get("liquidity_below")):
        q -= 0.2
    return max(q, 0.5)

def atr(df, n=14):
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return float(tr.tail(n).mean())


def min_stop(style, macro, entry, stop, side):
    """25.12: a structural stop that is too tight only inflates the size; scalps get at least MIN_STOP_ATR x ATR.
    Risk in $ stays the same (size() shrinks the position); the target must still give >= 1:2 from the wider stop."""
    if style != "scalp" or MIN_STOP_ATR <= 0:
        return stop
    a = atr(macro) * MIN_STOP_ATR
    return min(stop, entry - a) if side == "long" else max(stop, entry + a)


def size(equity, risk_pct, entry, stop, kind):
    """מחשבון המינוף: position = risk$ / stop%; leverage = position / cost (smallest possible)."""
    risk_usd = equity * risk_pct
    stop_pct = abs(entry - stop) / entry
    position = risk_usd / stop_pct
    lev = max(1.0, position / equity)
    if lev > MAX_LEV[kind]:                      # need too much leverage -> cut the risk
        position = equity * MAX_LEV[kind]
        risk_usd = position * stop_pct
        lev = MAX_LEV[kind]
    return position, risk_usd, round(lev, 2), stop_pct

def flip(df):
    """Mirror the chart (Invert Scale), so short rules reuse the long code."""
    out = -df[["open", "high", "low", "close"]]
    return out.rename(columns={"high": "low", "low": "high"})


def secondary_trend(low_tf, z):
    """Secondary trend out of an interest zone (long view): the low made inside the zone, then a rise that
    breaks the last lower high before it. Returns (low, high, low_i, high_i) or None. APPROX."""
    lo_z, hi_z = (z["bottom"], z["top"]) if z["dir"] == "long" else (-z["top"], -z["bottom"])
    df = low_tf if z["dir"] == "long" else flip(low_tf)
    lows = df["low"].values; highs = df["high"].values
    touched = [i for i in range(len(df)) if lows[i] <= (lo_z + hi_z) / 2]
    if not touched:
        return None
    low_i = touched[0] + int(lows[touched[0]:].argmin())
    if len(df) - low_i < 6:
        return None
    hi_i = low_i + int(highs[low_i:].argmax())
    before = [i for i in smc.swings(df)[1] if i < low_i]
    if hi_i - low_i < 3 or not before or highs[hi_i] <= highs[before[-1]]:
        return None
    return float(lows[low_i]), float(highs[hi_i]), low_i, hi_i


def secondary_entry(sym, kind, style, macro, tr, low_tf, zones, used, r):
    """Lesson 30.12: price left the zone and made a secondary trend. Enter on its correction, 0.5 or deeper,
    where it meets an FVG of that rise. Stop below the secondary trend's low, target >= 1:2."""
    for z in zones:
        if not z.get("key"):      # no key = the zone was already used
            continue
        t = secondary_trend(low_tf, z)
        if not t:
            continue
        lo, hi, low_i, hi_i = t
        long = z["dir"] == "long"
        df = low_tf if long else flip(low_tf)
        last = df.iloc[-1]
        if hi_i >= len(df) - 1 or last["close"] <= lo:
            continue
        mid = (lo + hi) / 2
        gaps = [f for f in smc.fvgs(df.iloc[low_i:hi_i + 1]) if f["side"] == "bull" and f["bottom"] <= mid]
        if last["low"] > mid or not any(last["low"] <= f["top"] and last["close"] > f["bottom"] for f in gaps):
            continue
        entry, stop = float(last["close"]), lo - abs(lo) * 0.001
        if entry < (z["bottom"] if long else -z["top"]):
            continue
        m = macro if long else flip(macro)
        need = MIN_RR * (entry - stop)
        tops = sorted(m["high"].iloc[i] for i in smc.swings(m)[1] if m["high"].iloc[i] - entry >= need)
        end = tr.end if long else -tr.end
        target = tops[0] if tops else (end if end - entry >= need else None)
        if target is None:
            continue
        g = 1 if long else -1
        return dict(symbol=sym, kind=kind, style=style, side=z["dir"], entry=g * entry, stop=g * stop,
                    target=g * float(target), trigger=1, route="secondary", zone=z, trend=tr.__dict__,
                    retrace=round(r, 3), rr=round((target - entry) / (entry - stop), 2))
    return None


def asia_range(df):
    """(high, low) of the Asia session, 02:00-07:00 Israel time, on the day of the last 5m candle. None before it ended."""
    if df.empty:
        return None
    il = df.index.tz_convert("Asia/Jerusalem")
    if il[-1].hour < 7:
        return None
    a = df[(il.date == il[-1].date()) & (il.hour >= 2) & (il.hour < 7)]
    return (float(a["high"].max()), float(a["low"].min())) if len(a) >= 30 else None


def range_hit(df, side, since, ref):
    """First candle after `since` that reached High / Mid / Low of the Asia range on the profit side of `ref`."""
    rng = asia_range(df)
    after = df[df.index > since]
    if rng is None or after.empty:
        return None
    pts = [rng[0], sum(rng) / 2, rng[1]]
    if side == "long":
        pts = [p for p in pts if p > ref]
        hit = after[after["high"] >= min(pts)] if pts else after.iloc[:0]
    else:
        pts = [p for p in pts if p < ref]
        hit = after[after["low"] <= max(pts)] if pts else after.iloc[:0]
    return None if hit.empty else hit.index[0]


def shared_hit(sym, side, since, ref, own=None):
    """Time when BOTH indices had reached a range point since `since`, or None."""
    own = candles(sym, "future", "5m", 300) if own is None else own
    tw = candles(TWINS[sym], "future", "5m", 300)
    if own.empty or tw.empty:
        return None
    before = tw[tw.index <= since]
    if before.empty:
        return None
    a = range_hit(own, side, since, ref)
    b = range_hit(tw, side, since, float(before["close"].iloc[-1]))
    return max(a, b) if a is not None and b is not None else None


def strict(style):
    return RULES_ON and style in LESSON_STYLES


def lesson_ok(sym, style, z, zones, f, low_tf, ext_i, bars, force=False):
    """31.12 checks before an entry. ext_i = candle of the lowest low (highest high) in the zone,
    bars = candles from the one that reclaimed the FVG until now."""
    if not force and not strict(style):
        return True
    long = z["dir"] == "long"
    ext = float(low_tf["low"].iloc[ext_i] if long else low_tf["high"].iloc[ext_i])
    if ZONE_OVER and any(o["dir"] == z["dir"] and (o["top"] < z["bottom"] and ext <= o["top"] if long
                         else o["bottom"] > z["top"] and ext >= o["bottom"]) for o in zones):
        return False
    if RETEST_ABOVE:
        b = bars if long else flip(bars)
        line = max(f["top"], z["top"]) if long else -min(f["bottom"], z["bottom"])
        last = b.iloc[-1]
        if not (last["low"] <= line < last["close"] and last["close"] > last["open"]
                and int((b["close"].iloc[:-1] > line).sum()) >= 2):
            return False
    if style == "scalp":
        if ASIA_OUT:
            rng = asia_range(low_tf)
            if rng is None or (ext >= rng[1] if long else ext <= rng[0]):
                return False
        if LATE and shared_hit(sym, z["dir"], low_tf.index[ext_i], float(low_tf["close"].iloc[-1]), low_tf) is not None:
            return False
    return True


def smt(sym, side, back=48, recent=12):
    """SMT: one index broke its previous low (high), the other did not. Only written in the journal, never a trigger. APPROX."""
    broke = []
    for x in (sym, TWINS[sym]):
        df = candles(x, "future", "5m", 300)
        if len(df) < back + recent:
            return None
        old, new = df.iloc[-back - recent:-recent], df.tail(recent)
        broke.append(bool(new["low"].min() < old["low"].min() if side == "long" else new["high"].max() > old["high"].max()))
    return broke[0] != broke[1]


def twin_factor(sym, side):
    """28.11 + 30.12: how much of the risk the twin index allows (1 / 0.5 / 0)."""
    tw = TWINS.get(sym)
    if not tw:
        return 1.0
    macro, low = candles(tw, "future", "1h", 300), candles(tw, "future", "5m", 300)
    if macro.empty or low.empty:
        return 0.0
    price, recent = float(low["close"].iloc[-1]), low.tail(12)
    for z in smc.interest_zones(macro, smc.main_trend(macro)):
        if z["dir"] == side and recent["low"].min() <= z["top"] and recent["high"].max() >= z["bottom"] \
                and (price >= z["bottom"] if side == "long" else price <= z["top"]):
            return 1.0
    lows, highs = smc.swings(macro)
    pts = [macro["low"].iloc[i] for i in lows] if side == "long" else [macro["high"].iloc[i] for i in highs]
    rng = asia_range(low) if TWIN_EDGE and RULES_ON else None
    if rng:
        pts.append(rng[1] if side == "long" else rng[0])
    ext = recent["low"].min() if side == "long" else recent["high"].max()
    return 0.5 if any(abs(ext - p) <= 0.5 * atr(macro) for p in pts) else 0.0


def first_target(macro, low_tf, style, side, entry, stop, target):
    """First target = the nearest braking point on the way to the target that is at least 1R away:
    a swing high (low) of the macro chart, or for scalps a point of the Asia range (High / Mid / Low). None = no trailing."""
    g = 1 if side == "long" else -1
    risk = abs(entry - stop)
    lows, highs = smc.swings(macro)
    pts = [macro["high"].iloc[i] for i in highs] if g == 1 else [macro["low"].iloc[i] for i in lows]
    if style == "scalp":
        rng = asia_range(low_tf)
        if rng:
            pts += [rng[0], sum(rng) / 2, rng[1]]
    pts = [float(p) for p in pts if risk <= g * (p - entry) < g * (target - entry)]
    return (min(pts) if g == 1 else max(pts)) if pts else None


def find_entry(sym, kind, mtf, ttf, style, st):
    """Entry timing (19.11): (1) throw into the interest zone (crypto: burn the WHOLE zone),
    (2) trade above the level - a bearish FVG from the drop is reclaimed = IFVG,
    (3) retest of the IFVG -> enter. Stop below the first low (iron). Target >= 1:2."""
    macro = candles(sym, kind, mtf, 300)
    if macro.empty:
        return None
    tr = smc.main_trend(macro)
    if tr.direction == "none":
        return None
    r = smc.retrace(tr, macro["close"].iloc[-1])
    if r < 0.25:          # not measured before a 0.25 correction
        return None
    zones = smc.interest_zones(macro, tr, 0.5 if BIGCAP_MID and sym in BIGCAPS else 0.705)
    if not zones:
        return None
    low_tf = candles(sym, kind, ttf, 300)
    if low_tf.empty or len(low_tf) < 30:
        return None
    if ADAPT_TF and ttf == "15m":
        n = max(int(((low_tf["low"] <= z["top"]) & (low_tf["high"] >= z["bottom"])).sum()) for z in zones)
        if 0 < n < 5:
            finer = candles(sym, kind, "5m", 300)
            if len(finer) >= 30:
                low_tf = finer
    used = st.setdefault("used_zones", [])
    for z in zones:
        zkey = f'{sym}:{z["dir"]}:{z["bottom"]:.6g}:{z["top"]:.6g}'
        if zkey in used:            # one shot per interest zone; a stopped-out zone is spent
            continue
        z["key"] = zkey
        if SEC_FILTER and not secondary_trend(low_tf, z):
            continue
        if z["dir"] == "long":
            touched = low_tf[low_tf["low"] <= z["mid"]]
            if touched.empty:
                continue
            first_i = low_tf.index.get_loc(touched.index[0])
            seg = low_tf.iloc[first_i:]
            sweep_low = seg["low"].min()
            full_burn = sweep_low <= z["bottom"]
            if kind == "crypto" and not full_burn:
                continue                                      # respectful touch = manipulation
            trigger = 1 if full_burn else 2
            low_i = first_i + int(seg["low"].values.argmin())
            drop = low_tf.iloc[max(0, low_i - 20):low_i + 1]
            bears = [f for f in smc.fvgs(drop) if f["side"] == "bear"]
            if not bears:
                continue
            f = bears[-1]
            after = low_tf.iloc[low_i + 1:]
            reclaimed = after[after["close"] > f["top"]]
            if reclaimed.empty:
                continue
            rc_i = after.index.get_loc(reclaimed.index[0])
            post = after.iloc[rc_i + 1:]
            if post.empty:
                continue
            last = post.iloc[-1]
            retest = (RETEST_ABOVE and strict(style)) or (last["low"] <= f["top"] and last["close"] > f["bottom"])   # RETEST_ABOVE is checked in lesson_ok
            if not retest:
                continue
            if not lesson_ok(sym, style, z, zones, f, low_tf, low_i, after.iloc[rc_i:]):
                continue
            fits = lesson_ok(sym, style, z, zones, f, low_tf, low_i, after.iloc[rc_i:], force=True)
            entry, stop = float(last["close"]), float(sweep_low) * 0.999
            stop = min_stop(style, macro, entry, stop, "long")
            if entry < z["bottom"]:      # 27.11: price still below the zone = zone broke/burnt, not a manipulation -> delete
                continue
            lows, highs = smc.swings(macro)
            targets = sorted(macro["high"].iloc[i] for i in highs if macro["high"].iloc[i] > entry)
            target = next((t for t in targets if (t - entry) >= MIN_RR * (entry - stop)), None)
            if target is None:
                target = tr.end if (tr.end - entry) >= MIN_RR * (entry - stop) else None
            if target is None:
                continue
            return dict(symbol=sym, kind=kind, style=style, side="long", entry=entry, stop=stop,
                        t1=first_target(macro, low_tf, style, "long", entry, stop, float(target)), target=float(target), trigger=trigger, lesson=bool(fits), zone=z, trend=tr.__dict__,
                        retrace=round(r, 3), rr=round((target - entry) / (entry - stop), 2))
        else:   # short: mirror image (Invert Scale)
            touched = low_tf[low_tf["high"] >= z["mid"]]
            if touched.empty:
                continue
            first_i = low_tf.index.get_loc(touched.index[0])
            seg = low_tf.iloc[first_i:]
            sweep_high = seg["high"].max()
            full_burn = sweep_high >= z["top"]
            if kind == "crypto" and not full_burn:
                continue
            trigger = 1 if full_burn else 2
            hi_i = first_i + int(seg["high"].values.argmax())
            rise = low_tf.iloc[max(0, hi_i - 20):hi_i + 1]
            bulls = [f for f in smc.fvgs(rise) if f["side"] == "bull"]
            if not bulls:
                continue
            f = bulls[-1]
            after = low_tf.iloc[hi_i + 1:]
            broken = after[after["close"] < f["bottom"]]
            if broken.empty:
                continue
            post = after.iloc[after.index.get_loc(broken.index[0]) + 1:]
            if post.empty:
                continue
            last = post.iloc[-1]
            if not (RETEST_ABOVE and strict(style)) and not (last["high"] >= f["bottom"] and last["close"] < f["top"]):
                continue
            if not lesson_ok(sym, style, z, zones, f, low_tf, hi_i, after.loc[broken.index[0]:]):
                continue
            fits = lesson_ok(sym, style, z, zones, f, low_tf, hi_i, after.loc[broken.index[0]:], force=True)
            entry, stop = float(last["close"]), float(sweep_high) * 1.001
            stop = min_stop(style, macro, entry, stop, "short")
            if entry > z["top"]:         # 27.11: mirror, price still above the zone = burnt zone
                continue
            lows, highs = smc.swings(macro)
            targets = sorted((macro["low"].iloc[i] for i in lows if macro["low"].iloc[i] < entry), reverse=True)
            target = next((t for t in targets if (entry - t) >= MIN_RR * (stop - entry)), None)
            if target is None:
                continue
            return dict(symbol=sym, kind=kind, style=style, side="short", entry=entry, stop=stop,
                        t1=first_target(macro, low_tf, style, "short", entry, stop, float(target)), target=float(target), trigger=trigger, lesson=bool(fits), zone=z, trend=tr.__dict__,
                        retrace=round(r, 3), rr=round((entry - target) / (stop - entry), 2))
    if SEC_TREND:
        return secondary_entry(sym, kind, style, macro, tr, low_tf, zones, used, r)
    return None

def scalp_risk_today(st, name, t=None):
    """Dollars this account already risked on scalps opened today (open + closed)."""
    day = (t or now()).strftime("%Y-%m-%d")
    rows = list(st["accounts"][name]["open"].values()) + [x for x in st["trades"] if x.get("account") == name]
    return sum(x["risk_usd"] for x in rows if x.get("style") == "scalp" and str(x["opened"])[:10] == day)


def open_trade(st, setup):
    st.setdefault("used_zones", []).append(setup["zone"]["key"])
    if setup.get("style") == "scalp":
        day = now().strftime("%Y-%m-%d")
        se = st.setdefault("scalp_entries", {})
        for k in [k for k in se if k != day]:
            del se[k]   # keep only today
        se.setdefault(day, {})
        se[day][setup["symbol"]] = se[day].get(setup["symbol"], 0) + 1
    for name, base in ACCOUNTS.items():
        acc = st["accounts"][name]
        if setup["symbol"] in acc["open"]:
            continue
        risk_pct = base * quality(setup["zone"], setup["trigger"]) * setup.get("twin", 1.0)
        pos, risk_usd, lev, stop_pct = size(acc["equity"], risk_pct, setup["entry"], setup["stop"], setup["kind"])
        if setup.get("style") == "scalp":
            left = MAX_DAILY_RISK_USD - scalp_risk_today(st, name)
            if left <= 0:
                continue
            if risk_usd > left:      # shrink the trade to what is left of the daily risk
                cut = left / risk_usd
                pos, risk_usd, risk_pct, lev = pos * cut, left, risk_pct * cut, max(1.0, round(lev * cut, 2))
        acc["open"][setup["symbol"]] = {**setup, "account": name, "opened": str(now()), "position": pos,
                                        "risk_usd": round(risk_usd, 2), "risk_pct": round(risk_pct * 100, 3),
                                        "leverage": lev, "stop_pct": round(stop_pct * 100, 3)}

def open_shadow(st, setup, why):
    sh = st.setdefault("shadow", {"open": {}, "used_zones": [], "trades": []})
    sh["used_zones"].append(setup["zone"]["key"])
    sh["open"][setup["symbol"]] = {**setup, "account": "as_if", "opened": str(now()), "blocked_by": why}


def old_rules(st, sym, kind, mtf, ttf, style):
    """31.12: a scalp that only the rules before 31.12 would take is followed with no money."""
    global RULES_ON
    sh = st.setdefault("shadow", {"open": {}, "used_zones": [], "trades": []})
    if sym in sh["open"]:
        return
    RULES_ON = False
    try:
        s = find_entry(sym, kind, mtf, ttf, style, {"used_zones": st.get("used_zones", []) + sh["used_zones"]})
        if s and TWIN:
            s["twin"] = twin_factor(sym, s["side"])
    finally:
        RULES_ON = True
    if s and s.get("twin", 1.0) > 0:
        print("AS IF", sym, s["side"], s["entry"], s["rr"], "lesson rules 31.12")
        open_shadow(st, {**s, "old_rules": True}, "lesson rules 31.12")


def walk_exit(t, df, flat_at=None, both=None, k=2):
    """Walk the candles after the entry. Returns (exit price, reason, candle time) or (None, None, None).
    Stop is checked before target inside one candle (the worse case). With TRAIL: after the first target (t["t1"])
    the stop goes under the last correction (a 5m swing low / high confirmed by k candles on each side),
    and only ever tighter. It is never moved before the first target."""
    L = t["side"] == "long"
    stop, t1, armed = t["stop"], (t.get("t1") if TRAIL else None), False
    hi, lo, idx = df["high"].values, df["low"].values, df.index
    for j, ts in enumerate(idx):
        b = df.iloc[j]
        if flat_at is not None and ts >= flat_at:   # 4.12: scalp = day trade, flat at NY close (TPT: no overnight)
            return float(b["open"]), "session_close", ts
        moved = stop != t["stop"]
        if (b["low"] <= stop) if L else (b["high"] >= stop):
            return stop, ("trail_stop" if moved else "stop"), ts
        if (b["high"] >= t["target"]) if L else (b["low"] <= t["target"]):
            return t["target"], "target", ts
        if both is not None and ts >= both and (b["close"] > t["entry"]) == L:
            return float(b["close"]), "shared_target", ts
        if t1 is not None and not armed and ((b["high"] >= t1) if L else (b["low"] <= t1)):
            armed = True
            for c in range(j - k, k - 1, -1):           # the last correction already made before the first target
                if L and lo[c] == lo[c - k:c + k + 1].min():
                    stop = max(stop, float(lo[c]) - abs(lo[c]) * 0.0001); break
                if not L and hi[c] == hi[c - k:c + k + 1].max():
                    stop = min(stop, float(hi[c]) + abs(hi[c]) * 0.0001); break
        elif armed and j >= 2 * k:
            c = j - k                                   # candle confirmed by k candles after it
            if L and lo[c] == lo[c - k:c + k + 1].min():
                stop = max(stop, float(lo[c]) - abs(lo[c]) * 0.0001)
            elif not L and hi[c] == hi[c - k:c + k + 1].max():
                stop = min(stop, float(hi[c]) + abs(hi[c]) * 0.0001)
    return None, None, None


def find_exit(t):
    """(exit price, reason) once a trade hit its stop / target / session close, else (None, None)."""
    df = candles(t["symbol"], t["kind"], "5m", 300)   # 4.12: was 50 bars (~4h) and missed stop/target hits between runs
    if df.empty:
        return None, None
    df = df[df.index > pd.Timestamp(t["opened"])]
    flat_at = session_end(pd.Timestamp(t["opened"])) if t.get("style") == "scalp" else None
    both = shared_hit(t["symbol"], t["side"], pd.Timestamp(t["opened"]), t["entry"]) if SHARED_EXIT and not t.get("old_rules") and flat_at is not None and t["symbol"] in TWINS else None
    px, why, _ = walk_exit(t, df, flat_at, both)
    return px, why


def manage_shadow(st):
    sh = st.get("shadow", {"open": {}, "trades": []})
    for sym, t in list(sh["open"].items()):
        px, why = find_exit(t)
        if px is None:
            continue
        gain = (px - t["entry"]) * (1 if t["side"] == "long" else -1) - 2 * FEES[t["kind"]] * t["entry"]
        sh["trades"].append({**t, "closed": str(now()), "exit": px, "result": why,
                             "R": round(gain / abs(t["entry"] - t["stop"]), 2)})
        del sh["open"][sym]


def manage(st):
    for name, acc in st["accounts"].items():
        for sym, t in list(acc["open"].items()):
            exit_px, why = find_exit(t)
            if exit_px is None:
                continue
            move = (exit_px - t["entry"]) / t["entry"] * (1 if t["side"] == "long" else -1)
            fee = 2 * FEES[t["kind"]] * t["position"]
            pnl = t["position"] * move - fee
            acc["equity"] = round(acc["equity"] + pnl, 2)
            st["trades"].append({**t, "closed": str(now()), "exit": exit_px, "result": why,
                                 "pnl": round(pnl, 2), "fees": round(fee, 2), "equity_after": acc["equity"]})
            if t.get("style") == "scalp":
                day = pd.Timestamp(t["opened"]).strftime("%Y-%m-%d")
                sl = st.setdefault("scalp_lost" if pnl < 0 else "scalp_won", {})
                for k in [k for k in sl if k != day]:
                    del sl[k]   # keep only the current day
                if sym not in sl.setdefault(day, []):
                    sl[day].append(sym)
            del acc["open"][sym]

def run(minutes=355, every=300, styles=("swing", "scalp")):
    st = load()
    end = time.time() + minutes * 60
    paused = scalp_pause()
    while True:
        manage(st)
        manage_shadow(st)
        stocks = stocks_open()
        for sym, kind, mtf, ttf, style in UNIVERSE:
            if style not in styles:
                continue
            if style == "scalp" and (paused or not ny_session()):
                continue   # GitHub cron can start hours late; scalp only inside the NY session
            if kind == "stock" and not stocks:
                continue
            block = scalp_block(st) if style == "scalp" else None
            seen = st
            if block:
                sh = st.setdefault("shadow", {"open": {}, "used_zones": [], "trades": []})
                if sym in sh["open"]:
                    continue
                seen = {"used_zones": st.get("used_zones", []) + sh["used_zones"]}
            if all(sym in a["open"] for a in st["accounts"].values()):
                continue
            try:
                s = find_entry(sym, kind, mtf, ttf, style, seen)
            except Exception as e:
                print("scan error", sym, e); s = None
            if s and TWIN and style == "scalp":
                try:
                    s["twin"] = twin_factor(sym, s["side"])
                    s["smt"] = smt(sym, s["side"])
                except Exception as e:
                    print("twin error", sym, e); s["twin"] = 0.0
                if s["twin"] == 0 and not block:
                    block = "twin index does not confirm"
                    if sym in st.get("shadow", {}).get("open", {}) or s["zone"]["key"] in st.get("shadow", {}).get("used_zones", []):
                        continue
            if not s and not block and style == "scalp":
                try:
                    old_rules(st, sym, kind, mtf, ttf, style)
                except Exception as e:
                    print("as-if error", sym, e)
            if s and block:
                print("AS IF", s["symbol"], s["side"], s["entry"], s["rr"], block)
                open_shadow(st, s, block)
            elif s:
                print("ENTRY", s["symbol"], s["side"], s["entry"], s["rr"])
                open_trade(st, s)
        st["last_run"] = str(now())
        save(st)
        if time.time() + every > end:
            break
        time.sleep(every)

if __name__ == "__main__":
    import sys
    styles = tuple(sys.argv[2].split(",")) if len(sys.argv) > 2 else ("swing", "scalp")
    if len(sys.argv) > 1 and sys.argv[1] == "auto":
        wait, m = auto_plan()
        print("PLAN wait", wait, "s, run", m, "min", flush=True)
        time.sleep(wait)
    else:
        m = int(sys.argv[1]) if len(sys.argv) > 1 else 355
    run(m, 300 if m > 10 else 60, styles)
