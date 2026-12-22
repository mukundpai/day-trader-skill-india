"""A synthetic NSE stock for the India-mode tests: Yahoo v8 chart JSON, 5-minute bars, 9:15 to
15:30 IST (UTC+5:30), on the NSE's 2026 trading days. Made up, seeded, built in memory: no
network, no saved fixture. The last day opens with a 15-minute range and then breaks out
above it, so the scanner, the entry timer, the exit planner and the Time Machine all have
something to find.

    chart("RELIANCE.NS")          # 61 sessions ending Friday 2026-12-18
"""

import datetime
import random

IST = datetime.timedelta(hours=5, minutes=30)
EPOCH = datetime.datetime(1970, 1, 1)
DAY = datetime.date(2026, 12, 18)  # a Friday, a normal NSE session
HOLIDAYS = {"2026-10-20", "2026-11-10", "2026-11-24", "2026-12-25"}  # NSE weekday closures in the window

# The breakout day's first bars (open, high, low, close): the 9:15-9:30 range is 1248.00 to 1256.00,
# then the 9:35 bar closes above it at 1259.40, so the trigger is at its close, 9:40 AM.
BREAKOUT = [
    (1250.00, 1256.00, 1248.00, 1253.20),  # 9:15
    (1253.20, 1255.10, 1249.60, 1251.00),  # 9:20
    (1251.00, 1254.80, 1250.20, 1254.10),  # 9:25  (range: high 1256.00, low 1248.00)
    (1254.10, 1255.90, 1252.80, 1255.40),  # 9:30
    (1255.40, 1260.00, 1255.00, 1259.40),  # 9:35  first close above 1256.00
]
OR_HIGH, OR_LOW, TRIGGER = 1256.00, 1248.00, 1259.40


def trading_days(n, last=DAY):
    out, d = [], last
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in HOLIDAYS:
            out.append(d)
        d -= datetime.timedelta(days=1)
    return out[::-1]


def ts(day, minutes_after_open):
    local = datetime.datetime.combine(day, datetime.time(9, 15)) + datetime.timedelta(minutes=minutes_after_open)
    return int((local - IST - EPOCH).total_seconds())


def chart(symbol="RELIANCE.NS", sessions=61, bars_last_day=75, seed=7):
    rng = random.Random(seed)
    t, o, h, l, c, v = [], [], [], [], [], []
    price = 1240.0
    days = trading_days(sessions)
    for day in days:
        last = day == DAY
        for k in range(bars_last_day if last else 75):
            if last and k < len(BREAKOUT):
                bo, bh, bl, bc = BREAKOUT[k]
            else:
                bo = price
                bc = round(bo * (1 + rng.gauss(0.0002 if last else 0.0, 0.0018)), 2)
                bh = round(max(bo, bc) * (1 + abs(rng.gauss(0, 0.0007))), 2)
                bl = round(min(bo, bc) * (1 - abs(rng.gauss(0, 0.0007))), 2)
            price = bc
            t.append(ts(day, 5 * k))
            o.append(bo), h.append(bh), l.append(bl), c.append(bc)
            v.append(int(20000 + rng.random() * 80000))
        if not last:
            price = round(price * (1 + rng.gauss(0, 0.004)), 2)  # the overnight gap
    meta = {"currency": "INR", "symbol": symbol, "exchangeName": "NSI", "instrumentType": "EQUITY",
            "gmtoffset": 19800, "timezone": "IST", "exchangeTimezoneName": "Asia/Kolkata",
            "regularMarketPrice": c[-1], "regularMarketVolume": sum(v[-bars_last_day:]),
            "chartPreviousClose": c[-bars_last_day - 1], "previousClose": c[-bars_last_day - 1],
            "dataGranularity": "5m", "range": "60d"}
    return {"chart": {"result": [{"meta": meta, "timestamp": t,
                                  "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c,
                                                            "volume": v}]}}],
                      "error": None}}


def daily_chart(symbol="HINDPETRO.NS", sessions=80, last=DAY, path=None):
    """Daily bars (Yahoo v8, interval 1d) ending on `last`: a steady uptrend, so the 20-day average
    sits above the 50-day. `path` overrides the closes after the trend (a list of (high, low, close))
    to script the days after a buy."""
    days = trading_days(sessions, last)
    t, o, h, l, c, v = [], [], [], [], [], []
    price = 300.0
    for i, day in enumerate(days):
        price = round(price * 1.004 + (1.5 if i % 7 == 3 else -0.8 if i % 5 == 1 else 0.3), 2)
        hi, lo = round(price * 1.008, 2), round(price * 0.992, 2)
        t.append(ts(day, 0))
        o.append(price)
        h.append(hi)
        l.append(lo)
        c.append(price)
        v.append(1000000)
    for k, (hi, lo, cl) in enumerate(path or []):
        i = len(c) - len(path) + k
        h[i], l[i], c[i] = hi, lo, cl
    return {"chart": {"result": [{"meta": {"symbol": symbol, "regularMarketPrice": c[-1], "currency": "INR"},
                                  "timestamp": t,
                                  "indicators": {"quote": [{"open": o, "high": h, "low": l, "close": c,
                                                            "volume": v}]}}], "error": None}}
