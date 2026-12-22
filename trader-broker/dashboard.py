#!/usr/bin/env python3
"""The trading day on one screen (trader-broker). Standard library only.

A live dashboard built from the files the other skills write in trader/:
where the day is (the NSE clock and the next phase), the eight steps of a
trade and which are done, your capital and today's loss limit, each trade to
place by hand (entry, stop-loss, target, rupees at risk, the risk check and
the Time Machine's odds), the scanner's watchlist, your alerts and today's log.

    python3 dashboard.py serve             # http://127.0.0.1:8765, refreshes itself
    python3 dashboard.py serve --open      # and open it in your browser
    python3 dashboard.py build             # one snapshot -> trader/dashboard.html

It only reads. It never places, sends or changes an order, and it listens on
127.0.0.1 only (your own computer). With `serve`, live prices for the trades on
the page come from Yahoo Finance (delayed); --no-prices turns that off.
"""

import argparse
import datetime
import importlib.util
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(path, name):
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ticket = _load(os.path.join(HERE, "ticket.py"), "trader_ticket_for_dashboard")
alerts = _load(os.path.join(os.path.dirname(HERE), "trader-alerts", "alerts.py"),
               "trader_alerts_for_dashboard")
holdmod = _load(os.path.join(HERE, "holdings.py"), "trader_holdings_for_dashboard")
exitplan = _load(os.path.join(os.path.dirname(HERE), "trader-exit", "exit.py"), "trader_exit_for_dashboard")
INDIA = bool(getattr(ticket, "INDIA", False))
OFFSET = datetime.timedelta(hours=5, minutes=30) if INDIA else None
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=5m"


# ---------------------------------------------------------------- reading trader/

def read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def local(utc):
    """naive UTC -> naive market time (IST in India, New York otherwise)."""
    if INDIA:
        return utc + OFFSET
    return ticket.to_eastern(utc).replace(tzinfo=None) if ticket else utc


def stamp_date(text):
    """An ISO UTC stamp ("2026-12-18T04:11:00Z") -> the market-time date, or None."""
    if not text:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return str(text)[:10]
    if t.tzinfo is not None:
        t = (t - t.utcoffset()).replace(tzinfo=None)
    return local(t).date().isoformat()


def file_date(doc, *keys):
    for k in keys:
        if doc and doc.get(k):
            v = str(doc[k])
            return v if len(v) == 10 else stamp_date(v)
    return None


def hm(text, default):
    try:
        h, m = str(text or default).split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        h, m = default.split(":")
        return int(h) * 60 + int(m)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- live prices (serve only)

_PRICE_CACHE = {}
_PRICE_LOCK = threading.Lock()


