#!/usr/bin/env python3
"""Backtest (trader-timemachine): run your rules over past sessions, trade by trade, after charges.

India mode (NSE). The Time Machine replays ONE planned trade 10,000 ways; this runs the WHOLE
system over many past days on real bars, with your capital, your limits and Groww's charges, and
says whether the rules made or lost money and why.

  orb     the intraday opening-range breakout on 5-minute bars (Yahoo keeps about 60 days of
          them): 9:15 to 9:30 range, entry on the first close above it, stop at the range middle
          (or the low), target 2R, flat by 15:15, at most max_trades_per_day, the daily loss limit
  swing   delivery trades on daily bars (years of them): a 20-day closing-high breakout or a
          reclaim of the 20-day average, bought at the next day's open, stop under the 10-day
          low, target 2R, sold after --hold-days if neither hits; a gap through the stop sells at
          the open, as it would in real life

Filters (each can be compared with --compare):
  --trend          only stocks above their 20-day average, itself above the 50-day
  --index-filter   orb: only while the Nifty 50 is above its open at the moment of the breakout
  --min-order X    skip a trade whose order would be under Rs X (tiny trades only pay charges)

Every price is a real bar; nothing is sent to any broker. Results are history, not a forecast.
Python 3.8+, standard library only. Education and tooling, not financial advice.
"""

import argparse
import datetime
import importlib.util
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IST = datetime.timedelta(hours=5, minutes=30)
UA = "Mozilla/5.0 (day-trader-skill backtest)"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s"
INDEX = "^NSEI"
OPEN_M, RANGE_END_M = 9 * 60 + 15, 9 * 60 + 30
DEFAULT_UNIVERSE = os.path.join(ROOT, "trader-scanner", "lists", "nifty50.txt")


class BacktestError(Exception):
    pass


def _load(folder, name):
    os.environ.setdefault("TRADER_MARKET", "IN")
    path = os.path.join(ROOT, folder, name + ".py")
    spec = importlib.util.spec_from_file_location("bt_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ex = _load("trader-exit", "exit")      # the stop / target rules and the NSE tick grid
size = _load("trader-budget", "size")  # sizing to your max loss, Groww's charges


# ---------------------------------------------------------------- data

def read_universe(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            s = line.split("#", 1)[0].split("|", 1)[0].strip()
            if s:
                out.append(s.upper())
    return out


def fetch(sym, interval, rng, offline=None, save=None):
    """A Yahoo v8 chart: live, or DIR/SYMBOL.INTERVAL.json with --offline."""
    name = "%s.%s.json" % (sym, interval)
    if offline:
        path = os.path.join(offline, name)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    url = CHART % (urllib.request.quote(sym), rng, interval)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
            if save:
                os.makedirs(save, exist_ok=True)
                with open(os.path.join(save, name), "w", encoding="utf-8") as fh:
                    json.dump(doc, fh)
            return doc
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def _rows(doc):
    try:
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        ts = res["timestamp"] or []
    except (KeyError, IndexError, TypeError):
        return []
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, lo, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        except (KeyError, IndexError):
            continue
        if None in (t, o, h, lo, c):
            continue
        out.append((int(t), float(o), float(h), float(lo), float(c), float((q.get("volume") or [0] * len(ts))[i] or 0)))
    return out


def daily(doc):
    """{date: bar} one bar a day, IST dates."""
    out = {}
    for t, o, h, lo, c, v in _rows(doc):
        d = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=t) + IST).date()
        out[d] = {"date": d, "o": o, "h": h, "l": lo, "c": c, "v": v}
    return out


def intraday(doc):
    """{date: [bar]} 5-minute bars of the regular session, each with its start minute m."""
    out = {}
    for t, o, h, lo, c, v in _rows(doc):
        if t % 300:
            continue
        lt = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=t) + IST
        m = lt.hour * 60 + lt.minute
        if OPEN_M <= m < 15 * 60 + 30:
            out.setdefault(lt.date(), []).append({"m": m, "o": o, "h": h, "l": lo, "c": c})
    return out


def trend_of(closes, price):
    if len(closes) < 50:
        return None
    s20, s50 = sum(closes[-20:]) / 20.0, sum(closes[-50:]) / 50.0
    return "up" if price > s20 > s50 else "down" if price < s20 < s50 else "mixed"


