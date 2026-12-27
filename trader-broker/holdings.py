#!/usr/bin/env python3
"""Delivery holdings (trader-broker): the trades you bought to hold for days.

India mode, by hand. A delivery (CNC) trade is bought one day and sold on a later one, so it
outlives the day's trade sheet. This keeps the list in trader/holdings.json and checks each one
on its daily bars:

  add SYMBOL     record a delivery buy you placed in the app (the plan and the sheet fill in the
                 stop, the target and the sell-by day; --price is your fill)
  list           what you hold, with the stop, the target and the sell-by day
  check          for each holding: the stop or the target hit, time to sell, or where the stop
                 belongs now (breakeven at 1R, trailing from 2R, on daily closes), and the profit
                 or loss so far after charges
  move SYMBOL    you moved the GTT stop-loss in the app: record the new stop
  close SYMBOL   you sold: record the price, the profit or loss after Groww's delivery charges
  risk           a risk X-ray of everything you hold (also holdings bought outside this system,
                 with --add SYMBOL:QTY): how much each one moves, its share of the portfolio's
                 risk, which ones move together, the typical and the worst day in rupees, and the
                 loss if every stop is hit

Nothing is sent to any broker: every buy, sell and stop is yours to place in the app.
Python 3.8+, standard library only. Education and tooling, not financial advice.
"""

import argparse
import datetime
import importlib.util
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join("trader", "holdings.json")
IST = datetime.timedelta(hours=5, minutes=30)
UA = "Mozilla/5.0 (day-trader-skill holdings)"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=6mo&interval=1d"

# Groww delivery (CNC) charges, as in trader-budget/size.py: brokerage 0.1 % or Rs 20 an order,
# whichever is lower; STT 0.1 % on the buy and the sell; NSE transaction charge 0.00297 %; SEBI
# 0.0001 %; stamp duty 0.015 % on the buy; DP charge on a sell of Groww Rs 16.50 (waived under
# Rs 100) + CDSL Rs 3.50; GST 18 % on brokerage,
# transaction, SEBI and DP. The contract note is the final word.
DELIVERY = {"brokerage_pct": 0.1, "brokerage_max": 20.0, "stt_buy_pct": 0.1, "stt_sell_pct": 0.1,
            "exchange_pct": 0.00297, "sebi_pct": 0.0001, "stamp_buy_pct": 0.015, "gst_pct": 18.0, "dp_broker": 16.5, "dp_depository": 3.5, "dp_waive_below": 100.0}


class HoldingsError(Exception):
    pass


def _load(path, name):
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def exit_module():
    """trader-exit/exit.py, for its trailing-stop rule and the NSE tick grid."""
    os.environ.setdefault("TRADER_MARKET", "IN")
    return _load(os.path.join(os.path.dirname(HERE), "trader-exit", "exit.py"), "trader_exit_for_holdings")


# ---------------------------------------------------------------- small helpers

def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def inr(x, sign=False):
    """Rupees in Indian digit grouping: 1234567.5 -> Rs 12,34,567.50."""
    x = float(x)
    neg = x < 0
    whole, frac = ("%.2f" % abs(x)).split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    s = "\u20b9" + whole + ("." + frac if frac != "00" else "")
    return ("-" if neg else ("+" if sign and x > 0 else "")) + s


def p2(x):
    return "%.2f" % float(x)


def parse_now(text):
    """(utc now, IST date). --now takes India time: "2026-12-22 15:00" or a date."""
    if not text:
        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)
        return utc, (utc + IST).date()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            local = datetime.datetime.strptime(text.strip(), fmt)
            return local - IST, local.date()
        except ValueError:
            pass
    raise HoldingsError('--now wants India time, "YYYY-MM-DD HH:MM" or "YYYY-MM-DD"')


