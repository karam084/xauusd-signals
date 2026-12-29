import os
import requests

API_KEY = os.environ["TWELVEDATA_API_KEY"]
TOPIC = os.environ["NTFY_TOPIC"]
SYMBOL = "XAU/USD"

def fetch(interval, n):
    r = requests.get(
        "https://api.twelvedata.com/time_series",
        params={
            "symbol": SYMBOL,
            "interval": interval,
            "outputsize": n,
            "apikey": API_KEY,
            "timezone": "UTC",
        },
        timeout=30,
    ).json()
    bars = [
        {
            "t": v["datetime"],
            "o": float(v["open"]),
            "h": float(v["high"]),
            "l": float(v["low"]),
            "c": float(v["close"]),
        }
        for v in r.get("values", [])
    ]
    return bars[::-1]

def atr(bars, n=14):
    trs = [
        max(
            bars[i]["h"] - bars[i]["l"],
            abs(bars[i]["h"] - bars[i - 1]["c"]),
            abs(bars[i]["l"] - bars[i - 1]["c"]),
        )
        for i in range(1, len(bars))
    ]
    return sum(trs[-n:]) / min(n, len(trs))

def already_sent(tag, hours=3):
    try:
        r = requests.get(
            f"https://ntfy.sh/{TOPIC}/json",
            params={"poll": "1", "since": f"{hours}h"},
            timeout=15,
        )
        return tag in r.text
    except Exception:
        return False

def send(title, msg, tag):
    if already_sent(tag):
        print("Duplicate skipped:", tag)
        return
    requests.post(
        f"https://ntfy.sh/{TOPIC}",
        data=msg.encode(),
        headers={"Title": title, "Priority": "high"},
        timeout=15,
    )
    print("Sent:", title)

def swings(bars, w=2):
    highs, lows = [], []
    for i in range(w, len(bars) - w):
        window = bars[i - w : i + w + 1]
        if bars[i]["h"] == max(b["h"] for b in window):
            highs.append((bars[i]["h"], i))
        if bars[i]["l"] == min(b["l"] for b in window):
            lows.append((bars[i]["l"], i))
    return highs, lows

