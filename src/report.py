"""Chart for each closed trade: candles + entry / stop / target (for the Saturday summary)."""
import json, os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from data import candles
ROOT = os.environ.get("JOURNAL_DIR", "journal")

TWINS = {"NQ=F": "ES=F", "ES=F": "NQ=F"}

def panel(ax, df):
    w = 3
    for ts, b in df.iterrows():
        c = "#2e7d32" if b["close"] >= b["open"] else "#c62828"
        ax.vlines(ts, b["low"], b["high"], color=c, lw=0.6)
        ax.vlines(ts, min(b["open"], b["close"]), max(b["open"], b["close"]), color=c, lw=w)

def scalp_chart(t, out):
    """31.12: a scalp is documented with BOTH indices in one picture, 5m, with some history on the left."""
    fig, axes = plt.subplots(1, 2, figsize=(15, 5))
    a, z = pd.Timestamp(t["opened"]) - pd.Timedelta(hours=10), pd.Timestamp(t["closed"]) + pd.Timedelta(hours=1)
    for ax, sym in zip(axes, (t["symbol"], TWINS[t["symbol"]])):
        df = candles(sym, "future", "5m", 300)
        if df.empty: plt.close(fig); return
        panel(ax, df[(df.index >= a) & (df.index <= z)])
        ax.axvline(pd.Timestamp(t["opened"]), color="#555", lw=0.8); ax.set_title(f"{sym} 5m")
    for y, c, lab in ((t["entry"], "#1565c0", "entry"), (t["stop"], "#c62828", "stop"), (t["target"], "#2e7d32", "target")):
        axes[0].axhline(y, color=c, ls="--", lw=1, label=f"{lab} {y:,.2f}")
    axes[0].legend(fontsize=8)
    fig.suptitle(f'{t["side"]} | {t["result"]} | PnL {t["pnl"]:+.2f}$ | {t["account"]} | twin {t.get("twin")} | SMT {t.get("smt")}')
    fig.tight_layout(); fig.savefig(out, dpi=110); plt.close(fig)

def chart(t, out):
    if t["symbol"] in TWINS: return scalp_chart(t, out)
    df = candles(t["symbol"], t["kind"], "15m", 200)
    if df.empty: return
    df = df[df.index >= pd.Timestamp(t["opened"]) - pd.Timedelta(hours=24)]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for ts, b in df.iterrows():
        c = "#2e7d32" if b["close"] >= b["open"] else "#c62828"
        ax.vlines(ts, b["low"], b["high"], color=c, lw=0.8)
        ax.vlines(ts, min(b["open"], b["close"]), max(b["open"], b["close"]), color=c, lw=3)
    for y, c, lab in ((t["entry"], "#1565c0", "entry"), (t["stop"], "#c62828", "stop"), (t["target"], "#2e7d32", "target")):
        ax.axhline(y, color=c, ls="--", lw=1); ax.text(df.index[0], y, f" {lab} {y:,.2f}", color=c, va="bottom")
    ax.axvline(pd.Timestamp(t["opened"]), color="#555", lw=0.8)
    ax.set_title(f'{t["symbol"]} {t["side"]} | {t["result"]} | PnL {t["pnl"]:+.2f}$ | {t["account"]}')
    fig.tight_layout(); fig.savefig(out, dpi=110); plt.close(fig)

if __name__ == "__main__":
    st = json.load(open(f"{ROOT}/state.json"))
    os.makedirs(f"{ROOT}/charts", exist_ok=True)
    for k, t in enumerate(st["trades"]):
        out = f'{ROOT}/charts/{t["closed"][:10]}_{t["symbol"]}_{t["account"]}_{k}.png'
        if not os.path.exists(out):
            chart(t, out)
