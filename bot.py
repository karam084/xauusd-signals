import json, os, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

TD_KEY = os.environ["TWELVE_DATA_KEY"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]

def fetch(interval, size):
    q = urllib.parse.urlencode({
        "symbol": "XAU/USD",
        "interval": interval,
        "outputsize": str(size),
        "timezone": "UTC",
        "apikey": TD_KEY
    })
    with urllib.request.urlopen("https://api.twelvedata.com/time_series?" + q) as r:
        data = json.load(r)
    if "values" not in data:
        raise RuntimeError(str(data.get("message", data))[:200])

    mins = {"5min": 5, "15min": 15, "1h": 60, "4h": 240}[interval]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    candles = []
    for v in reversed(data["values"]):
        t = datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S")
        if t + timedelta(minutes=mins) <= now:  # closed candles only
            candles.append({
                "t": t,
                "o": float(v["open"]),
                "h": float(v["high"]),
                "l": float(v["low"]),
                "c": float(v["close"])
            })
    return candles

def ema(values, period):
    k = 2 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e

def swing_lows(c, n=2):
    return [(i, c[i]["l"]) for i in range(n, len(c) - n)
            if all(c[i]["l"] < c[j]["l"] for j in range(i - n, i + n + 1) if j != i)]

def swing_highs(c, n=2):
    return [(i, c[i]["h"]) for i in range(n, len(c) - n)
            if all(c[i]["h"] > c[j]["h"] for j in range(i - n, i + n + 1) if j != i)]

def notify(title, msg):
    req = urllib.request.Request(
        "https://ntfy.sh/" + NTFY_TOPIC,
        data=msg.encode(),
        headers={"Title": title, "Priority": "high", "Tags": "chart_with_upwards_trend"}
    )
    urllib.request.urlopen(req)

h4 = fetch("4h", 120)
m15 = fetch("15min", 120)
m5 = fetch("5min", 60)

price = m5[-1]["c"]
trend_up = price > ema([c["c"] for c in h4], 50)
print("Price", price, "H4 trend up:", trend_up)

signal = None
level = None
sweep = []
confirm = False

if trend_up:
    lows = [p for i, p in swing_lows(m15) if i < len(m15) - 4]
    if lows:
        level = lows[-1]
        sweep = [c for c in m15[-4:] if c["l"] < level and c["c"] > level]
        for a, b in zip(m5[-4:-1], m5[-3:]):
            if b["c"] > b["o"] and (b["c"] > a["h"] or (b["c"] > a["o"] and b["o"] < a["c"])):
                confirm = True
        if sweep and confirm:
            sl = min(c["l"] for c in sweep) - 1.0
            risk = price - sl
            if 2 <= risk <= 25:
                signal = ("BUY", price, sl, price + 2 * risk, level)
else:
    highs = [p for i, p in swing_highs(m15) if i < len(m15) - 4]
    if highs:
        level = highs[-1]
        sweep = [c for c in m15[-4:] if c["h"] > level and c["c"] < level]
        for a, b in zip(m5[-4:-1], m5[-3:]):
            if b["c"] < b["o"] and (b["c"] < a["l"] or (b["c"] < a["o"] and b["o"] > a["c"])):
                confirm = True
        if sweep and confirm:
            sl = max(c["h"] for c in sweep) + 1.0
            risk = sl - price
            if 2 <= risk <= 25:
                signal = ("SELL", price, sl, price - 2 * risk, level)

print("Level:", level, "Sweep:", bool(sweep), "Confirm:", confirm)

if signal:
    side, entry, sl, tp, level = signal
    msg = (f"XAUUSD {side}\nEntry zone: {entry:.2f}\nStop loss: {sl:.2f}\n"
           f"Take profit: {tp:.2f}\nLiquidity level swept: {level:.2f}\n"
           f"Check FXTM price before entering. Risk max 1% of account.")
    notify(f"XAUUSD {side} signal", msg)
    print(msg)
else:
    print("No signal now.")