def build_pools(m15, h1, price, a, trend_up):
    tol = max(1.0, a * 0.15)
    raw = []

    highs, lows = swings(h1)
    for pts, side in [(highs, "buy"), (lows, "sell")]:
        used = [False] * len(pts)
        for i, (lvl, idx) in enumerate(pts):
            if used[i]:
                continue
            group = [(lvl, idx)]
            for j in range(i + 1, len(pts)):
                if abs(pts[j][0] - lvl) <= tol:
                    group.append(pts[j])
                    used[j] = True
            if len(group) > 1:
                kind = "Equal Highs" if side == "buy" else "Equal Lows"
            else:
                kind = "Swing High" if side == "buy" else "Swing Low"
            avg = sum(g[0] for g in group) / len(group)
            raw.append((avg, side, kind, len(group), len(h1) - group[0][1]))

    # Previous day high/low from H1 bars
    days = sorted(set(b["t"][:10] for b in h1))
    if len(days) >= 2:
        prev = [b for b in h1 if b["t"][:10] == days[-2]]
        if prev:
            raw.append((max(b["h"] for b in prev), "buy", "PDH", 1, 24))
            raw.append((min(b["l"] for b in prev), "sell", "PDL", 1, 24))

    today = m15[-1]["t"][:10]
    for name, h_from, h_to in [("Asia", 0, 7), ("London", 7, 12)]:
        sess = [
            b for b in m15
            if b["t"][:10] == today and h_from <= int(b["t"][11:13]) < h_to
        ]
        if sess:
            raw.append((max(b["h"] for b in sess), "buy", name + " High", 1, 8))
            raw.append((min(b["l"] for b in sess), "sell", name + " Low", 1, 8))

    base = int(price // 25) * 25
    for lvl in range(base - 50, base + 75, 25):
        if lvl > 0:
            side = "buy" if lvl > price else "sell"
            kind = "Round 50" if lvl % 50 == 0 else "Round 25"
            raw.append((float(lvl), side, kind, 1, 12))

    pools = []
    for lvl, side, kind, touches, age in raw:
        if side == "buy" and lvl <= price:
            continue
        if side == "sell" and lvl >= price:
            continue
        dist = abs(lvl - price)
        if dist > 45:
            continue
        score = 35 + min(touches - 1, 3) * 12 + min(age, 48) * 0.4
        if kind in ("PDH", "PDL"):
            score += 15
        if "Equal" in kind:
            score += 10
        if kind == "Round 50":
            score += 8
        if (side == "buy") == trend_up:
            score += 10
        score -= dist * 0.5
        pools.append(
            {
                "level": round(lvl, 2),
                "side": side,
                "kind": kind,
                "touches": touches,
                "dist": round(dist, 2),
                "score": int(max(5, min(95, score))),
            }
        )

    pools.sort(key=lambda p: -p["score"])
    final = []
    for p in pools:
        if not any(
            abs(p["level"] - q["level"]) <= tol and p["side"] == q["side"]
            for q in final
        ):
            final.append(p)
    return final

def main():
    m15 = fetch("15min", 200)
    h1 = fetch("1h", 120)

    if len(m15) < 30 or len(h1) < 30:
        print("No data")
        return

    price = m15[-1]["c"]
    a = atr(m15)

    # Trend from H1 EMA50 (approx H4 bias)
    ema = h1[0]["c"]
    for b in h1[1:]:
        ema = b["c"] * (2 / 51) + ema * (1 - 2 / 51)
    trend_up = price > ema

    pools = build_pools(m15, h1, price, a, trend_up)

    print(f"Price {price} ATR {a:.2f} Trend {'UP' if trend_up else 'DOWN'}")
    for p in pools[:6]:
        print(p)

    for side in ("buy", "sell"):
        near = [
            p for p in pools
            if p["side"] == side
            and p["score"] >= 65
            and p["dist"] <= max(5.0, a * 0.6)
        ]
        if near:
            p = near[0]
            label = "Buy-side" if side == "buy" else "Sell-side"
            tag = f"LIQ-{side}-{p['level']}"
            send(
                f"Liquidity near: {p['level']}",
                f"{label} liquidity {p['level']} ({p['kind']}, touches {p['touches']})\n"
                f"Strength: {p['score']}/100\n"
                f"Price: {price} | Distance: {p['dist']}\n"
                f"Tag: {tag}",
                tag,
            )

    recent = m15[-4:-1]
    last = m15[-1]

    for p in pools:
        lvl = p["level"]
        if (
            p["side"] == "buy"
            and any(b["h"] > lvl for b in recent)
            and last["c"] < lvl
            and last["c"] < last["o"]
        ):
            sl = max(b["h"] for b in recent) + 1
            tp = price - 2 * (sl - price)
            tag = f"SIG-SELL-{lvl}"
            send(
                "SELL signal",
                f"Entry: {price}\nSL: {sl:.2f}\nTP: {tp:.2f}\n"
                f"Swept {p['kind']} {lvl} (strength {p['score']})\n"
                f"Tag: {tag}",
                tag,
            )
            break

        if (
            p["side"] == "sell"
            and any(b["l"] < lvl for b in recent)
            and last["c"] > lvl
            and last["c"] > last["o"]
        ):
            sl = min(b["l"] for b in recent) - 1
            tp = price + 2 * (price - sl)
            tag = f"SIG-BUY-{lvl}"
            send(
                "BUY signal",
                f"Entry: {price}\nSL: {sl:.2f}\nTP: {tp:.2f}\n"
                f"Swept {p['kind']} {lvl} (strength {p['score']})\n"
                f"Tag: {tag}",
                tag,
            )
            break

if __name__ == "__main__":
    main()