def read(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except ValueError as e:
        raise HoldingsError("%s is not valid JSON: %s" % (path, e))


def write(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def load_book(path):
    doc = read(path, {"open": [], "closed": []}) or {}
    doc.setdefault("open", [])
    doc.setdefault("closed", [])
    return doc


def find(book, sym):
    sym = sym.upper()
    for h in book["open"]:
        if str(h.get("symbol", "")).upper() == sym:
            return h
    raise HoldingsError("no open holding of %s in %s: holdings.py list shows what you hold" % (sym, PATH))


def norm(sym):
    s = sym.strip().upper()
    return s if s.endswith((".NS", ".BO")) else s + ".NS"


def dp_charge(sell_value, rates):
    """The depository (DP) charge on a delivery sell, before GST: Groww's part (Rs 16.50) is waived
    when the sell is under Rs 100; CDSL's part (Rs 3.50) is not. Intraday tables have none."""
    broker = rates.get("dp_broker", 0.0)
    if sell_value < rates.get("dp_waive_below", 0.0):
        broker = 0.0
    return broker + rates.get("dp_depository", 0.0)


def charges(qty, buy, sell, rates=DELIVERY):
    """Round-trip delivery charges for qty bought at buy and sold at sell (2 decimals)."""
    bv, sv = qty * float(buy), qty * float(sell)
    cap = rates.get("brokerage_max") or float("inf")
    brokerage = min(cap, bv * rates["brokerage_pct"] / 100.0) + min(cap, sv * rates["brokerage_pct"] / 100.0)
    stt = (bv * rates["stt_buy_pct"] + sv * rates["stt_sell_pct"]) / 100.0
    exchange = (bv + sv) * rates["exchange_pct"] / 100.0
    sebi = (bv + sv) * rates["sebi_pct"] / 100.0
    stamp = bv * rates["stamp_buy_pct"] / 100.0
    dp = dp_charge(sv, rates)
    gst = (brokerage + exchange + sebi + dp) * rates["gst_pct"] / 100.0
    return round(brokerage + stt + exchange + sebi + stamp + dp + gst, 2)


def trading_days_between(a, b, holidays=()):
    """Trading days after a, up to and including b (weekends and holidays left out)."""
    n, d = 0, a
    while d < b:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in holidays:
            n += 1
    return n


# ---------------------------------------------------------------- daily bars

def daily_bars(sym, offline=None):
    """[{date, h, l, c}] from a Yahoo v8 daily chart (live, a file, or a folder of SYMBOL.json)."""
    if offline:
        path = os.path.join(offline, sym + ".json") if os.path.isdir(offline) else offline
        if not os.path.exists(path):
            raise HoldingsError("no offline chart %s" % path)
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    else:
        req = urllib.request.Request(CHART % sym, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # network trouble is one plain line, not a traceback
            raise HoldingsError("could not fetch %s's daily chart from Yahoo: %s" % (sym, e))
    try:
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        ts = res["timestamp"]
    except (KeyError, IndexError, TypeError):
        raise HoldingsError("Yahoo returned something unexpected for %s" % sym)
    out = {}
    for i, t in enumerate(ts):
        c = q["close"][i] if i < len(q.get("close") or []) else None
        if t is None or c is None:
            continue
        h = (q.get("high") or [None] * len(ts))[i]
        lo = (q.get("low") or [None] * len(ts))[i]
        d = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(t)) + IST).date()
        out[d] = {"date": d, "t": int(t), "h": float(h if h is not None else c), "l": float(lo if lo is not None else c),
                  "c": float(c)}
    return [out[k] for k in sorted(out)]


# ---------------------------------------------------------------- the check (pure)

def assess(h, bars, today, ex=None):
    """One holding + its daily bars -> what to do now (a dict). Pure: no files, no network."""
    buy = datetime.date.fromisoformat(h["date"])
    qty, price = float(h["qty"]), float(h["price"])
    stop, target = float(h["stop"]), _f(h.get("target"))
    after = [b for b in bars if buy < b["date"] <= today]
    upto = [b for b in bars if b["date"] <= today]
    last = upto[-1]["c"] if upto else price
    out = {"symbol": h["symbol"], "last": round(last, 2), "date": today.isoformat(),
           "pnl": round((last - price) * qty, 2)}
    out["pnl_net"] = round(out["pnl"] - charges(qty, price, last), 2)
    for b in after:
        if b["l"] <= stop:
            out.update(state="stop", day=b["date"].isoformat(), at=stop, short="stop hit %s" % b["date"],
                       action="STOP HIT on %s: if your GTT stop-loss was in, you sold at about %s. "
                              "Record it: holdings.py close %s --price %s" % (b["date"], p2(stop), h["symbol"], p2(stop)))
            return out
        if target is not None and b["h"] >= target:
            out.update(state="target", day=b["date"].isoformat(), at=target, short="target hit %s" % b["date"],
                       action="TARGET HIT on %s: if your GTT target was in, you sold at %s. "
                              "Record it: holdings.py close %s --price %s" % (b["date"], p2(target), h["symbol"], p2(target)))
            return out
    until = datetime.date.fromisoformat(h["hold_until"]) if h.get("hold_until") else None
    if until and today >= until:
        out.update(state="time", short="SELL TODAY (sell-by day)", action="SELL TODAY: the sell-by day %s has come and neither the stop nor the "
                                         "target hit. Sell %s in the app, then holdings.py close %s --price FILL"
                                         % (until, int(qty), h["symbol"]))
        return out
    out["state"] = "hold"
    advice = None
    if ex is not None and after:
        orig = _f(h.get("stop_planned")) or stop
        idx = len([b for b in upto if b["date"] <= buy]) - 1   # the buy day: the ATR uses the days before too
        plan = {"entry": price, "stop": orig, "target": target, "entry_bar": idx if idx >= 0 else None,
                "trail_stop": stop}
        cost = ex.Decimal(str(round(charges(qty, price, price) / qty, 4)))
        try:
            advice = ex.trail_stop(plan, upto, None, cost)
        except Exception:  # advice only
            advice = None
    if advice and advice["move"]:
        new = float(advice["stop"])
        out.update(state="move", new_stop=new, short="MOVE THE STOP to %s" % p2(new),
                   action="MOVE THE STOP: modify the GTT stop-loss from %s to %s (%s). Then holdings.py move %s "
                          "--stop %s" % (p2(stop), p2(new), advice["why"], h["symbol"], p2(new)))
    else:
        left = trading_days_between(today, until) if until else None
        out["short"] = "hold" + ((", %d day%s left" % (left, "" if left == 1 else "s")) if until else "")
        out["action"] = "HOLD: stop %s%s%s." % (
            p2(stop), (", target %s" % p2(target)) if target else "",
            (", %d trading day%s to the sell-by day %s" % (left, "" if left == 1 else "s", until)) if until else "")
    return out


# ---------------------------------------------------------------- commands

def cmd_add(a):
    sym = norm(a.symbol)
    _, today = parse_now(a.now)
    plan = read(a.plan, {}) or {}
    if str(plan.get("symbol", "")).upper() != sym:
        plan = {}
    orders = read(a.orders, {}) or {}
    qty = a.qty
    for o in (orders.get("orders") if isinstance(orders, dict) else None) or []:
        if str(o.get("symbol", "")).upper() == sym and qty is None:
            qty = _f(o.get("qty"))
    stop = a.stop if a.stop is not None else _f(plan.get("stop"))
    target = a.target if a.target is not None else _f(plan.get("target"))
    until = a.until or plan.get("hold_until")
    price = a.price if a.price is not None else _f(plan.get("entry"))
    missing = [n for n, v in (("--qty", qty), ("--price", price), ("--stop", stop)) if v is None]
    if missing:
        raise HoldingsError("need %s: no delivery plan or order for %s says it" % (", ".join(missing), sym))
    if qty <= 0 or price <= 0 or stop <= 0:
        raise HoldingsError("qty, price and stop must be above 0")
    if stop >= price:
        raise HoldingsError("the stop %s must be under your buy price %s" % (p2(stop), p2(price)))
    book = load_book(a.file)
    if any(str(h.get("symbol", "")).upper() == sym for h in book["open"]):
        raise HoldingsError("%s is already open in %s: close it first, or move its stop" % (sym, a.file))
    h = {"symbol": sym, "qty": int(qty), "price": round(price, 2), "date": a.date or today.isoformat(),
         "stop": round(stop, 2), "stop_planned": round(stop, 2), "target": round(target, 2) if target else None,
         "hold_until": until, "setup": plan.get("setup") or "swing"}
    book["open"].append(h)
    write(a.file, book)
    risk = (price - stop) * h["qty"] + charges(h["qty"], price, stop)
    print("Recorded: bought %d %s at %s on %s (delivery). Stop %s%s%s." % (
        h["qty"], sym, p2(price), h["date"], p2(stop), (", target %s" % p2(target)) if target else "",
        (", sell by %s" % until) if until else ""))
    print("At risk if the stop fills: %s, charges included. Set the GTT stop-loss in the app if you have not."
          % inr(risk))
    return 0


def cmd_list(a):
    book = load_book(a.file)
    if not book["open"]:
        print("No delivery holdings open. After you buy one in the app: holdings.py add SYMBOL --price FILL")
    else:
        print("Delivery holdings (%d open):" % len(book["open"]))
        for h in book["open"]:
            print("  %-14s %4d @ %-9s since %s | stop %s | target %s | sell by %s" % (
                h["symbol"], int(h["qty"]), p2(h["price"]), h["date"], p2(h["stop"]),
                p2(h["target"]) if h.get("target") else "-", h.get("hold_until") or "-"))
    if book["closed"]:
        net = sum(_f(c.get("pnl_net")) or 0 for c in book["closed"])
        wins = len([c for c in book["closed"] if (_f(c.get("pnl_net")) or 0) > 0])
        print("Closed: %d trade%s, %d won, %s after charges in all." % (
            len(book["closed"]), "" if len(book["closed"]) == 1 else "s", wins, inr(net, sign=True)))
    return 0


def cmd_check(a):
    utc, today = parse_now(a.now)
    book = load_book(a.file)
    if not book["open"]:
        print("No delivery holdings open.")
        return 0
    ex = exit_module()
    rows = []
    for h in book["open"]:
        try:
            r = assess(h, daily_bars(h["symbol"], a.offline), today, ex)
        except HoldingsError as e:
            r = {"symbol": h["symbol"], "state": "error", "action": str(e)}
        h["last_check"] = {"at": utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "state": r.get("state"),
                           "action": r.get("short") or r.get("action", ""),
                           "detail": r.get("action", ""), "last": r.get("last"), "pnl_net": r.get("pnl_net"),
                           "new_stop": r.get("new_stop")}
        rows.append(r)
    write(a.file, book)
    if a.json:
        print(json.dumps(rows, indent=2, default=str))
        return 0
    print("Delivery holdings, %s (daily bars, Yahoo, delayed):" % today)
    for h, r in zip(book["open"], rows):
        if r.get("state") == "error":
            print("  %s: %s" % (r["symbol"], r["action"]))
            continue
        print("  %s %d @ %s, last %s: %s so far (%s after charges)" % (
            r["symbol"], int(h["qty"]), p2(h["price"]), p2(r["last"]), inr(r["pnl"], sign=True),
            inr(r["pnl_net"], sign=True)))
        print("    " + r["action"])
    print("Nothing was sent: change or sell in the app yourself. Not financial advice.")
    return 0


def cmd_move(a):
    book = load_book(a.file)
    h = find(book, norm(a.symbol))
    if a.stop <= float(h["stop"]) - 1e-9 and not a.lower:
        raise HoldingsError("%s is under the current stop %s: a stop only moves up (pass --lower if you really "
                            "mean it)" % (p2(a.stop), p2(h["stop"])))
    old = h["stop"]
    h["stop"] = round(a.stop, 2)
    write(a.file, book)
    print("%s stop moved from %s to %s. Make sure the GTT stop-loss in the app says the same." % (
        h["symbol"], p2(old), p2(a.stop)))
    return 0


def cmd_close(a):
    _, today = parse_now(a.now)
    book = load_book(a.file)
    h = find(book, norm(a.symbol))
    qty, buy = int(h["qty"]), float(h["price"])
    gross = round((a.price - buy) * qty, 2)
    fee = charges(qty, buy, a.price)
    net = round(gross - fee, 2)
    days = trading_days_between(datetime.date.fromisoformat(h["date"]), datetime.date.fromisoformat(a.date)
                                if a.date else today)
    risk = (buy - float(h.get("stop_planned") or h["stop"])) * qty
    c = dict(h, sold=round(a.price, 2), sold_on=a.date or today.isoformat(), days=days, pnl=gross,
             charges=fee, pnl_net=net, r=round(gross / risk, 2) if risk > 0 else None)
    c.pop("last_check", None)
    book["open"].remove(h)
    book["closed"].append(c)
    write(a.file, book)
    print("Closed %s: bought %d at %s on %s, sold at %s on %s (%d trading day%s)." % (
        h["symbol"], qty, p2(buy), h["date"], p2(a.price), c["sold_on"], days, "" if days == 1 else "s"))
    print("Result: %s before charges, %s charges, %s after them%s." % (
        inr(gross, sign=True), inr(fee), inr(net, sign=True), (" (%+.2fR)" % c["r"]) if c["r"] is not None else ""))
    print("Cancel any GTT still open for it in the app.")
    return 0



# ---------------------------------------------------------------- the risk X-ray (pure)

def _mean(xs):
    return sum(xs) / len(xs)


def _cov(a, b):
    ma, mb = _mean(a), _mean(b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (len(a) - 1)


def risk_xray(positions, closes, days=252):
    """positions: [{symbol, qty, stop?}]; closes: {symbol: {date: close}} -> the X-ray (a dict).

    Each holding's weight is its value today. Returns are daily close-to-close on the dates all
    holdings share. A holding's risk share is weight x Cov(its return, the portfolio's) / the
    portfolio's variance: the shares add up to 100 %, a holding that moves against the rest can
    have a negative share, and one that moves with everything can be bigger than its weight.
    History, not a forecast."""
    syms = [p["symbol"] for p in positions]
    common = sorted(set.intersection(*[set(closes[s]) for s in syms])) if syms else []
    if len(common) < 21:
        raise HoldingsError("the risk X-ray needs at least 21 shared trading days of prices; found %d"
                            % len(common))
    last = {s: closes[s][common[-1]] for s in syms}
    value = {p["symbol"]: float(p["qty"]) * last[p["symbol"]] for p in positions}
    total = sum(value.values())
    if total <= 0:
        raise HoldingsError("the holdings are worth nothing at the last prices")
    w = {s: value[s] / total for s in syms}
    rets = {s: [closes[s][b] / closes[s][a] - 1 for a, b in zip(common, common[1:])] for s in syms}
    port = [sum(w[s] * rets[s][i] for s in syms) for i in range(len(common) - 1)]
    var_p = _cov(port, port)
    sd_p = var_p ** 0.5
    rows = []
    for p in positions:
        s = p["symbol"]
        sd = _cov(rets[s], rets[s]) ** 0.5
        share = w[s] * _cov(rets[s], port) / var_p if var_p > 0 else None
        stop = _f(p.get("stop"))
        rows.append({"symbol": s, "qty": float(p["qty"]), "last": round(last[s], 2), "value": round(value[s], 2),
                     "weight_pct": round(100 * w[s], 1), "vol_pct": round(100 * sd * days ** 0.5, 1),
                     "risk_share_pct": round(100 * share, 1) if share is not None else None,
                     "loss_at_stop": round(max(0.0, last[s] - stop) * float(p["qty"]), 2) if stop else None})
    pairs = []
    for i, a in enumerate(syms):
        for b in syms[i + 1:]:
            sa, sb = _cov(rets[a], rets[a]) ** 0.5, _cov(rets[b], rets[b]) ** 0.5
            if sa > 0 and sb > 0:
                rho = _cov(rets[a], rets[b]) / (sa * sb)
                if rho >= 0.6:
                    pairs.append({"a": a, "b": b, "corr": round(rho, 2)})
    pairs.sort(key=lambda x: -x["corr"])
    worst_i = min(range(len(port)), key=lambda i: port[i])
    stops = [r["loss_at_stop"] for r in rows if r["loss_at_stop"] is not None]
    return {"as_of": common[-1].isoformat() if hasattr(common[-1], "isoformat") else str(common[-1]),
            "days": len(common), "value": round(total, 2), "holdings": rows,
            "vol_pct": round(100 * sd_p * days ** 0.5, 1), "typical_day": round(total * sd_p, 2),
            "worst_day": round(total * port[worst_i], 2), "worst_day_date": str(common[worst_i + 1]),
            "together": pairs, "loss_at_stops": round(sum(stops), 2) if stops else None,
            "without_stop": [r["symbol"] for r in rows if r["loss_at_stop"] is None]}


def xray_lines(x):
    out = ["Risk X-ray, prices to %s (%d trading days): %d holdings worth %s"
           % (x["as_of"], x["days"], len(x["holdings"]), inr(x["value"])), ""]
    out.append("  %-15s %10s %7s %9s %11s %13s" % ("", "value", "weight", "moves*", "risk share", "loss at stop"))
    for r in sorted(x["holdings"], key=lambda r: -(r["risk_share_pct"] or 0)):
        out.append("  %-15s %10s %6s%% %8s%% %10s%% %13s"
                   % (r["symbol"], inr(r["value"]), r["weight_pct"], r["vol_pct"],
                      "-" if r["risk_share_pct"] is None else r["risk_share_pct"],
                      "no stop" if r["loss_at_stop"] is None else inr(r["loss_at_stop"])))
    out.append("  * how much it swings in a year (annualised volatility)")
    out.append("")
    out.append("A typical day moves the whole portfolio about %s either way; the worst day in this stretch "
               "(%s) would be %s at today's sizes." % (inr(x["typical_day"]), x["worst_day_date"], inr(x["worst_day"])))
    top = max(x["holdings"], key=lambda r: r["risk_share_pct"] or 0)
    if (top["risk_share_pct"] or 0) >= 50 and len(x["holdings"]) > 1:
        out.append("%s alone is %s%% of the risk on %s%% of the money: the portfolio rises and falls with it."
                   % (top["symbol"], top["risk_share_pct"], top["weight_pct"]))
    for p in x["together"]:
        out.append("%s and %s move together (correlation %.2f): holding both is closer to one bigger bet than "
                   "two separate ones." % (p["a"], p["b"], p["corr"]))
    if x["loss_at_stops"] is not None:
        out.append("If every stop is hit: %s, before charges." % inr(-x["loss_at_stops"]))
    if x["without_stop"]:
        out.append("No stop on %s: the loss there has no limit. Decide where you would sell each one."
                   % ", ".join(x["without_stop"]))
    out.append("History, not a forecast. Not financial advice.")
    return out


def cmd_risk(a):
    book = load_book(a.file)
    positions = [{"symbol": h["symbol"], "qty": h["qty"], "stop": h.get("stop")} for h in book["open"]]
    for spec in a.add or []:
        parts = spec.split(":")
        if len(parts) not in (2, 3) or _f(parts[1]) is None or float(parts[1]) <= 0:
            raise HoldingsError("--add wants SYMBOL:QTY or SYMBOL:QTY:STOP, got %r" % spec)
        positions.append({"symbol": norm(parts[0]), "qty": float(parts[1]),
                          "stop": _f(parts[2]) if len(parts) == 3 else None})
    if not positions:
        raise HoldingsError("nothing to X-ray: no open holdings in %s; add others with --add SYMBOL:QTY" % a.file)
    closes = {}
    for p in positions:
        if p["symbol"] not in closes:
            closes[p["symbol"]] = {b["date"]: b["c"] for b in daily_bars(p["symbol"], a.offline)}
    x = risk_xray(positions, closes)
    if a.json:
        print(json.dumps(x, indent=2))
    else:
        print("\n".join(xray_lines(x)))
    return 0


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Delivery holdings (trader-broker): trades held for days, by hand.")
    ap.add_argument("--file", default=PATH, help="the holdings file (default trader/holdings.json)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("add", help="record a delivery buy you placed in the app")
    p.add_argument("symbol")
    p.add_argument("--price", type=float, help="your fill price (default: the plan's entry)")
    p.add_argument("--qty", type=float, help="shares (default: trader/orders.json)")
    p.add_argument("--stop", type=float)
    p.add_argument("--target", type=float)
    p.add_argument("--until", help="sell-by day YYYY-MM-DD (default: the plan's)")
    p.add_argument("--date", help="the buy day YYYY-MM-DD (default today)")
    p.add_argument("--plan", default=os.path.join("trader", "plan.json"))
    p.add_argument("--orders", default=os.path.join("trader", "orders.json"))
    p.add_argument("--now")
    p = sub.add_parser("list", help="what you hold")
    p = sub.add_parser("check", help="stop, target, sell-by and trailing stop for each holding")
    p.add_argument("--offline", metavar="PATH", help="a saved Yahoo daily chart, or a folder of SYMBOL.json")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("move", help="you moved the GTT stop-loss: record it")
    p.add_argument("symbol")
    p.add_argument("--stop", type=float, required=True)
    p.add_argument("--lower", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("close", help="you sold: record the price")
    p.add_argument("symbol")
    p.add_argument("--price", type=float, required=True)
    p.add_argument("--date", help="the sell day YYYY-MM-DD (default today)")
    p.add_argument("--now")
    p = sub.add_parser("risk", help="a risk X-ray of what you hold")
    p.add_argument("--add", action="append", metavar="SYMBOL:QTY[:STOP]",
                   help="a holding outside this system, e.g. SILVERBEES:7 (repeatable)")
    p.add_argument("--offline", metavar="PATH", help="a folder of SYMBOL.json daily charts")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"add": cmd_add, "list": cmd_list, "check": cmd_check, "move": cmd_move, "close": cmd_close,
                "risk": cmd_risk}[a.cmd](a)
    except HoldingsError as e:
        print("holdings.py: %s" % e, file=sys.stderr)
        return 1


def main(argv=None):
    return _main(argv)


if __name__ == "__main__":
    sys.exit(main())