def live_chart(symbol, ttl=30):
    """Today's 5-minute chart from Yahoo (delayed), cached: the v8 JSON, or None."""
    now = time.time()
    with _PRICE_LOCK:
        hit = _PRICE_CACHE.get(symbol)
        if hit and now - hit[0] < ttl:
            return hit[1]
    doc = None
    try:
        req = urllib.request.Request(CHART_URL % urllib.parse.quote(symbol, safe=""),
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
    except Exception:  # a missing chart never breaks the page
        doc = None
    with _PRICE_LOCK:
        _PRICE_CACHE[symbol] = (now, doc)
    return doc


def day_bars(doc, day, until=None):
    """A Yahoo v8 chart -> [[HH:MM, open, high, low, close], ...] for one market date,
    up to `until` (a naive market time), and the latest price in it."""
    try:
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        stamps = res.get("timestamp") or []
    except (KeyError, IndexError, TypeError):
        return [], None
    out = []
    for i, t in enumerate(stamps):
        lt = local(datetime.datetime.fromtimestamp(t, datetime.timezone.utc).replace(tzinfo=None))
        if lt.date().isoformat() != day or (until is not None and lt > until):
            continue
        o, h, l, c = (_f((q.get(k) or [None] * len(stamps))[i]) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        out.append([lt.strftime("%H:%M"), round(o, 2), round(h, 2), round(l, 2), round(c, 2)])
    price = out[-1][4] if out else None
    meta = res.get("meta") or {}
    if until is None and _f(meta.get("regularMarketPrice")) is not None:
        price = _f(meta["regularMarketPrice"])
    return out, price


# ---------------------------------------------------------------- the data the page draws

STEPS = [
    ("scan", "Scan", "/trader-scanner", "stocks with a setup"),
    ("news", "News", "/trader-news", "what moved them"),
    ("entry", "Entry", "/trader-entry", "the trigger"),
    ("exit", "Exit plan", "/trader-exit", "stop-loss + target"),
    ("replay", "Time Machine", "/trader-timemachine", "the odds"),
    ("size", "Size", "/trader-budget", "shares for your rupees"),
    ("risk", "Risk check", "/trader-risk", "PASS or BLOCK"),
    ("place", "Place by hand", "/trader-broker", "in the Groww app"),
]


def _real_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def trail_advice(t, plan, orders):
    """trader-exit's trailing-stop rule on the bars drawn: where the stop-loss belongs now."""
    if exitplan is None or not t.get("bars") or not t.get("entry") or not t.get("stop"):
        return None
    p = dict(plan) if str(plan.get("symbol", "")).upper() == t["symbol"] else {}
    p.update({"entry": t["fill"] or t["entry"], "stop": t["stop"], "target": t["target"]})
    first = 9 * 60 + 15 if INDIA else 9 * 60 + 30
    bars = []
    for b in t["bars"]:
        hh, mm = (int(x) for x in b[0].split(":"))
        bars.append({"slot": (hh * 60 + mm - first) // 5, "h": b[2], "l": b[3], "c": b[4]})
    eb = p.get("entry_bar")
    if eb is not None:
        bars = [b for b in bars if b["slot"] > int(eb)]
        p["entry_bar"] = None
    cost = 0
    for o in orders:
        op = o.get("plan") or {}
        if str(o.get("symbol", "")).upper() == t["symbol"] and _f(op.get("charges_at_stop")) and _f(o.get("qty")):
            cost = _f(op["charges_at_stop"]) / _f(o["qty"])
    try:
        a = exitplan.trail_stop(p, bars, p.get("trail_stop"), exitplan.Decimal(str(round(cost, 4))))
    except Exception:  # advice only: a bad plan must not take the page down
        return None
    return {"stage": a["stage"], "stop": float(a["stop"]), "was": float(a.get("was") or t["stop"]),
            "move": bool(a["move"]), "why": a["why"], "hit": bool(a.get("hit")),
            "target_reached": bool(a.get("target_reached")), "r_best": float(a["r_best"]) if a.get("r_best") is not None else None}


def collect(root="trader", now_utc=None, prices=True):
    pinned = now_utc is not None  # a pretend time (--now): no bars after it
    now_utc = now_utc or _real_now()
    now_l = local(now_utc)
    today = now_l.date().isoformat()
    cfg = read(os.path.join(root, "config.json")) or {}
    budget = _f(cfg.get("budget"))
    lim = (lambda n: ticket._lim(cfg, n)) if ticket else (lambda n: None)
    per_trade, per_day = lim("max_loss_per_trade"), lim("max_daily_loss")
    max_trades = cfg.get("max_trades_per_day") or 3
    flat_by = cfg.get("flat_by") or ("15:15" if INDIA else "15:55")

    open_m, close_m = (555, 930) if INDIA else (570, 960)
    first_m = hm(cfg.get("no_entries_before"), "09:30" if INDIA else "09:45")
    last_m = hm(cfg.get("no_entries_after"), "14:45" if INDIA else "15:30")
    flat_m = hm(flat_by, flat_by)
    trading, holiday = True, None
    if alerts:
        d = now_l.date()
        trading, why = alerts.trading_day(d)
        holiday = (why.split(": ", 1)[-1] if why else None) if not trading else None

    # the files
    wl = read(os.path.join(root, "watchlist.json")) or {}
    news = read(os.path.join(root, "state", "news.json"))
    ent = read(os.path.join(root, "entry.json")) or {}
    plan = read(os.path.join(root, "plan.json")) or {}
    tm = read(os.path.join(root, "timemachine.json")) or {}
    odoc = read(os.path.join(root, "orders.json")) or {}
    risk = read(os.path.join(root, "state", "risk.json"))
    state = read(os.path.join(root, "state", "broker.json")) or {}
    rules = (read(os.path.join(root, "alerts.json")) or {}).get("rules", [])
    astate = read(os.path.join(root, "state", "alerts.json")) or {}
    news_day = None
    if news is not None:
        try:
            mt = os.path.getmtime(os.path.join(root, "state", "news.json"))
            news_day = local(datetime.datetime.fromtimestamp(mt, datetime.timezone.utc)
                             .replace(tzinfo=None)).date().isoformat()
        except OSError:
            pass
    days = {"scan": file_date(wl, "created_at"), "news": news_day,
            "entry": file_date(ent, "date", "checked_at"), "exit": file_date(plan, "date", "created_at"),
            "replay": file_date(tm, "created_at"), "size": file_date(odoc, "created_at"),
            "risk": file_date(risk or {}, "date")}
    records = [r for r in state.get("orders", []) if r.get("date") == today]
    taken = [r for r in (ticket._today_records(state, today) if ticket else [])
             if r.get("kind", "entry") == "entry"]
    days["place"] = today if taken else None
    steps = []
    for key, label, skill, what in STEPS:
        steps.append({"key": key, "label": label, "skill": skill, "what": what,
                      "done": days.get(key) == today, "last": days.get(key)})

    # the trades
    orders = odoc.get("orders", []) if isinstance(odoc, dict) else []
    trades = []
    mc = tm.get("mc") or {}
    tm_symbol = ((tm.get("plan") or {}).get("symbol") or plan.get("symbol") or "").upper()
    for i, o in enumerate(orders, 1):
        sym = str(o.get("symbol", "")).upper()
        p = o.get("plan") or {}
        entry = _f(o.get("limit_price")) or _f(p.get("entry"))
        stop = _f(o.get("stop_loss_stop_price")) or _f(p.get("stop"))
        target = _f(o.get("take_profit_limit_price")) or _f(p.get("target"))
        q = _f(o.get("qty"))
        loss = ticket.max_loss(o)[0] if ticket else _f(p.get("max_loss"))
        ready, label, rv = (ticket.status_of(o, risk, state, today) if ticket else (False, "", None))
        rec = ticket.latest(state, ticket.fingerprint(o), today) if ticket else None
        t = {"index": i, "symbol": sym, "side": str(o.get("side", "")).upper(), "qty": q,
             "type": str(o.get("type", "market")), "entry": entry, "stop": stop, "target": target,
             "capital": round(q * entry, 2) if q and entry else None, "risk": loss,
             "reward": round(abs(target - entry) * q, 2) if q and entry and target else None,
             "rr": round(abs(target - entry) / abs(entry - stop), 2) if entry and stop and target
             and entry != stop else None,
             "verdict": (rv or {}).get("verdict") or "NOT CHECKED",
             "reasons": (rv or {}).get("reasons", []), "status": (rec or {}).get("status"),
             "label": label, "why": o.get("why", ""), "setup": p.get("setup"),
             "entry_time": p.get("entry_time"), "price": None, "odds": None, "bars": [],
             "or": (plan.get("opening_range") if str(plan.get("symbol", "")).upper() == sym else None),
             "fill": None}
        if mc and sym == tm_symbol:
            t["odds"] = {"target": mc.get("p_target"), "stop": mc.get("p_stop"),
                         "neither": mc.get("p_neither"), "verdict": tm.get("verdict"),
                         "replays": mc.get("replays"), "sessions": (tm.get("history") or {}).get("sessions")}
        trades.append(t)
    pdoc = read(os.path.join(root, "prices.json")) or {}
    filed = pdoc.get("prices", {}) if isinstance(pdoc, dict) else {}
    for t in trades:
        doc = live_chart(t["symbol"]) if prices else None
        if doc is None:  # a saved chart: trader/charts/SYMBOL.json (Yahoo v8), e.g. for a snapshot
            doc = read(os.path.join(root, "charts", t["symbol"] + ".json"))
        if doc is not None:
            t["bars"], t["price"] = day_bars(doc, today, now_l if (pinned or not prices) else None)
        if t["price"] is None and _f(filed.get(t["symbol"])) is not None:
            t["price"] = _f(filed[t["symbol"]])
        rec = None
        for r in state.get("orders", []):
            if r.get("date") == today and r.get("symbol") == t["symbol"] and r.get("filled_price"):
                rec = r
        t["fill"] = _f((rec or {}).get("filled_price")) or (t["entry"] if t["status"] in ("placed", "filled") else None)
        if t["fill"] and t["price"] and t["qty"] and t["status"] in ("placed", "filled"):
            sign = 1 if t["side"] == "BUY" else -1
            t["pnl"] = round(sign * (t["price"] - t["fill"]) * t["qty"], 2)
        if t["status"] in ("placed", "filled") and t["side"] == "BUY":
            t["trail"] = trail_advice(t, plan, orders)
    if days["size"] != today:
        for t in trades:
            t["stale"] = days["size"]

    used = sum(_f(r.get("max_loss")) or 0 for r in taken)
    hits = []
    for h in (wl.get("hits") or [])[:12]:
        hits.append({"symbol": h.get("symbol"), "setups": h.get("setups") or [],
                     "price": _f(h.get("price") or h.get("trigger") or h.get("close")),
                     "rsi": _f(h.get("rsi")), "time": h.get("time")})
    rung = astate.get("rung") or {}
    alert_rows = []
    for r in rules:
        if r.get("date") and r["date"] != today:
            continue
        alert_rows.append({"symbol": r.get("symbol"), "type": r.get("type"),
                           "price": _f(r.get("price")), "at": r.get("at"),
                           "label": r.get("label") or r.get("note") or "",
                           "rang": stamp_date(rung.get(r.get("id"))) == today if rung.get(r.get("id")) else False})
    log = [{"at": (r.get("at") or "")[11:16], "symbol": r.get("symbol"), "side": r.get("side"),
            "qty": r.get("qty"), "status": r.get("status"), "risk": _f(r.get("max_loss"))}
           for r in records]
    return {
        "market": "IN" if INDIA else "US", "tz": "IST" if INDIA else "ET",
        "now": now_l.strftime("%Y-%m-%dT%H:%M:%S"), "today": today,
        "trading_day": trading, "holiday": holiday,
        "clock": {"open": open_m, "first": first_m, "last": last_m, "flat": flat_m, "close": close_m},
        "capital": {"budget": budget, "per_trade": per_trade, "per_day": per_day,
                    "max_trades": max_trades, "taken": len(taken), "at_risk": round(used, 2),
                    "in_trades": round(sum(t["capital"] or 0 for t in trades
                                           if t["status"] in ("approved", "placed", "filled")), 2),
                    "pnl": round(sum(t.get("pnl") or 0 for t in trades), 2)
                    if any(t.get("pnl") is not None for t in trades) else None},
        "broker": str(cfg.get("broker", getattr(ticket, "DEFAULT_BROKER", "manual"))).lower(),
        "steps": steps, "trades": trades,
        "watchlist": {"as_of": wl.get("as_of"), "mode": wl.get("mode"), "hits": hits,
                      "count": len(wl.get("hits") or [])},
        "alerts": alert_rows, "log": log,
        "flat_by": flat_by,
        "holdings": holdings_rows(root, prices),
    }


def holdings_rows(root, prices=True):
    """Open delivery holdings (trader/holdings.json) with the price now and the result after charges."""
    doc = read(os.path.join(root, "holdings.json")) or {}
    rows = []
    for h in doc.get("open", []) if isinstance(doc, dict) else []:
        if not isinstance(h, dict) or _f(h.get("qty")) is None or _f(h.get("price")) is None:
            continue
        chk = h.get("last_check") or {}
        price = None
        if prices:
            ch = live_chart(h["symbol"])
            if ch is not None:
                try:
                    price = _f(ch["chart"]["result"][0]["meta"].get("regularMarketPrice"))
                except (KeyError, IndexError, TypeError):
                    price = None
        if price is None:
            price = _f(chk.get("last"))
        qty, buy = _f(h["qty"]), _f(h["price"])
        row = {"symbol": h["symbol"], "qty": qty, "price": buy, "date": h.get("date"), "stop": _f(h.get("stop")),
               "target": _f(h.get("target")), "hold_until": h.get("hold_until"), "now": price,
               "action": chk.get("action") or "run holdings.py check", "checked": chk.get("at")}
        if price is not None:
            row["pnl"] = round((price - buy) * qty, 2)
            fee = holdmod.charges(qty, buy, price) if holdmod else 0.0
            row["pnl_net"] = round(row["pnl"] - fee, 2)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- the page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Today's trades</title>
<meta name="claude:search" content="A live day-trading dashboard for the NSE. It shows where the market day is, the steps of a trade, each trade to place by hand on an intraday chart with its stop-loss, entry and target, the rupees at risk, capital and daily loss limits, a watchlist and alerts. A control-room style trading cockpit.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@600;700&family=Inter:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{color-scheme:light dark;
--bg:light-dark(#d5dbe0,#16191c);--panel:light-dark(#ffffff,#1e2226);--sunk:light-dark(#eef1f3,#15181b);
--ink:light-dark(#0b0d0f,#f2f4f6);--mute:light-dark(#56606a,#9aa4ae);--line:light-dark(#c3cad1,#2d3339);
--red:#e8251a;--rbg:light-dark(#0b0d0f,#262c32);--rink:#f2f4f6;--green:light-dark(#0a8a1f,#2fc04a);--amber:light-dark(#a86f00,#f4b223);--steel:light-dark(#d5dbe0,#2b3136)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;overflow-x:clip}
h1,h2,.big,.read b{font-family:"Inter Tight",Inter,system-ui,sans-serif;font-weight:600;letter-spacing:-.01em}
h1{font-size:clamp(30px,4vw,44px);line-height:1.05;margin:0}
h2{font-size:22px;line-height:1.1;margin:0 0 14px}
.band{padding:clamp(18px,3vw,34px) max(4vw,16px)}
.wrap{max-width:1240px;margin:0 auto}
.num{font-variant-numeric:tabular-nums}
.mute{color:var(--mute)}
header{display:flex;align-items:flex-end;gap:16px 24px;flex-wrap:wrap}
header .sub{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:8px;color:var(--mute)}
.pill{display:inline-flex;align-items:center;gap:8px;padding:4px 12px;border-radius:999px;background:var(--panel);font-weight:600;font-size:14px;color:var(--ink)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--mute)}
.open .dot{background:var(--green);animation:ping 1.8s infinite}
@keyframes ping{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--green) 60%,transparent)}80%,100%{box-shadow:0 0 0 9px transparent}}
.clock{margin-left:auto;text-align:right}
.clock b{display:block;font:600 clamp(30px,4vw,44px)/1 "Inter Tight",Inter,sans-serif;font-variant-numeric:tabular-nums}
.hero{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,6fr);gap:14px;margin-top:22px}
@media(max-width:900px){.hero{grid-template-columns:minmax(0,1fr)}}
.panel{background:var(--panel);border-radius:14px;padding:18px 20px}
.read{display:flex;flex-direction:column;gap:16px;background:var(--rbg);color:var(--rink)}
.read .mute{color:#a9b2bb}
.ring{display:flex;gap:18px;align-items:center}
.ring svg{flex:none;width:132px;height:132px}
.ring .t{font:600 30px/1 "Inter Tight",sans-serif}
.read .phase{font:600 clamp(26px,3vw,34px)/1.05 "Inter Tight",sans-serif}
.todo{border-top:1px solid #3a424a;padding-top:14px}
.todo b{display:block;font-size:13px;color:#a9b2bb;font-weight:500}
.todo span{font-size:18px;font-weight:600}
.pnl{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.pnl .big{font-size:40px;line-height:1}
.strips{display:grid;gap:14px;grid-template-rows:auto auto 1fr}
.strip h3{margin:0 0 10px;font-size:14px;font-weight:600;color:var(--mute)}
.tl{position:relative;height:46px}
.seg{position:absolute;top:8px;height:18px;border-radius:4px}
.tick{position:absolute;top:30px;font-size:12px;color:var(--mute);transform:translateX(-50%)}
.now{position:absolute;top:0;width:3px;height:34px;border-radius:2px;background:var(--ink);transition:left 1s linear}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px;color:var(--mute)}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
.legend .cur{color:var(--ink);font-weight:600}
.steps{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:6px}
.st{display:flex;flex-direction:column;gap:6px}
.st i{display:block;height:8px;border-radius:4px;background:var(--steel)}
.st.done i{background:var(--green)}
.st.next i{background:var(--red);animation:blink 1.4s ease-in-out infinite}
@keyframes blink{50%{opacity:.35}}
.st b{font-size:13px;font-weight:600;line-height:1.2}
.st small{font-size:12px;color:var(--mute);line-height:1.2}
@media(max-width:640px){.steps{grid-template-columns:repeat(4,minmax(0,1fr));row-gap:12px}}
.limits{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}
@media(max-width:640px){.limits{grid-template-columns:minmax(0,1fr)}}
.lim .row{display:flex;justify-content:space-between;gap:8px;font-size:14px}
.lim .big{font-size:26px;line-height:1.1}
.bar{height:10px;border-radius:5px;background:var(--steel);overflow:hidden;margin:8px 0 4px}
.bar i{display:block;height:100%;width:0;border-radius:5px;transition:width 1s ease}
section.trades{margin-top:14px}
.trade{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:20px;margin-bottom:14px}
@media(max-width:900px){.trade{grid-template-columns:minmax(0,1fr)}}
.chart{width:100%;height:300px;display:block}
.thead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.sym{font:600 30px/1 "Inter Tight",sans-serif}
.side{font-weight:700;font-size:13px;padding:3px 9px;border-radius:6px;background:var(--ink);color:var(--bg)}
.badge{display:inline-flex;align-items:center;gap:6px;padding:4px 11px;border-radius:999px;font-weight:600;font-size:14px}
.b-good{background:color-mix(in srgb,var(--green) 16%,transparent);color:var(--green)}
.b-bad{background:color-mix(in srgb,var(--red) 14%,transparent);color:var(--red)}
.b-warn{background:color-mix(in srgb,var(--amber) 16%,transparent);color:var(--amber)}
.b-info{background:var(--sunk);color:var(--ink)}
.figs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:16px 0}
.figs div{background:var(--sunk);border-radius:10px;padding:10px 12px}
.figs small{display:block;font-size:13px;color:var(--mute)}
.figs b{font:600 22px/1.2 "Inter Tight",sans-serif}
.trail .row{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.ladder{display:flex;gap:3px;margin:8px 0 10px}
.ladder span{flex:1;font-size:11.5px;padding:5px 6px;border-radius:5px;background:var(--sunk);color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ladder span.on{background:var(--green);color:var(--panel)}
.odds .split{display:flex;height:12px;border-radius:6px;overflow:hidden;gap:2px;margin:8px 0 6px}
.odds .split i{display:block;height:100%;width:0;transition:width 1.1s ease}
.row{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:14px}
.how{margin-top:14px;border-top:1px solid var(--line);padding-top:12px;font-size:15px}
.how ol{margin:6px 0 0;padding-left:22px}
.how li{margin:3px 0}
.empty{padding:22px;border-radius:12px;background:var(--sunk);color:var(--mute);text-align:center}
.lower{display:grid;grid-template-columns:minmax(0,6fr) minmax(0,5fr);gap:14px;margin-top:14px}
@media(max-width:900px){.lower{grid-template-columns:minmax(0,1fr)}}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:15px}
th{font-size:13px;font-weight:500;color:var(--mute);text-align:left;padding:6px 8px;border-bottom:2px solid var(--ink)}
td{padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:middle}
.chip{display:inline-block;font-size:13px;padding:1px 8px;border-radius:999px;background:var(--sunk);margin:1px 4px 1px 0;white-space:nowrap}
.rsi{display:inline-block;width:64px;height:6px;border-radius:3px;background:var(--steel);vertical-align:middle;position:relative;margin-right:8px}
.rsi i{position:absolute;top:-4px;width:4px;height:14px;border-radius:2px;background:var(--ink)}
foot,.foot{display:block;color:var(--mute);font-size:13px;margin-top:22px}
.c-up{fill:var(--green)}.c-dn{fill:var(--red)}
.candle{animation:rise .45s ease both}
@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.halo{transform-box:fill-box;transform-origin:center;animation:halo 1.8s ease-out infinite}
@keyframes halo{from{opacity:.55;transform:scale(1)}to{opacity:0;transform:scale(3)}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media(max-width:600px){table{font-size:13px}.stack thead{display:none}.stack tr{display:grid;padding-block:10px}.stack td{display:flow-root;border:0;padding:3px 0;padding-inline-start:6em;text-align:start}.stack td::before{content:attr(data-l);float:inline-start;width:5.5em;margin-inline-start:-6em;color:var(--mute)}.stack td:empty{display:none}}
</style></head>
<body>
<div class="band"><div class="wrap">
<header>
  <div><h1>Today's trades</h1>
    <div class="sub"><span id="date"></span><span id="status" class="pill"><span class="dot"></span><span id="statusText">NSE</span></span><span id="age" class="pill">live</span></div></div>
  <div class="clock"><b id="clock">--:--:--</b><span class="mute" id="tz">India time</span></div>
</header>

<div class="hero">
  <section class="panel read" aria-label="Right now">
    <div class="ring">
      <svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="52" fill="none" stroke="currentColor" stroke-opacity=".18" stroke-width="10"/>
        <circle id="arc" cx="60" cy="60" r="52" fill="none" stroke="var(--red)" stroke-width="10" stroke-linecap="round" transform="rotate(-90 60 60)" stroke-dasharray="326.7" stroke-dashoffset="326.7" style="transition:stroke-dashoffset 1s linear"/>
        <text x="60" y="58" text-anchor="middle" class="t" fill="currentColor" id="ringT" font-size="21" font-family="Inter Tight, Inter, sans-serif" font-weight="600"></text>
        <text x="60" y="78" text-anchor="middle" fill="currentColor" fill-opacity=".62" font-size="10.5" id="ringS"></text></svg>
      <div><div class="mute" style="font-size:14px">Right now</div><div class="phase" id="phase"></div><div class="mute" id="phaseWhat" style="margin-top:6px"></div></div>
    </div>
    <div class="todo"><b>Do now</b><span id="todo"></span></div>
    <div class="todo"><b>Open profit and loss</b><div class="pnl"><span class="big num" id="pnl">-</span><span id="pnlNote"></span></div></div>
  </section>

  <div class="strips">
    <section class="panel strip"><h3>The NSE day</h3><div class="tl" id="tl"></div><div class="legend" id="legend"></div></section>
    <section class="panel strip"><h3>Your eight steps for a trade</h3><div class="steps" id="steps"></div></section>
    <section class="panel strip"><h3>Capital and limits</h3><div class="limits" id="limits"></div></section>
  </div>
</div>

<section class="trades"><h2 id="tradesTitle" style="margin-top:28px">Trades to place by hand</h2><div id="trades"></div></section>

<section class="panel" id="holdBox" style="margin-top:14px;display:none"><h2>Delivery holdings</h2><div id="hold"></div></section>
<div class="lower">
  <section class="panel"><h2>Watchlist from the scanner</h2><div id="watch"></div></section>
  <section class="panel"><h2>Alerts</h2><div id="alerts"></div><h2 style="margin-top:22px">Today's log</h2><div id="log"></div></section>
</div>
<span class="foot">Reads trader/ on your computer and never places or sends an order: you place every trade yourself in the app. Prices are Yahoo's, delayed. Education and tooling, not financial advice.</span>
</div></div>
<script>
{
let DATA = __DATA__;
const LIVE = __LIVE__;
const $ = id => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
function el(tag, attrs, ...kids){const svg=["svg","g","rect","line","text","circle","path","polyline"].includes(tag);
  const e=svg?document.createElementNS(NS,tag):document.createElement(tag);
  for(const [k,v] of Object.entries(attrs||{})) if(v!=null) e.setAttribute(k==="cls"?"class":k,v);
  for(const k of kids.flat()){ if(k==null) continue; e.append(k instanceof Node?k:document.createTextNode(String(k)));} return e;}
function inr(v){const neg=v<0; v=Math.abs(v); let [w,f]=v.toFixed(2).split("."); const head=w.slice(0,-3), tail=w.slice(-3);
  if(head) w=head.replace(/\B(?=(\d{2})+(?!\d))/g,",")+","+tail; return (neg?"-":"")+w+(f==="00"?"":"."+f);}
const R = v => v==null ? "-" : "\u20b9" + inr(v);
const P = v => v==null ? "-" : v.toFixed(2);
const hhmm = m => String(Math.floor(m/60)).padStart(2,"0")+":"+String(Math.round(m%60)).padStart(2,"0");
const css = n => getComputedStyle(document.body).getPropertyValue(n).trim();
let base = {server: Date.parse(DATA.now+"Z"), client: Date.now()};
const nowM = () => new Date(base.server + (Date.now()-base.client));
function phases(){const c=DATA.clock; return [
  {from:c.open-15,to:c.open,name:"Pre-open",what:"homework before the bell",col:"var(--steel)",todo:"Scan the Nifty 50 and read the news on what it finds"},
  {from:c.open,to:c.first,name:"Opening range",what:"the first 15 minutes set the range",col:"var(--amber)",todo:"Hands off. Watch the range form; no trades yet"},
  {from:c.first,to:c.last,name:"Entry window",what:"trades may start",col:"var(--green)",todo:"Wait for a trigger, then plan the exit, size it and check it"},
  {from:c.last,to:c.flat,name:"No new entries",what:"manage what is open",col:"var(--ink)",todo:"No new trades. Keep the stop-loss and target in place"},
  {from:c.flat,to:c.close,name:"Flat",what:"every day trade closed",col:"var(--red)",todo:"Close anything still open now"}];}
function mins(){const n=nowM(); return n.getUTCHours()*60+n.getUTCMinutes()+n.getUTCSeconds()/60;}
function nextStep(){const d=DATA.steps.map(s=>s.done), last=d.lastIndexOf(true);
  let i=d.findIndex((x,j)=>!x&&j>last); if(i<0) i=d.indexOf(false); return i;}
function drawTimeline(){const tl=$("tl"), lg=$("legend"); tl.replaceChildren(); lg.replaceChildren(); const ph=phases(), a=ph[0].from, b=ph.at(-1).to, x=m=>(m-a)/(b-a)*100;
  ph.forEach(p=>{tl.append(el("div",{cls:"seg",style:`left:${x(p.from)}%;width:calc(${x(p.to)-x(p.from)}% - 2px);background:${p.col}`,title:p.name}));
    lg.append(el("span",{"data-from":p.from},el("i",{style:"background:"+p.col}),p.name+" "+hhmm(p.from)+" to "+hhmm(p.to)));});
  const minGap=4400/Math.max(tl.clientWidth,300); let prev=-99; [...new Set(ph.flatMap(p=>[p.from,p.to]))].forEach(m=>{if(x(m)-prev<minGap) return; prev=x(m); tl.append(el("div",{cls:"tick num",style:`left:${x(m)}%`},hhmm(m)));});
  tl.append(el("div",{cls:"now",id:"nowMark"}));}
function tick(){const n=nowM(), m=mins(), ph=phases(), a=ph[0].from, b=ph.at(-1).to;
  $("clock").textContent=[n.getUTCHours(),n.getUTCMinutes(),n.getUTCSeconds()].map(v=>String(v).padStart(2,"0")).join(":");
  $("tz").textContent=DATA.tz==="IST"?"India time (IST)":"New York time";
  $("date").textContent=n.toLocaleDateString("en-IN",{weekday:"long",day:"numeric",month:"long",year:"numeric",timeZone:"UTC"});
  const mk=$("nowMark"); if(mk){mk.style.left=`calc(${Math.max(0,Math.min(100,(m-a)/(b-a)*100))}% - 1px)`; mk.style.opacity=(m<a||m>b)?.3:1;}
  let cur=null, name, what, todo, end=null, start=null;
  if(!DATA.trading_day){name="Market closed"; what=DATA.holiday?("Today: "+DATA.holiday):"No trading today"; todo="Review your log; plan tomorrow's watchlist";}
  else if(m<a){name="Before the bell"; what="homework time"; todo=ph[0].todo; start=m; end=a;}
  else if(m>=b){name="Market closed"; what="the session is over"; todo="Review today's log and note each result";}
  else {cur=ph.find(p=>m>=p.from&&m<p.to); name=cur.name; what=cur.what; todo=cur.todo; start=cur.from; end=cur.to;}
  const k=nextStep(); if(DATA.trading_day&&cur&&cur.name==="Entry window"&&k>=0&&k>=2){const s=DATA.steps[k]; todo="Next step: "+s.label.toLowerCase()+" ("+s.what+"). Ask Claude for "+s.skill;}
  if(DATA.trades.some(t=>t.status==="placed"||t.status==="filled")&&cur&&cur.name!=="Flat") todo="Manage your open trade: stop-loss and target set, out by "+DATA.flat_by;
  const mv=DATA.trades.find(t=>t.trail&&t.trail.move&&!t.trail.hit&&!t.trail.target_reached);
  if(mv&&cur&&cur.name!=="Flat") todo="Move the "+mv.symbol.replace(/\.(NS|BO)$/,"")+" stop-loss up to "+P(mv.trail.stop)+(mv.trail.stage==="breakeven"?" (breakeven)":"")+" in the app";
  $("phase").textContent=name; $("phaseWhat").textContent=what; $("todo").textContent=todo;
  const arc=$("arc"); if(end!=null){const left=Math.max(0,(end-m)*60), frac=start!=null&&end>start?Math.min(1,(m-start)/(end-start)):0;
    arc.style.strokeDashoffset=326.7*(1-frac); const h=Math.floor(left/3600), mm=Math.floor(left%3600/60), ss=Math.floor(left%60);
    $("ringT").textContent=h?`${h}h ${String(mm).padStart(2,"0")}m`:`${mm}:${String(ss).padStart(2,"0")}`; const nx=ph.find(p=>p.from===end);
    $("ringS").textContent="until "+hhmm(end);}
  else {arc.style.strokeDashoffset=326.7; $("ringT").textContent="-"; $("ringS").textContent="";}
  document.querySelectorAll("#legend span").forEach(sp=>{const p=ph.find(q=>q.from===+sp.dataset.from); sp.className=(cur&&p===cur)?"cur":"";});
  const open=DATA.trading_day&&m>=DATA.clock.open&&m<DATA.clock.close; $("status").className="pill"+(open?" open":""); $("statusText").textContent=open?"NSE open":"NSE closed";}
function drawSteps(){const s=$("steps"), k=nextStep(); s.replaceChildren();
  DATA.steps.forEach((st,i)=>s.append(el("div",{cls:"st"+(st.done?" done":"")+(i===k?" next":""),title:(st.done?"done today":"not run today")+" \u00b7 "+st.skill},
    el("i"),el("b",{},(st.done?"\u2713 ":"")+st.label),el("small",{},st.what))));}
function meter(label,val,max,fmt,warnAt){const pct=max?Math.min(100,100*val/max):0; const col=pct>=100?"var(--red)":pct>=(warnAt||60)?"var(--amber)":"var(--green)";
  const i=el("i",{style:"background:"+col}); requestAnimationFrame(()=>requestAnimationFrame(()=>i.style.width=Math.max(pct,1.5)+"%"));
  return el("div",{cls:"lim"},el("div",{cls:"row mute"},el("span",{},label),el("span",{cls:"num"},Math.round(pct)+"%")),el("div",{cls:"big num"},fmt(val)),el("div",{cls:"bar"},i),el("div",{cls:"row mute num"},el("span",{},"of "+fmt(max)),el("span",{},pct>=100?"\u2715 limit reached":"\u2713 "+fmt(Math.max(0,max-val))+" left")));}
function drawLimits(){const c=DATA.capital, l=$("limits"); l.replaceChildren(
  meter("Loss at risk today",c.at_risk||0,c.per_day||0,R,50), meter("Trades today",c.taken,c.max_trades,v=>String(v),66), meter("Capital in trades",c.in_trades||0,c.budget||0,R,80));}
function drawPnl(){const v=DATA.capital.pnl; const e=$("pnl"); const open=DATA.trades.filter(t=>t.pnl!=null);
  if(v==null){e.textContent="\u20b90"; e.style.color=""; $("pnlNote").textContent="no open trade";}
  else {e.textContent=(v>0?"+":"")+R(v); e.style.color=v>0?"var(--green)":v<0?"var(--red)":""; $("pnlNote").textContent="on "+open.length+" open trade"+(open.length>1?"s":"")+" (delayed prices)";}}
function chart(svg,t){const draw=()=>{svg.replaceChildren(); const W=svg.clientWidth||600, H=svg.clientHeight||300, padR=136, padL=8, padT=14, padB=26;
  const bars=t.bars||[], lv=[t.stop,t.entry,t.target,t.price].filter(v=>v!=null), lo0=Math.min(...lv,...bars.map(b=>b[3])), hi0=Math.max(...lv,...bars.map(b=>b[2]));
  const pad=(hi0-lo0)*.08||1, lo=lo0-pad, hi=hi0+pad, y=v=>padT+(hi-v)/(hi-lo)*(H-padT-padB);
  const n=Math.max(bars.length,1), slots=Math.max(n,24), cw=(W-padL-padR)/slots, x=i=>padL+i*cw+cw/2;
  const g=el("g"); svg.append(g);
  if(t.or) g.append(el("rect",{x:padL,y:y(t.or.high),width:Math.max(cw*3,4),height:Math.max(1,y(t.or.low)-y(t.or.high)),fill:"var(--amber)","fill-opacity":".14"}),
                    el("line",{x1:padL,x2:W-padR,y1:y(t.or.high),y2:y(t.or.high),stroke:"var(--amber)","stroke-dasharray":"3 5","stroke-opacity":".8"}),
                    el("text",{x:padL+Math.max(cw*3,4)+6,y:y(t.or.low)+15,"font-size":12,fill:"var(--mute)"},"opening range "+P(t.or.low)+" to "+P(t.or.high)));
  if(t.stop!=null&&t.entry!=null) g.append(el("rect",{x:padL,width:W-padL-padR,y:Math.min(y(t.stop),y(t.entry)),height:Math.abs(y(t.stop)-y(t.entry)),fill:"var(--red)","fill-opacity":".07"}));
  if(t.target!=null&&t.entry!=null) g.append(el("rect",{x:padL,width:W-padL-padR,y:Math.min(y(t.target),y(t.entry)),height:Math.abs(y(t.target)-y(t.entry)),fill:"var(--green)","fill-opacity":".08"}));
  bars.forEach((b,i)=>{const up=b[4]>=b[1], cx=x(i), bw=Math.max(2,cw*.62);
    const c=el("g",{cls:"candle "+(up?"c-up":"c-dn"),style:`animation-delay:${Math.min(i*25,900)}ms`},
      el("rect",{x:cx-.75,width:1.5,y:y(b[2]),height:Math.max(1,y(b[3])-y(b[2]))}),
      el("rect",{x:cx-bw/2,width:bw,y:y(Math.max(b[1],b[4])),height:Math.max(1.5,Math.abs(y(b[1])-y(b[4]))),rx:1.5}));
    c.append(el("title",{},b[0]+"  open "+P(b[1])+"  high "+P(b[2])+"  low "+P(b[3])+"  close "+P(b[4]))); g.append(c);});
  if(bars.length){[0,Math.floor(bars.length/2),bars.length-1].filter((v,i,a)=>a.indexOf(v)===i).forEach((i,k)=>g.append(el("text",{x:x(i),y:H-6,"text-anchor":k===0?"start":"middle","font-size":12,fill:"var(--mute)"},bars[i][0])));}
  else g.append(el("text",{x:(W-padR)/2,y:H/2,"text-anchor":"middle","font-size":14,fill:"var(--mute)"},"the chart appears when prices load"));
  const lab=[]; [["target",t.target,"var(--green)"],["entry",t.entry,"var(--ink)"],["stop-loss",t.stop,"var(--red)"]].forEach(([nm,v,c])=>{ if(v==null) return;
    g.append(el("line",{x1:padL,x2:W-padR+6,y1:y(v),y2:y(v),stroke:c,"stroke-width":nm==="entry"?1.5:2,"stroke-dasharray":nm==="entry"?"5 4":null})); lab.push([y(v),nm+" "+P(v),c]);});
  if(t.price!=null) lab.push([y(t.price),"now "+P(t.price),"var(--ink)",true]);
  lab.sort((a,b)=>a[0]-b[0]); for(let i=1;i<lab.length;i++) if(lab[i][0]-lab[i-1][0]<17) lab[i][0]=lab[i-1][0]+17;
  lab.forEach(([yy,txt,c,bold])=>g.append(el("text",{x:W-padR+10,y:yy+4,"font-size":12.5,fill:c,"font-weight":bold?700:500,class:"num"},txt)));
  if(t.price!=null){const px=bars.length?x(bars.length-1):W-padR-10, py=y(t.price);
    g.append(el("circle",{cx:px,cy:py,r:6,fill:"var(--ink)",cls:"halo"}),el("circle",{cx:px,cy:py,r:5,fill:"var(--ink)",stroke:"var(--panel)","stroke-width":2}));}
  }; draw(); const ro=new ResizeObserver(draw); ro.observe(svg);}
function badge(t){ if(t.status==="placed"||t.status==="filled") return el("span",{cls:"badge b-info"},"\u25cf "+(t.status==="filled"?"Filled":"Placed"));
  if(t.status==="approved") return el("span",{cls:"badge b-info"},"\u25cf Taken");
  if(t.verdict==="PASS") return el("span",{cls:"badge b-good"},"\u2713 Risk check passed");
  if(t.verdict==="BLOCK") return el("span",{cls:"badge b-bad"},"\u2715 Skip it");
  return el("span",{cls:"badge b-warn"},"! Not checked yet");}
function drawTrades(){const box=$("trades"); box.replaceChildren(); $("tradesTitle").textContent=DATA.trades.length?"Trades to place by hand":"No trade yet today";
  if(!DATA.trades.length){box.append(el("div",{cls:"empty"},"When a stock triggers, ask Claude to plan the exit, size it and check it. The trade appears here with its chart."));return;}
  DATA.trades.forEach(t=>{const svg=el("svg",{cls:"chart",role:"img","aria-label":t.symbol+" intraday chart with stop-loss, entry and target"});
    const side=el("div",{},el("div",{cls:"thead"},el("span",{cls:"side"},t.side),el("span",{cls:"sym"},t.symbol.replace(/\.(NS|BO)$/,"")),badge(t)),
      el("div",{cls:"mute",style:"margin-top:6px"},[t.qty!=null?t.qty+" shares":null,t.setup?t.setup.toUpperCase()+" setup":null,t.entry_time?"triggered "+t.entry_time:null].filter(Boolean).join(" \u00b7 ")),
      t.stale?el("div",{cls:"badge b-warn",style:"margin-top:8px"},"! sized on "+t.stale+": size it again"):null,
      el("div",{cls:"figs num"},
        el("div",{},el("small",{},"Capital"),el("b",{},R(t.capital)),el("small",{},DATA.capital.budget?Math.round(100*t.capital/DATA.capital.budget)+"% of your budget":"")),
        el("div",{},el("small",{},"At risk if the stop hits"),el("b",{style:"color:var(--red)"},R(t.risk)),el("small",{},DATA.capital.per_trade?"limit "+R(DATA.capital.per_trade):"")),
        el("div",{},el("small",{},"Reward at the target"),el("b",{style:"color:var(--green)"},R(t.reward)),el("small",{},t.rr?t.rr.toFixed(1)+" to 1 reward to risk":"")),
        el("div",{},el("small",{},t.pnl!=null?"Open profit and loss":"Entry"),t.pnl!=null?el("b",{style:"color:"+(t.pnl>=0?"var(--green)":"var(--red)")},(t.pnl>0?"+":"")+R(t.pnl)):el("b",{},t.type==="limit"?"limit "+P(t.entry):"market"),el("small",{},t.pnl!=null?"filled "+P(t.fill)+", now "+P(t.price):"about "+P(t.entry)))));
    if(t.odds&&t.odds.target!=null){const o=t.odds, pt=Math.round(o.target*1000)/10, ps=Math.round(o.stop*1000)/10, pn=Math.max(0,Math.round((100-pt-ps)*10)/10);
      const sp=el("div",{cls:"split"},el("i",{style:"background:var(--green)"}),el("i",{style:"background:var(--red)"}),el("i",{style:"background:var(--steel)"}));
      side.append(el("div",{cls:"odds"},el("div",{cls:"row"},el("b",{},"Time Machine, "+(o.replays||10000).toLocaleString("en-IN")+" replays"),el("span",{cls:"mute"},pt-ps<10?"close to a coin flip":pt>ps?"leans to the target":"leans to the stop")),sp,
        el("div",{cls:"row num"},el("span",{style:"color:var(--green)"},"\u25b2 target first "+pt+"%"),el("span",{style:"color:var(--red)"},"\u25bc stop first "+ps+"%"))));
      requestAnimationFrame(()=>requestAnimationFrame(()=>{const [a,b,c]=sp.children; a.style.width=pt+"%"; b.style.width=ps+"%"; c.style.width=pn+"%";}));}
    if(t.trail){const tr=t.trail, steps=[["hold","Under 1R"],["breakeven","1R: breakeven"],["trail","2R: trail"],["tight","3R: tight"]], at=steps.findIndex(x=>x[0]===tr.stage);
      side.append(el("div",{cls:"how trail"},el("div",{cls:"row"},el("b",{},"Trailing stop"),el("span",{cls:"mute num"},tr.r_best!=null?"best so far "+tr.r_best.toFixed(2)+"R":"")),
        el("div",{cls:"ladder"},steps.map((x,i)=>el("span",{cls:i<=at?"on":""},x[1]))),
        tr.target_reached?el("div",{},el("b",{style:"color:var(--green)"},"Target reached: "),"if your target order was in, you are out with the profit."):
        tr.hit?el("div",{},el("b",{style:"color:var(--red)"},"Stop touched: "),"check the app, you may be out."):
        tr.move?el("div",{},el("b",{style:"color:var(--green)"},"Move the stop-loss: "),P(tr.was)+" \u2192 "+P(tr.stop)+". ",el("span",{cls:"mute"},tr.why+".")):
        el("div",{},el("b",{},"Keep the stop-loss at "+P(tr.stop)+". "),el("span",{cls:"mute"},tr.why+"."))));}
    if(t.verdict==="BLOCK") side.append(el("div",{cls:"how"},el("b",{style:"color:var(--red)"},"Skip it: "),t.reasons.join("; ")));
    else if(!t.status) side.append(el("div",{cls:"how"},el("b",{},"Place it in the "+(DATA.broker==="groww"?"Groww":"broker's")+" app"),el("ol",{},
      el("li",{},t.side+" "+(t.qty??"")+" "+t.symbol.replace(/\.(NS|BO)$/,"")+", Intraday, "+(t.type==="limit"?"limit "+P(t.entry):"market")),
      el("li",{},"Once it fills: stop-loss "+P(t.stop)+(t.target?", target "+P(t.target):"")),el("li",{},"Tell Claude the fill price"))));
    box.append(el("section",{cls:"panel trade"},el("div",{},svg),side)); chart(svg,t);});}
function drawWatch(){const w=DATA.watchlist, b=$("watch"); b.replaceChildren();
  if(!w.hits.length){b.append(el("div",{cls:"empty"},"No scan yet today. Ask Claude to scan the Nifty 50."));return;}
  b.append(el("div",{cls:"mute",style:"margin:-6px 0 10px"},w.count+" stocks with a setup"+(w.as_of?", data "+w.as_of:"")+(w.count>w.hits.length?", top "+w.hits.length+" shown":"")));
  const tb=el("tbody"); w.hits.forEach(h=>tb.append(el("tr",{},el("td",{},el("b",{},h.symbol.replace(/\.(NS|BO)$/,""))),el("td",{},h.setups.map(s=>el("span",{cls:"chip"},s.replace(/_/g," ").replace("ma20","20-day average").replace("20d","20-day")))),
    el("td",{cls:"num"},h.price!=null?P(h.price):"-"),el("td",{cls:"num"},h.rsi==null?"":[el("span",{cls:"rsi",title:"RSI "+h.rsi},el("i",{style:`left:calc(${Math.max(0,Math.min(100,h.rsi))}% - 2px);background:${h.rsi<30||h.rsi>70?"var(--red)":"var(--ink)"}`})),h.rsi.toFixed(0)]))));
  b.append(el("div",{cls:"scroll"},el("table",{},el("thead",{},el("tr",{},el("th",{},"Stock"),el("th",{},"Setup"),el("th",{},"Price"),el("th",{},"RSI"))),tb)));}
function drawAlerts(){const a=$("alerts"), l=$("log"); a.replaceChildren(); l.replaceChildren();
  if(!DATA.alerts.length) a.append(el("div",{cls:"empty"},"No alerts today. After you place a trade, ask Claude to set alerts from the plan."));
  else {const tb=el("tbody"); DATA.alerts.forEach(r=>tb.append(el("tr",{},el("td",{},r.rang?el("span",{cls:"badge b-warn"},"! Rang"):el("span",{cls:"badge b-info"},"\u25cb Armed")),
    el("td",{},el("b",{},(r.symbol||"").replace(/\.(NS|BO)$/,""))),el("td",{},r.type==="time"?"time":r.type),el("td",{cls:"num"},r.price!=null?P(r.price):(r.at||"")))));
    a.append(el("div",{cls:"scroll"},el("table",{},tb)));}
  if(!DATA.log.length) l.append(el("div",{cls:"mute"},"Nothing taken yet today."));
  else {const tb=el("tbody"); DATA.log.forEach(r=>tb.append(el("tr",{},el("td",{cls:"num"},r.at),el("td",{},(r.side||"").toUpperCase()+" "+(r.qty||"")+" "+(r.symbol||"").replace(/\.(NS|BO)$/,"")),
    el("td",{},r.status),el("td",{cls:"num"},r.risk!=null?R(r.risk)+" at risk":"")))); l.append(el("div",{cls:"scroll"},el("table",{},tb)));}}
function drawHold(){const rows=DATA.holdings||[], box=$("holdBox"), b=$("hold"); b.replaceChildren(); box.style.display=rows.length?"":"none"; if(!rows.length) return;
  const tot=rows.reduce((a,r)=>a+(r.pnl_net||0),0);
  b.append(el("div",{cls:"mute",style:"margin:-6px 0 10px"},rows.length+" held for days (delivery) | "+(tot>=0?"+":"-")+R(Math.abs(tot))+" after charges so far | sell each by its date"));
  const tb=el("tbody"); rows.forEach(r=>{const go=/^(MOVE|SELL|stop|target)/i.test(r.action);
    tb.append(el("tr",{},el("td",{},el("b",{},r.symbol.replace(/\.(NS|BO)$/,""))),el("td",{cls:"num"},r.qty+" @ "+P(r.price)),el("td",{cls:"num"},r.now!=null?P(r.now):"-"),
      el("td",{cls:"num",style:"color:"+((r.pnl_net||0)>=0?"var(--green)":"var(--red)")},r.pnl_net!=null?(r.pnl_net>=0?"+":"-")+R(Math.abs(r.pnl_net)):"-"),
      el("td",{cls:"num"},P(r.stop)+" / "+(r.target!=null?P(r.target):"-")),el("td",{cls:"num"},r.hold_until||"-"),
      el("td",{},el("span",{cls:"badge "+(go?"b-warn":"")},r.action))));});
  b.append(el("div",{cls:"scroll"},el("table",{},el("thead",{},el("tr",{},["Stock","Bought","Now","After charges","Stop / target","Sell by","What to do"].map(x=>el("th",{},x)))),tb)));}
function drawAll(){drawTimeline(); drawSteps(); drawLimits(); drawPnl(); drawTrades(); drawHold(); drawWatch(); drawAlerts(); tick();}
drawAll(); setInterval(tick,1000);
let last=Date.now();
if(LIVE){ setInterval(async()=>{ try{const r=await fetch("data.json",{cache:"no-store"}); if(!r.ok) return; const d=await r.json();
    const changed=JSON.stringify(d)!==JSON.stringify(DATA); DATA=d; base={server:Date.parse(DATA.now+"Z"),client:Date.now()}; last=Date.now(); if(changed) drawAll();}catch(e){} },15000);
  setInterval(()=>{const s=Math.round((Date.now()-last)/1000); $("age").textContent=s<20?"live":"updated "+s+"s ago";},1000);}
else $("age").textContent="snapshot";
}
</script></body></html>
"""


def page(data, live):
    blob = json.dumps(data).replace("</", "<\\/")
    return PAGE.replace("__DATA__", blob).replace("__LIVE__", "true" if live else "false")


# ---------------------------------------------------------------- serve / build

def make_handler(root, prices, now_text):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body, ctype):
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            now = ticket.parse_now(now_text) if (now_text and ticket) else None
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                self._send(page(collect(root, now, prices), True), "text/html; charset=utf-8")
            elif path == "/data.json":
                self._send(json.dumps(collect(root, now, prices)), "application/json")
            else:
                self.send_error(404)

        def log_message(self, *args):
            pass

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description="The trading day on one screen (trader-broker). Read-only.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("serve", help="a live dashboard at http://127.0.0.1:PORT")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--open", action="store_true", help="open it in your browser")
    p.add_argument("--no-prices", action="store_true", help="no live prices from Yahoo")
    p.add_argument("--root", default="trader")
    p.add_argument("--now", help="pretend it is this market time, e.g. \"2026-12-18 10:05\"")
    p = sub.add_parser("build", help="one snapshot as an HTML file")
    p.add_argument("--out", default="trader/dashboard.html")
    p.add_argument("--prices", action="store_true", help="fetch live prices from Yahoo for the snapshot")
    p.add_argument("--root", default="trader")
    p.add_argument("--now", help="pretend it is this market time, e.g. \"2026-12-18 10:05\"")
    p.add_argument("--json", action="store_true", help="print the data instead")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    if not os.path.isdir(a.root):
        print("dashboard: no %s folder here. Run it from your trading folder (the one with "
              "trader/config.json)." % a.root, file=sys.stderr)
        return 2
    if a.cmd == "build":
        now = ticket.parse_now(a.now) if (a.now and ticket) else None
        data = collect(a.root, now, a.prices)
        if a.json:
            print(json.dumps(data, indent=2))
            return 0
        folder = os.path.dirname(a.out)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(page(data, False))
        print("wrote %s (a snapshot; `dashboard.py serve` keeps it live)" % a.out)
        return 0
    server = HTTPServer(("127.0.0.1", a.port), make_handler(a.root, not a.no_prices, a.now))
    url = "http://127.0.0.1:%d/" % a.port
    print("Dashboard: %s  (reads %s/ every 15 seconds; Ctrl+C to stop)" % (url, a.root))
    if a.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