def hhmm(m):
    return "%d:%02d" % (m // 60, m % 60)


def minutes(text):
    h, m = str(text).split(":")
    return int(h) * 60 + int(m)


# ---------------------------------------------------------------- rules and sizing

def rules_from(cfg):
    """Your limits, from trader/config.json (rupee keys) over the India defaults."""
    c = dict(size.DEFAULTS)
    c.update({"budget": 15000, "max_order_usd": 12000, "max_loss_per_trade_usd": 500, "max_daily_loss_usd": 1000,
              "no_entries_after": "14:45", "flat_by": "15:15", "charges": "groww"})
    c.update(cfg or {})
    c["charges"] = c.get("charges") or "groww"
    return c


def size_it(plan, cfg, cash, min_order):
    """(qty, max loss) for one trade, or (0, why)."""
    try:
        s = size.size_trade(plan, cfg, cash=cash)
    except size.SizeError as e:
        return 0, str(e)
    if s.get("refusal") or not s.get("qty"):
        return 0, s.get("refusal") or "no shares fit"
    if min_order and s["qty"] * plan["entry"] < min_order:
        return 0, "order under the minimum"
    return int(s["qty"]), s.get("max_loss")


def net_of(qty, buy, sell, cfg, product):
    fee = size.round_trip_charges(qty, buy, sell, size.charge_rates(cfg, product))["total"]
    gross = round((sell - buy) * qty, 2)
    return gross, round(fee, 2), round(gross - fee, 2)


# ---------------------------------------------------------------- orb

def orb_day(day, charts, cfg, opts, index_bars=None):
    """One session of the opening-range breakout -> (trades, skipped)."""
    last_entry = minutes(cfg.get("no_entries_after") or "14:45")
    flat = minutes(cfg.get("flat_by") or "15:15")
    cands, skipped = [], {"trend": 0, "index": 0}
    idx_open = index_bars[0]["o"] if index_bars else None
    for sym, (bars_by_day, days) in charts.items():
        b = bars_by_day.get(day) or []
        if len(b) < 10 or b[0]["m"] != OPEN_M:
            continue
        rng = [x for x in b if x["m"] < RANGE_END_M]
        if len(rng) != 3:
            continue
        oh, ol = max(x["h"] for x in rng), min(x["l"] for x in rng)
        k = next((i for i, x in enumerate(b) if x["m"] >= RANGE_END_M and x["m"] + 5 <= last_entry and x["c"] > oh), None)
        if k is None:
            continue
        entry, at = round(b[k]["c"], 2), b[k]["m"] + 5
        closes = [days[d]["c"] for d in sorted(days) if d < day]
        tr = trend_of(closes, entry)
        if opts.trend and tr != "up":
            skipped["trend"] += 1
            continue
        if opts.index_filter:
            done = [x for x in (index_bars or []) if x["m"] + 5 <= at]
            if not done or done[-1]["c"] <= idx_open:
                skipped["index"] += 1
                continue
        try:
            c = ex.compute(entry, opts.stop, None, "r", ex.D(str(opts.target_r)), oh, ol)
        except ex.PlanError:
            continue
        stop, target = float(c["stop"]), float(c["target"])
        out, why, out_m = None, None, None
        for x in b[k + 1:]:
            if x["m"] + 5 > flat:
                break
            if x["l"] <= stop:          # a bar that touches both counts as the stop: the cautious read
                out, why, out_m = stop, "stop", x["m"] + 5
                break
            if x["h"] >= target:
                out, why, out_m = target, "target", x["m"] + 5
                break
        if out is None:
            last = [x for x in b if x["m"] + 5 <= flat]
            out, why, out_m = round(last[-1]["c"], 2), "flat", flat
        cands.append({"symbol": sym, "date": day.isoformat(), "in_m": at, "entry": entry, "stop": stop,
                      "target": target, "exit": out, "why": why, "out_m": out_m, "trend": tr})
    cands.sort(key=lambda t: (t["in_m"], t["symbol"]))
    trades, realized, open_ = [], 0.0, []
    max_trades = int(cfg.get("max_trades_per_day") or 3)
    loss_cap = float(cfg.get("max_daily_loss_usd") or 0)
    budget = float(cfg.get("budget") or 0)
    for t in cands:
        if len(trades) >= max_trades or (loss_cap and realized <= -loss_cap):
            break
        open_ = [o for o in open_ if o["out_m"] > t["in_m"]]
        plan = {"symbol": t["symbol"], "side": "buy", "entry": t["entry"], "stop": t["stop"], "target": t["target"]}
        qty, risk = size_it(plan, cfg, budget - sum(o["cost"] for o in open_), opts.min_order)
        if not qty:
            continue
        gross, fee, net = net_of(qty, t["entry"], t["exit"], cfg, "intraday")
        t.update(qty=qty, cost=round(qty * t["entry"], 2), risk=risk, gross=gross, charges=fee, net=net,
                 r=round(net / risk, 2) if risk else None)
        trades.append(t)
        open_.append(t)
        realized += net
    return trades, skipped


def load_orb(symbols, opts):
    charts = {}
    for i, sym in enumerate(symbols):
        five = fetch(sym, "5m", "60d", opts.offline, opts.save)
        one = fetch(sym, "1d", "1y", opts.offline, opts.save)
        if five and one:
            charts[sym] = (intraday(five), daily(one))
        if not opts.offline:
            time.sleep(0.2)
    idx = fetch(INDEX, "5m", "60d", opts.offline, opts.save)
    return charts, (intraday(idx) if idx else {})


def run_orb(charts, index, cfg, opts, days):
    rows, trades = [], []
    for d in days:
        t, skipped = orb_day(d, charts, cfg, opts, index.get(d))
        rows.append({"date": d.isoformat(), "trades": len(t), "net": round(sum(x["net"] for x in t), 2),
                     "skipped_index": skipped["index"], "skipped_trend": skipped["trend"]})
        trades += t
    return rows, trades


# ---------------------------------------------------------------- swing (delivery)

def run_swing(charts, cfg, opts, start, end):
    """Delivery trades on daily bars, all symbols on one calendar, capital shared."""
    budget = float(cfg.get("budget") or 0)
    max_open = int(cfg.get("max_open_deliveries") or 3)
    cal = sorted({d for days in charts.values() for d in days if start <= d <= end})
    pos, trades = {}, []
    series = {s: sorted(days) for s, days in charts.items()}
    index_of = {s: {d: i for i, d in enumerate(series[s])} for s in charts}
    for d in cal:
        # 1. the open positions: a gap through the stop or the target sells at the open
        for sym in list(pos):
            p = pos[sym]
            bar = charts[sym].get(d)
            if not bar or d < p["in_date"]:
                continue
            if d == p["in_date"]:
                lo_check, hi_check, opened = bar["l"], bar["h"], None
            else:
                lo_check, hi_check, opened = bar["l"], bar["h"], bar["o"]
            out = why = None
            if opened is not None and opened <= p["stop"]:
                out, why = opened, "gap below stop"
            elif opened is not None and opened >= p["target"]:
                out, why = opened, "gap above target"
            elif lo_check <= p["stop"]:
                out, why = p["stop"], "stop"
            elif hi_check >= p["target"]:
                out, why = p["target"], "target"
            elif d >= p["until"]:
                out, why = bar["c"], "time"
            if out is not None:
                gross, fee, net = net_of(p["qty"], p["entry"], round(out, 2), cfg, "delivery")
                p.update(exit=round(out, 2), why=why, out_date=d.isoformat(), gross=gross, charges=fee, net=net,
                         r=round(net / p["risk"], 2) if p["risk"] else None,
                         days=index_of[sym][d] - index_of[sym][p["in_date"]] + 1)
                p["in_date"] = p["in_date"].isoformat()
                p.pop("until")
                trades.append(p)
                del pos[sym]
        # 2. signals on today's close, bought at the next session's open
        sigs = []
        for sym, days in charts.items():
            if sym in pos or d not in days:
                continue
            i = index_of[sym][d]
            if i < 50 or i + 1 >= len(series[sym]):
                continue
            hist = [days[x] for x in series[sym][i - 50:i + 1]]
            closes = [b["c"] for b in hist]
            c = closes[-1]
            s20 = sum(closes[-20:]) / 20.0
            prev20 = sum(closes[-21:-1]) / 20.0
            if opts.setup == "breakout":
                hit = c > max(closes[-21:-1])
                strength = c / max(closes[-21:-1])
            else:
                hit = closes[-2] < prev20 and c > s20
                strength = c / s20
            if not hit:
                continue
            tr = trend_of(closes[:-1], c)
            if opts.trend and tr != "up":
                continue
            sigs.append((strength, sym, i, tr))
        sigs.sort(reverse=True)
        for strength, sym, i, tr in sigs:
            if len(pos) >= max_open:
                break
            nxt = series[sym][i + 1]
            bar = charts[sym][nxt]
            entry = round(bar["o"], 2)
            low = min(charts[sym][x]["l"] for x in series[sym][i - 9:i + 1])
            stop = float(ex.to_tick(ex.D(round(low, 2)) - ex.nse_tick(ex.D(round(low, 2)))))
            if entry <= stop:
                continue
            try:
                c = ex.compute(entry, "price", ex.D(str(stop)), "r", ex.D(str(opts.target_r)))
            except ex.PlanError:
                continue
            plan = {"symbol": sym, "side": "buy", "entry": entry, "stop": float(c["stop"]),
                    "target": float(c["target"]), "product": "delivery"}
            in_use = sum(p["cost"] for p in pos.values())
            qty, risk = size_it(plan, cfg, budget - in_use, opts.min_order)
            if not qty:
                continue
            j = min(i + 1 + opts.hold_days - 1, len(series[sym]) - 1)
            pos[sym] = {"symbol": sym, "signal_date": d.isoformat(), "in_date": nxt, "entry": entry,
                        "stop": plan["stop"], "target": plan["target"], "qty": qty, "cost": round(qty * entry, 2),
                        "risk": risk, "trend": tr, "until": series[sym][j]}
    still = [dict(p, in_date=p["in_date"].isoformat(), until=p["until"].isoformat()) for p in pos.values()]
    return trades, still


def load_swing(symbols, opts):
    charts = {}
    rng = "%dy" % max(1, min(10, opts.years + 1))
    for sym in symbols:
        doc = fetch(sym, "1d", rng, opts.offline, opts.save)
        if doc:
            charts[sym] = daily(doc)
        if not opts.offline:
            time.sleep(0.2)
    return charts


# ---------------------------------------------------------------- the numbers

def stats(trades, by_day=None):
    n = len(trades)
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [t["net"] for t in trades if t["net"] <= 0]
    net = round(sum(t["net"] for t in trades), 2)
    gross = round(sum(t["gross"] for t in trades), 2)
    fees = round(sum(t["charges"] for t in trades), 2)
    eq, peak, dd = 0.0, 0.0, 0.0
    steps = [r["net"] for r in by_day] if by_day is not None else [t["net"] for t in trades]
    for x in steps:
        eq += x
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    rs = [t["r"] for t in trades if t.get("r") is not None]
    return {"trades": n, "won": len(wins), "win_rate": round(100.0 * len(wins) / n, 1) if n else None,
            "net": net, "gross": gross, "charges": fees,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "per_trade": round(net / n, 2) if n else None,
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
            "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
            "max_drawdown": round(dd, 2)}


def inr(x, sign=False):
    if x is None:
        return "-"
    neg = x < 0
    whole, frac = ("%.2f" % abs(x)).split(".")
    head, tail = whole[:-3], whole[-3:]
    if head:
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        parts.insert(0, head)
        tail = ",".join(p for p in parts if p) + "," + tail
    s = "Rs %s.%s" % (tail, frac)
    return ("-" if neg else ("+" if sign and x > 0 else "")) + s


def summary_lines(s):
    if not s["trades"]:
        return ["  No trades."]
    pf = s["profit_factor"]
    return ["  Trades %d | won %d (%s%%) | before charges %s | charges %s | after charges %s"
            % (s["trades"], s["won"], s["win_rate"], inr(s["gross"], True), inr(s["charges"]), inr(s["net"], True)),
            "  Average win %s | average loss %s | per trade %s | average R %s | profit factor %s"
            % (inr(s["avg_win"], True), inr(s["avg_loss"]), inr(s["per_trade"], True),
               "-" if s["avg_r"] is None else "%+.2f" % s["avg_r"], "-" if pf is None else "%.2f" % pf),
            "  Worst drop from a high point (max drawdown): %s" % inr(s["max_drawdown"])]


def verdict(s, min_trades):
    if s["trades"] < min_trades:
        return ("Too few trades (%d) to judge: aim for %d or more before trusting the result either way."
                % (s["trades"], min_trades))
    if s["net"] > 0 and (s["profit_factor"] or 0) >= 1.2:
        return "Positive after charges over %d trades. Keep paper trading it to confirm before real money." % s["trades"]
    if s["net"] > 0:
        return "Barely positive after charges: one bad week could erase it."
    return "Lost money after charges over %d trades: do not trade these rules with real money as they are." % s["trades"]


# ---------------------------------------------------------------- commands

VARIANTS = [("as built", {}), ("+ daily trend", {"trend": True}),
            ("+ trend + Nifty above its open", {"trend": True, "index_filter": True}),
            ("+ trend + Nifty + min order Rs 3,000", {"trend": True, "index_filter": True, "min_order": 3000.0})]
SWING_VARIANTS = [("as built", {}), ("+ daily trend", {"trend": True}),
                  ("+ trend + min order Rs 3,000", {"trend": True, "min_order": 3000.0})]


def _opts(base, **kw):
    o = argparse.Namespace(**vars(base))
    for k, v in kw.items():
        setattr(o, k, v)
    return o


def symbols_of(a):
    if a.symbols:
        return [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    return read_universe(a.universe or DEFAULT_UNIVERSE)


def config_of(a):
    return rules_from(size.load_config(a.config) if a.config and os.path.exists(a.config) else {})


def cmd_orb(a):
    cfg = config_of(a)
    syms = symbols_of(a)
    if not a.json:
        print("Fetching 5-minute and daily bars for %d symbols and the Nifty 50..." % len(syms))
    charts, index = load_orb(syms, a)
    if not charts:
        raise BacktestError("no charts: check the symbols or the network")
    all_days = sorted({d for bars, _ in charts.values() for d in bars if ex.session(d)})
    all_days = [d for d in all_days if (not a.start or d >= a.start) and (not a.end or d <= a.end)]
    days = all_days[-a.days:] if a.days else all_days
    if not days:
        raise BacktestError("no sessions in that range")
    variants = VARIANTS if a.compare else [("your rules", {})]
    out = {"kind": "orb", "from": days[0].isoformat(), "to": days[-1].isoformat(), "sessions": len(days),
           "symbols": len(charts), "variants": []}
    for name, kw in variants:
        o = _opts(a, **kw)
        rows, trades = run_orb(charts, index, cfg, o, days)
        out["variants"].append({"name": name, "filters": kw, "stats": stats(trades, rows), "days": rows,
                                "trades": trades})
    return out


def cmd_swing(a):
    cfg = config_of(a)
    syms = symbols_of(a)
    if not a.json:
        print("Fetching %d years of daily bars for %d symbols..." % (a.years, len(syms)))
    charts = load_swing(syms, a)
    if not charts:
        raise BacktestError("no charts: check the symbols or the network")
    last = max(max(d) for d in charts.values())
    end = a.end or last
    start = a.start or (end - datetime.timedelta(days=int(365.25 * a.years)))
    variants = SWING_VARIANTS if a.compare else [("your rules", {})]
    out = {"kind": "swing", "setup": a.setup, "from": start.isoformat(), "to": end.isoformat(),
           "symbols": len(charts), "variants": []}
    for name, kw in variants:
        o = _opts(a, **kw)
        trades, still = run_swing(charts, cfg, o, start, end)
        out["variants"].append({"name": name, "filters": kw, "stats": stats(trades), "trades": trades,
                                "still_open": still})
    return out


def report(out, a):
    lines = []
    if out["kind"] == "orb":
        lines.append("Backtest: opening-range breakout (intraday), %s to %s, %d sessions, %d stocks"
                     % (out["from"], out["to"], out["sessions"], out["symbols"]))
        lines.append("Range 9:15 to 9:30 | entry on the first 5-minute close above it | stop %s | target %sR | "
                     "flat by 15:15 | Groww intraday charges" % ("range middle" if a.stop == "or_mid" else "range low",
                                                                 ("%g" % a.target_r)))
        min_trades = 40
    else:
        lines.append("Backtest: delivery swing (%s), %s to %s, %d stocks"
                     % ("20-day closing-high breakout" if out["setup"] == "breakout" else "reclaimed the 20-day average",
                        out["from"], out["to"], out["symbols"]))
        lines.append("Bought at the next open | stop under the 10-day low | target %sR | sold after %d trading "
                     "days | gaps sell at the open | Groww delivery charges" % (("%g" % a.target_r), a.hold_days))
        min_trades = 30
    for v in out["variants"]:
        lines.append("")
        lines.append("%s:" % (v["name"][:1].upper() + v["name"][1:]))
        lines += summary_lines(v["stats"])
        if out["kind"] == "orb" and len(out["variants"]) == 1 and a.verbose:
            for r in v["days"]:
                lines.append("    %s  %d trade%s  %s" % (r["date"], r["trades"], "" if r["trades"] == 1 else "s",
                                                    inr(r["net"], True)))
        if a.verbose:
            for t in v["trades"]:
                if out["kind"] == "orb":
                    lines.append("    %s %s %-14s %3d @ %s -> %s (%s %s)  %s"
                                 % (t["date"], hhmm(t["in_m"]), t["symbol"], t["qty"], t["entry"], t["exit"],
                                    t["why"], hhmm(t["out_m"]), inr(t["net"], True)))
                else:
                    lines.append("    %s -> %s %-14s %3d @ %s -> %s (%s, %d days)  %s"
                                 % (t["in_date"], t["out_date"], t["symbol"], t["qty"], t["entry"], t["exit"],
                                    t["why"], t["days"], inr(t["net"], True)))
    if len(out["variants"]) > 1:
        best = max(out["variants"], key=lambda v: v["stats"]["net"])
        lines.append("")
        lines.append("Best here: %s (%s). Pick rules on many trades, not on one good stretch."
                     % (best["name"], inr(best["stats"]["net"], True)))
        lines.append(verdict(best["stats"], min_trades))
    else:
        lines.append("")
        lines.append(verdict(out["variants"][0]["stats"], min_trades))
    if out["kind"] == "orb":
        lines.append("Yahoo keeps about 60 days of 5-minute bars, so an intraday backtest covers about 3 months "
                     "at most; save the bars with --save each week to build a longer history.")
    lines.append("History, not a forecast: past results do not promise future ones. Not financial advice.")
    return "\n".join(lines)


def _date(text):
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a date like 2026-12-01, got %r" % text)


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Backtest your rules over past sessions, after charges (India, NSE).")
    sub = ap.add_subparsers(dest="cmd")
    for name, help_ in (("orb", "the intraday opening-range breakout on 5-minute bars"),
                        ("swing", "delivery swing trades on daily bars")):
        p = sub.add_parser(name, help=help_)
        g = p.add_mutually_exclusive_group()
        g.add_argument("--symbols", help="comma-separated tickers (default: the Nifty 50 list)")
        g.add_argument("--universe", help="a list file, one SYMBOL|Name a line")
        p.add_argument("--from", dest="start", type=_date, help="first date YYYY-MM-DD")
        p.add_argument("--to", dest="end", type=_date, help="last date YYYY-MM-DD")
        p.add_argument("--target", dest="target_r", type=float, default=2.0, help="target in R (default 2)")
        p.add_argument("--trend", action="store_true", help="only stocks with the daily trend")
        p.add_argument("--min-order", type=float, default=0.0, help="skip orders under this many rupees")
        p.add_argument("--compare", action="store_true", help="run the rules with and without each filter")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--offline", metavar="DIR", help="read DIR/SYMBOL.5m.json and SYMBOL.1d.json instead of Yahoo")
        p.add_argument("--save", metavar="DIR", help="also save the bars fetched, for --offline later")
        p.add_argument("--write", nargs="?", const="trader/backtest.json", metavar="PATH",
                       help="save the full result (default trader/backtest.json)")
        p.add_argument("--verbose", "-v", action="store_true", help="list every trade")
        p.add_argument("--json", action="store_true")
        if name == "orb":
            p.add_argument("--days", type=int, default=20, help="the last N sessions (default 20; 0 = all)")
            p.add_argument("--stop", choices=["or_mid", "or_low"], default="or_mid")
            p.add_argument("--index-filter", action="store_true", help="only while the Nifty 50 is above its open")
        else:
            p.add_argument("--years", type=int, default=2, help="years of history (default 2)")
            p.add_argument("--setup", choices=["breakout", "reclaim"], default="breakout")
            p.add_argument("--hold-days", type=int, default=10)
            p.set_defaults(index_filter=False)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    try:
        out = cmd_orb(a) if a.cmd == "orb" else cmd_swing(a)
    except BacktestError as e:
        print("backtest.py: %s" % e, file=sys.stderr)
        return 1
    if a.write:
        d = os.path.dirname(a.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, default=str)
    if a.json:
        print(json.dumps(out, indent=1, default=str))
    else:
        print(report(out, a))
    return 0


def main(argv=None):
    return _main(argv)


if __name__ == "__main__":
    sys.exit(main())
