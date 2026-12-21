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
INDIA = bool(getattr(ticket, "INDIA", False))
OFFSET = datetime.timedelta(hours=5, minutes=30) if INDIA else None
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=1m"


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


def live_price(symbol, ttl=30):
    now = time.time()
    with _PRICE_LOCK:
        hit = _PRICE_CACHE.get(symbol)
        if hit and now - hit[0] < ttl:
            return hit[1]
    price = None
    try:
        req = urllib.request.Request(CHART_URL % urllib.parse.quote(symbol, safe=""),
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            meta = json.loads(resp.read().decode("utf-8"))["chart"]["result"][0]["meta"]
        price = _f(meta.get("regularMarketPrice"))
    except Exception:  # a missing price never breaks the page
        price = None
    with _PRICE_LOCK:
        _PRICE_CACHE[symbol] = (now, price)
    return price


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


def collect(root="trader", now_utc=None, prices=True):
    now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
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
             "entry_time": p.get("entry_time"), "price": None, "odds": None}
        if mc and sym == tm_symbol:
            t["odds"] = {"target": mc.get("p_target"), "stop": mc.get("p_stop"),
                         "neither": mc.get("p_neither"), "verdict": tm.get("verdict"),
                         "replays": mc.get("replays"), "sessions": (tm.get("history") or {}).get("sessions")}
        trades.append(t)
    pdoc = read(os.path.join(root, "prices.json")) or {}
    filed = pdoc.get("prices", {}) if isinstance(pdoc, dict) else {}
    for t in trades:
        if prices:
            t["price"] = live_price(t["symbol"])
        if t["price"] is None and _f(filed.get(t["symbol"])) is not None:
            t["price"] = _f(filed[t["symbol"]])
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
                                           if t["status"] in ("approved", "placed", "filled")), 2)},
        "broker": str(cfg.get("broker", getattr(ticket, "DEFAULT_BROKER", "manual"))).lower(),
        "steps": steps, "trades": trades,
        "watchlist": {"as_of": wl.get("as_of"), "mode": wl.get("mode"), "hits": hits,
                      "count": len(wl.get("hits") or [])},
        "alerts": alert_rows, "log": log,
        "flat_by": flat_by,
    }


# ---------------------------------------------------------------- the page

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Day Trader dashboard</title>
<style>
:root{--bg:#070b14;--panel:#0e1626;--panel2:#121c30;--line:#1f2b44;--ink:#e8eef7;--mute:#93a1b8;
--faint:#5d6b84;--accent:#ff9933;--blue:#338ced;--good:#0aac23;--warn:#fbb315;--bad:#dc3c3d;--serious:#f18a59}
*{box-sizing:border-box}
html{background:var(--bg)}
body{margin:0;background:radial-gradient(1200px 600px at 10% -10%,#132241 0%,var(--bg) 55%) fixed;
color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:22px 22px 40px}
h1{font-size:22px;margin:0;letter-spacing:.2px}
h2{font-size:13px;margin:0 0 12px;color:var(--mute);text-transform:uppercase;letter-spacing:1.2px;font-weight:650}
.top{display:flex;align-items:center;gap:18px;flex-wrap:wrap;margin-bottom:18px}
.brand{display:flex;flex-direction:column}
.brand small{color:var(--accent);font-weight:700;letter-spacing:1.6px;font-size:11px}
.clock{margin-left:auto;text-align:right}
.clock .t{font:700 30px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:1px}
.clock .d{color:var(--mute);font-size:12px;margin-top:4px}
.pill{display:inline-flex;align-items:center;gap:7px;padding:6px 12px;border-radius:999px;font-weight:650;
font-size:13px;border:1px solid var(--line);background:var(--panel)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--faint)}
.live .dot{background:var(--good);box-shadow:0 0 0 0 rgba(10,172,35,.7);animation:ping 1.8s infinite}
@keyframes ping{0%{box-shadow:0 0 0 0 rgba(10,172,35,.6)}80%{box-shadow:0 0 0 10px rgba(10,172,35,0)}100%{box-shadow:0 0 0 0 rgba(10,172,35,0)}}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:16px}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);
border-radius:14px;padding:16px 18px;animation:rise .5s ease both}
@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.s12{grid-column:span 12}.s8{grid-column:span 8}.s4{grid-column:span 4}.s6{grid-column:span 6}
@media (max-width:980px){.s8,.s4,.s6{grid-column:span 12}}
.muted{color:var(--mute)}.faint{color:var(--faint)}
.num{font-variant-numeric:tabular-nums}
/* day timeline */
.tl{position:relative;height:74px;margin:6px 4px 2px}
.seg{position:absolute;top:18px;height:22px;border-radius:5px;display:flex;align-items:center;justify-content:center;
font-size:11.5px;font-weight:650;color:#0b1220;white-space:nowrap;overflow:hidden}
.tick{position:absolute;top:46px;font-size:11px;color:var(--mute);transform:translateX(-50%)}
.now{position:absolute;top:6px;width:2px;height:44px;background:var(--ink);border-radius:2px;transition:left 1s linear}
.now:before{content:"";position:absolute;top:-5px;left:-4px;width:10px;height:10px;border-radius:50%;background:var(--ink);
box-shadow:0 0 0 4px rgba(232,238,247,.15)}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--mute);margin:2px 4px 10px}
.legend span{display:inline-flex;align-items:center;gap:6px}.legend i{width:10px;height:10px;border-radius:3px;display:inline-block}
.legend .cur{color:var(--ink);font-weight:700}
.phase{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap;margin-top:4px}
.phase b{font-size:16px}
/* steps roadmap */
.steps{display:grid;grid-template-columns:repeat(8,1fr);gap:0;position:relative;margin-top:6px}
.step{text-align:center;position:relative;padding:0 4px}
.step:before{content:"";position:absolute;top:19px;left:-50%;width:100%;height:2px;background:var(--line);z-index:0}
.step:first-child:before{display:none}
.step.done:before{background:var(--good)}
.bub{position:relative;z-index:1;width:40px;height:40px;margin:0 auto 8px;border-radius:50%;display:flex;
align-items:center;justify-content:center;font-weight:800;border:2px solid var(--line);background:var(--panel);color:var(--mute)}
.done .bub{border-color:var(--good);color:var(--good);background:rgba(10,172,35,.12)}
.next .bub{border-color:var(--accent);color:var(--accent);animation:pulse 1.6s ease-in-out infinite}
@keyframes pulse{0%,100%{box-shadow:0 0 0 0 rgba(255,153,51,.55)}50%{box-shadow:0 0 0 9px rgba(255,153,51,0)}}
.step .l{font-weight:700;font-size:13px}.step .w{font-size:11.5px;color:var(--mute)}
.step .k{font:11px ui-monospace,Menlo,monospace;color:var(--faint);margin-top:2px}
@media (max-width:820px){.steps{grid-template-columns:repeat(4,1fr);row-gap:18px}.step:nth-child(5):before{display:none}}
/* capital */
.big{font:800 28px/1.1 system-ui;letter-spacing:.3px}
.meter{height:12px;border-radius:6px;background:#1a2540;overflow:hidden;margin:8px 0 4px}
.meter i{display:block;height:100%;border-radius:6px;width:0;transition:width 1s ease}
.row{display:flex;justify-content:space-between;gap:10px;font-size:13px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:13px;margin-top:10px}
.kv span:nth-child(odd){color:var(--mute)}
/* trades */
.trade{border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:12px;background:rgba(7,11,20,.35)}
.thead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.sym{font-size:20px;font-weight:800}
.side{font-weight:800;font-size:12px;padding:3px 9px;border-radius:6px;background:rgba(51,140,237,.18);color:#8cc2ff}
.badge{display:inline-flex;gap:6px;align-items:center;font-weight:750;font-size:12.5px;padding:4px 10px;border-radius:999px}
.b-good{background:rgba(10,172,35,.14);color:#4fd765;border:1px solid rgba(10,172,35,.45)}
.b-bad{background:rgba(220,60,61,.14);color:#ff8384;border:1px solid rgba(220,60,61,.45)}
.b-warn{background:rgba(251,179,21,.12);color:var(--warn);border:1px solid rgba(251,179,21,.45)}
.b-info{background:rgba(51,140,237,.14);color:#8cc2ff;border:1px solid rgba(51,140,237,.45)}
.ladder{position:relative;height:66px;margin:18px 8px 6px}
.lbar{position:absolute;top:24px;height:10px;border-radius:5px}
.lmark{position:absolute;top:14px;width:2px;height:30px;background:var(--ink);transform:translateX(-1px)}
.llab{position:absolute;top:48px;transform:translateX(-50%);font-size:11.5px;white-space:nowrap;text-align:center}
.ltop{position:absolute;top:-6px;transform:translateX(-50%);font-size:11.5px;white-space:nowrap;font-weight:700}
.price{position:absolute;top:21px;width:16px;height:16px;border-radius:50%;background:var(--ink);border:3px solid var(--bg);
transform:translateX(-50%);transition:left 1.2s ease;box-shadow:0 0 0 3px rgba(232,238,247,.25)}
.nums{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:10px}
.nums div{background:rgba(255,255,255,.03);border:1px solid var(--line);border-radius:10px;padding:8px 10px}
.nums small{display:block;color:var(--mute);font-size:11.5px}
.nums b{font-size:15px}
@media (max-width:620px){.nums{grid-template-columns:repeat(2,1fr)}}
.odds{margin-top:12px}
.obar{display:flex;height:14px;border-radius:7px;overflow:hidden;gap:2px;margin:6px 0 4px}
.obar i{display:block;height:100%;transition:width 1s ease}
.how{margin-top:12px;padding:10px 12px;border-radius:10px;background:rgba(255,153,51,.07);border:1px dashed rgba(255,153,51,.4);font-size:13px}
.how ol{margin:6px 0 0;padding-left:20px}
.empty{color:var(--mute);padding:14px;border:1px dashed var(--line);border-radius:12px;text-align:center}
/* lists */
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:7px 6px;border-bottom:1px solid var(--line);text-align:left}
th{color:var(--mute);font-weight:600;font-size:12px}
.chip{display:inline-block;font-size:11px;padding:2px 7px;border-radius:999px;background:#1a2540;color:#c3cee0;margin:1px 3px 1px 0}
.rsi{display:inline-block;width:56px;height:6px;border-radius:3px;background:#1a2540;vertical-align:middle;position:relative;margin-right:6px}
.rsi i{position:absolute;top:-3px;width:4px;height:12px;border-radius:2px;background:var(--blue)}
.foot{color:var(--faint);font-size:12px;margin-top:18px;text-align:center}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style></head>
<body><div class="wrap">
<div class="top">
  <div class="brand"><small>INDIA EDITION &middot; NSE</small><h1>Day Trader dashboard</h1></div>
  <span id="status" class="pill"><span class="dot"></span><span id="statusText">...</span></span>
  <span id="refresh" class="pill faint" title="the page re-reads trader/ every 15 seconds">&#8635; <span id="age">live</span></span>
  <div class="clock"><div class="t num" id="clock">--:--:--</div><div class="d" id="date"></div></div>
</div>
<div class="grid">
  <section class="card s12"><h2>Today on the NSE clock</h2>
    <div class="tl" id="tl"></div><div class="legend" id="legend"></div>
    <div class="phase"><b id="phaseName"></b><span class="muted" id="phaseWhat"></span><span class="num" id="countdown" style="margin-left:auto;font-weight:700"></span></div>
  </section>
  <section class="card s12"><h2>Your roadmap for a trade</h2><div class="steps" id="steps"></div>
    <div class="muted" id="nextHint" style="margin-top:12px;text-align:center"></div></section>
  <section class="card s8"><h2>Trades to place by hand</h2><div id="trades"></div></section>
  <section class="card s4"><h2>Capital and limits</h2><div id="capital"></div></section>
  <section class="card s6"><h2>Watchlist from the scanner</h2><div id="watch"></div></section>
  <section class="card s6"><h2>Alerts and today's log</h2><div id="alerts"></div><div id="log" style="margin-top:14px"></div></section>
</div>
<div class="foot">Reads trader/ on your computer. Never places or sends an order: you place every trade yourself.
Prices are delayed. Education and tooling, not financial advice.</div>
</div>
<script>
let DATA = __DATA__;
const LIVE = __LIVE__;
const $ = id => document.getElementById(id);
function el(tag, attrs, ...kids){const e=document.createElement(tag);
  for(const [k,v] of Object.entries(attrs||{})){ if(k==="style") e.setAttribute("style",v); else if(k==="class") e.className=v; else e.setAttribute(k,v);}
  for(const k of kids.flat()){ if(k==null) continue; e.append(k instanceof Node?k:document.createTextNode(String(k)));} return e;}
const R = v => v==null ? "-" : "\u20b9" + inr(v);
function inr(v){const neg=v<0; v=Math.abs(v); let [w,f]=v.toFixed(2).split("."); let head=w.slice(0,-3), tail=w.slice(-3);
  if(head){head=head.replace(/\B(?=(\d{2})+(?!\d))/g,","); w=head+","+tail;} return (neg?"-":"")+w+(f==="00"?"":"."+f);}
const P = v => v==null ? "-" : v.toFixed(2);
const hhmm = m => String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
let base = {server: Date.parse(DATA.now+"Z"), client: Date.now()};
function nowMarket(){ return new Date(base.server + (Date.now()-base.client)); } // market wall time, read via getUTC*
function phases(){const c=DATA.clock; return [
  {from:c.open-15,to:c.open,name:"Pre-open",what:"homework: scan, news, pick 1 to 3 stocks",col:"#3c4a66",tx:"#cfd8e6"},
  {from:c.open,to:c.first,name:"Opening range",what:"hands off: the first 15 minutes set the range",col:"#ff9933"},
  {from:c.first,to:c.last,name:"Entry window",what:"wait for a trigger, then plan, size, check and place",col:"#0aac23"},
  {from:c.last,to:c.flat,name:"No new entries",what:"manage what is open: stop-loss and target are set",col:"#fbb315"},
  {from:c.flat,to:c.close,name:"Flat",what:"every day trade closed; the broker squares off intraday soon",col:"#dc3c3d"}];}
function drawTimeline(){const tl=$("tl"); tl.innerHTML=""; const ph=phases(); const a=ph[0].from, b=ph[ph.length-1].to;
  const x=m=>((m-a)/(b-a)*100);
  ph.forEach(p=>{const w=x(p.to)-x(p.from); tl.append(el("div",{class:"seg",style:`left:${x(p.from)}%;width:calc(${w}% - 3px);background:${p.col};color:${p.tx||"#0b1220"}`,title:p.name+": "+p.what},w>12?p.name:""));});
  const lg=$("legend"); lg.innerHTML=""; ph.forEach(p=>lg.append(el("span",{"data-from":p.from},el("i",{style:"background:"+p.col}),p.name+" "+hhmm(p.from)+" to "+hhmm(p.to))));
  let prev=-99; [...new Set(ph.flatMap(p=>[p.from,p.to]))].forEach(m=>{if(x(m)-prev<3.2) return; prev=x(m); tl.append(el("div",{class:"tick num",style:`left:${x(m)}%`},hhmm(m)));});
  tl.append(el("div",{class:"now",id:"nowMark"}));}
function tick(){const n=nowMarket(); const mins=n.getUTCHours()*60+n.getUTCMinutes()+n.getUTCSeconds()/60;
  $("clock").textContent=[n.getUTCHours(),n.getUTCMinutes(),n.getUTCSeconds()].map(v=>String(v).padStart(2,"0")).join(":")+" "+DATA.tz;
  $("date").textContent=n.toLocaleDateString("en-IN",{weekday:"long",day:"numeric",month:"long",year:"numeric",timeZone:"UTC"});
  const ph=phases(), a=ph[0].from, b=ph[ph.length-1].to; const mk=$("nowMark");
  if(mk){mk.style.left=Math.max(0,Math.min(100,(mins-a)/(b-a)*100))+"%"; mk.style.opacity=(mins<a||mins>b)?.35:1;}
  let name, what, next=null;
  if(!DATA.trading_day){name="Market closed today"; what=DATA.holiday?("("+DATA.holiday+"). Use the day to review your log."):"";}
  else if(mins<a){name="Before the bell"; what="homework time: scan the Nifty 50 and read the news"; next=ph[0].from;}
  else if(mins>=b){name="Market closed"; what="review today's log; plan tomorrow's watchlist"; }
  else {const p=ph.find(p=>mins>=p.from&&mins<p.to); name=p.name; what=p.what; next=p.to;}
  $("phaseName").textContent=name; $("phaseWhat").textContent=what;
  document.querySelectorAll("#legend span").forEach(sp=>{const f=+sp.dataset.from, p=ph.find(q=>q.from===f); sp.className=(DATA.trading_day&&mins>=p.from&&mins<p.to)?"cur":"";});
  if(next!=null){const s=Math.max(0,Math.round((next-mins)*60)); const nxt=ph.find(p=>p.from===next);
    $("countdown").textContent=(nxt?nxt.name+" in ":"ends in ")+(s>=3600?Math.floor(s/3600)+"h ":"")+String(Math.floor(s%3600/60)).padStart(2,"0")+"m "+String(s%60).padStart(2,"0")+"s";}
  else $("countdown").textContent="";
  const open=DATA.trading_day&&mins>=DATA.clock.open&&mins<DATA.clock.close;
  $("status").className="pill"+(open?" live":""); $("statusText").textContent=open?"NSE open":(DATA.trading_day?"NSE closed":"Holiday / weekend");}
function drawSteps(){const s=$("steps"); s.innerHTML=""; const lastDone=DATA.steps.map(x=>x.done).lastIndexOf(true);
  let firstTodo=DATA.steps.findIndex((x,i)=>!x.done&&i>lastDone); if(firstTodo<0) firstTodo=DATA.steps.findIndex(x=>!x.done);
  DATA.steps.forEach((st,i)=>{s.append(el("div",{class:"step"+(st.done?" done":"")+(i===firstTodo?" next":""),title:st.last?("last run "+st.last):"not run yet"},
    el("div",{class:"bub"},st.done?"\u2713":String(i+1)), el("div",{class:"l"},st.label), el("div",{class:"w"},st.what), el("div",{class:"k"},st.skill)));});
  const n=DATA.steps[firstTodo];
  $("nextHint").textContent = n ? "Next: "+n.label+". Ask Claude for "+n.skill+" ("+n.what+")." : "All eight steps done today. Manage the trade: stop-loss and target are set; flat by "+DATA.flat_by+".";}
function badge(t){ if(t.status==="placed"||t.status==="filled") return el("span",{class:"badge b-info"},"\u25cf "+(t.status==="filled"?"Filled":"Placed"));
  if(t.status==="approved") return el("span",{class:"badge b-info"},"\u25cf Taken");
  if(t.verdict==="PASS") return el("span",{class:"badge b-good"},"\u2713 PASS");
  if(t.verdict==="BLOCK") return el("span",{class:"badge b-bad"},"\u2715 SKIP IT");
  return el("span",{class:"badge b-warn"},"! Not checked");}
function ladder(t){ if(!(t.entry&&t.stop&&t.target)) return null; const lo=Math.min(t.stop,t.target,t.price??t.entry), hi=Math.max(t.stop,t.target,t.price??t.entry);
  const pad=(hi-lo)*0.12||1, a=lo-pad, b=hi+pad, x=v=>((v-a)/(b-a)*100); const L=el("div",{class:"ladder"});
  const e=x(t.entry), s=x(t.stop), g=x(t.target);
  L.append(el("div",{class:"lbar",style:`left:${Math.min(s,e)}%;width:${Math.abs(e-s)}%;background:linear-gradient(90deg,rgba(220,60,61,.9),rgba(220,60,61,.35))`}));
  L.append(el("div",{class:"lbar",style:`left:${Math.min(e,g)}%;width:${Math.abs(g-e)}%;background:linear-gradient(90deg,rgba(10,172,35,.35),rgba(10,172,35,.9))`}));
  [[s,"stop-loss",t.stop,"#ff8384"],[e,"entry",t.entry,"#e8eef7"],[g,"target",t.target,"#4fd765"]].forEach(([p,lab,v,c])=>{
    L.append(el("div",{class:"lmark",style:`left:${p}%;background:${c}`})); L.append(el("div",{class:"llab num",style:`left:${p}%;color:${c}`},lab+" "+P(v)));});
  if(t.price!=null){const dot=el("div",{class:"price",style:`left:${x(t.entry)}%`,title:"latest price "+P(t.price)});
    L.append(dot); L.append(el("div",{class:"ltop num",style:`left:${x(t.price)}%`},"now "+P(t.price)));
    requestAnimationFrame(()=>requestAnimationFrame(()=>dot.style.left=x(t.price)+"%"));}
  return L;}
function drawTrades(){const box=$("trades"); box.innerHTML="";
  if(!DATA.trades.length){box.append(el("div",{class:"empty"},"No trade sized yet. When a stock triggers: ask Claude to plan the exit, size it and check it. It appears here."));return;}
  DATA.trades.forEach(t=>{const c=el("div",{class:"trade"});
    c.append(el("div",{class:"thead"},el("span",{class:"side"},t.side),el("span",{class:"sym"},t.symbol),
      el("span",{class:"muted"},(t.qty!=null?t.qty+" shares":"")+(t.setup?" \u00b7 "+t.setup.toUpperCase():"")+(t.entry_time?" \u00b7 triggered "+t.entry_time:"")),
      el("span",{style:"margin-left:auto"},badge(t))));
    if(t.stale) c.append(el("div",{class:"badge b-warn",style:"margin-top:8px"},"! sized on "+t.stale+", not today: size it again before trading"));
    const lad=ladder(t); if(lad) c.append(lad);
    c.append(el("div",{class:"nums num"},
      el("div",{},el("small",{},"capital"),el("b",{},R(t.capital)),el("small",{},DATA.capital.budget?Math.round(100*t.capital/DATA.capital.budget)+"% of budget":"")),
      el("div",{},el("small",{},"at risk (stop)"),el("b",{style:"color:#ff8384"},R(t.risk)),el("small",{},DATA.capital.per_trade?"limit "+R(DATA.capital.per_trade):"")),
      el("div",{},el("small",{},"reward (target)"),el("b",{style:"color:#4fd765"},R(t.reward)),el("small",{},t.rr?t.rr.toFixed(1)+" : 1":"")),
      el("div",{},el("small",{},"entry"),el("b",{},t.type==="limit"?"limit "+P(t.entry):"market"),el("small",{},"about "+P(t.entry)))));
    if(t.odds&&t.odds.target!=null){const o=t.odds, pt=Math.round(o.target*1000)/10, ps=Math.round(o.stop*1000)/10, pn=Math.max(0,Math.round((100-pt-ps)*10)/10);
      const bar=el("div",{class:"obar"},el("i",{style:"width:0;background:#0aac23"}),el("i",{style:"width:0;background:#dc3c3d"}),el("i",{style:"width:0;background:#5d6b84"}));
      c.append(el("div",{class:"odds"},el("div",{class:"row"},el("b",{},"Time Machine: "+(o.replays||10000).toLocaleString("en-IN")+" replays"),el("span",{class:"muted"},o.verdict||"")),bar,
        el("div",{class:"row num"},el("span",{style:"color:#4fd765"},"\u25b2 target first "+pt+"%"),el("span",{style:"color:#ff8384"},"\u25bc stop first "+ps+"%"),el("span",{class:"faint"},"neither "+pn+"%"))));
      requestAnimationFrame(()=>requestAnimationFrame(()=>{const [g,r,n]=bar.children; g.style.width=pt+"%"; r.style.width=ps+"%"; n.style.width=pn+"%";}));}
    if(t.verdict==="BLOCK") c.append(el("div",{class:"how",style:"border-color:rgba(220,60,61,.5);background:rgba(220,60,61,.07)"},el("b",{},"Skip it: "),t.reasons.join("; ")));
    else if(!t.status){const app=DATA.broker==="groww"?"Groww":"your broker's";
      c.append(el("div",{class:"how"},el("b",{},"Place it in the "+app+" app"),el("ol",{},
        el("li",{},t.side+" "+(t.qty??"")+" "+t.symbol.replace(/\.(NS|BO)$/,"")+" \u00b7 Intraday \u00b7 "+(t.type==="limit"?"Limit "+P(t.entry):"Market")),
        el("li",{},"once it fills: stop-loss "+P(t.stop)+(t.target?" and target "+P(t.target):"")),
        el("li",{},"tell Claude the fill price, so today's risk updates"))));}
    box.append(c);});}
function drawCapital(){const c=DATA.capital, b=$("capital"); b.innerHTML="";
  const pct=(a,b)=>b?Math.min(100,Math.round(100*a/b)):0; const riskPct=pct(c.at_risk,c.per_day), tPct=pct(c.taken,c.max_trades);
  const col=p=>p>=100?"var(--bad)":p>=50?"var(--warn)":"var(--good)";
  b.append(el("div",{class:"muted"},"Budget"),el("div",{class:"big num"},R(c.budget)));
  const m1=el("i",{style:`background:${col(riskPct)}`}), m2=el("i",{style:`background:${col(tPct)}`});
  b.append(el("div",{style:"margin-top:14px"},el("div",{class:"row"},el("span",{},"Loss at risk today"),el("b",{class:"num"},R(c.at_risk)+" / "+R(c.per_day))),el("div",{class:"meter"},m1),
    el("div",{class:"row muted"},el("span",{},riskPct>=100?"\u2715 limit reached: no more trades today":"\u2713 "+R(Math.max(0,(c.per_day||0)-c.at_risk))+" left"),el("span",{},riskPct+"%"))));
  b.append(el("div",{style:"margin-top:14px"},el("div",{class:"row"},el("span",{},"Trades today"),el("b",{class:"num"},c.taken+" / "+c.max_trades)),el("div",{class:"meter"},m2),
    el("div",{class:"row muted"},el("span",{},c.taken>=c.max_trades?"\u2715 done for the day":"\u2713 "+(c.max_trades-c.taken)+" left"),el("span",{},tPct+"%"))));
  b.append(el("div",{class:"kv num"},el("span",{},"Max loss a trade"),el("b",{},R(c.per_trade)),el("span",{},"Max loss a day"),el("b",{},R(c.per_day)),
    el("span",{},"In open trades"),el("b",{},R(c.in_trades)),el("span",{},"Entries"),el("b",{},hhmm(DATA.clock.first)+" to "+hhmm(DATA.clock.last)+" "+DATA.tz),
    el("span",{},"Flat by"),el("b",{},DATA.flat_by+" "+DATA.tz)));
  requestAnimationFrame(()=>requestAnimationFrame(()=>{m1.style.width=Math.max(riskPct,1)+"%"; m2.style.width=Math.max(tPct,1)+"%";}));}
function drawWatch(){const w=DATA.watchlist, b=$("watch"); b.innerHTML="";
  if(!w.hits.length){b.append(el("div",{class:"empty"},"No scan yet today. Ask Claude: scan the Nifty 50."));return;}
  b.append(el("div",{class:"muted",style:"margin-bottom:8px"},w.count+" stocks with a setup"+(w.as_of?" \u00b7 data "+w.as_of:"")+(w.count>w.hits.length?" \u00b7 top "+w.hits.length+" shown":"")));
  const tb=el("tbody"); w.hits.forEach(h=>{const rs=h.rsi==null?null:el("span",{class:"rsi",title:"RSI "+h.rsi},el("i",{style:`left:calc(${Math.max(0,Math.min(100,h.rsi))}% - 2px);background:${h.rsi<30?"#f18a59":h.rsi>70?"#fbb315":"#338ced"}`}));
    tb.append(el("tr",{},el("td",{},el("b",{},h.symbol)),el("td",{},h.setups.map(s=>el("span",{class:"chip"},s.replace(/_/g," ")))),
      el("td",{class:"num"},h.price!=null?P(h.price):"-"),el("td",{class:"num"},rs,h.rsi!=null?h.rsi.toFixed(0):"")));});
  b.append(el("table",{},el("thead",{},el("tr",{},el("th",{},"stock"),el("th",{},"setup"),el("th",{},"price"),el("th",{},"RSI"))),tb));}
function drawAlerts(){const a=$("alerts"), l=$("log"); a.innerHTML=""; l.innerHTML="";
  if(!DATA.alerts.length) a.append(el("div",{class:"empty"},"No alerts for today. After you place a trade: \u201cset alerts from the plan\u201d."));
  else {const tb=el("tbody"); DATA.alerts.forEach(r=>tb.append(el("tr",{},el("td",{},r.rang?el("span",{class:"badge b-warn"},"! rang"):el("span",{class:"badge b-info"},"\u25cb armed")),
      el("td",{},el("b",{},r.symbol||"")),el("td",{},r.type),el("td",{class:"num"},r.price!=null?P(r.price):(r.at||"")),el("td",{class:"muted"},r.label))));
    a.append(el("table",{},tb));}
  l.append(el("div",{class:"muted",style:"margin-bottom:6px"},"Today's log"));
  if(!DATA.log.length) l.append(el("div",{class:"faint"},"Nothing taken yet today."));
  else {const tb=el("tbody"); DATA.log.forEach(r=>tb.append(el("tr",{},el("td",{class:"num"},r.at),el("td",{},(r.side||"").toUpperCase()+" "+(r.qty||"")+" "+(r.symbol||"")),
      el("td",{},r.status),el("td",{class:"num"},r.risk!=null?R(r.risk)+" at risk":"")))); l.append(el("table",{},tb));}}
function drawAll(){drawTimeline(); drawSteps(); drawTrades(); drawCapital(); drawWatch(); drawAlerts(); tick();}
drawAll(); setInterval(tick,1000);
let last=Date.now();
if(LIVE){ setInterval(async()=>{ try{const r=await fetch("data.json",{cache:"no-store"}); if(!r.ok) return; const d=await r.json();
    const changed=JSON.stringify(d)!==JSON.stringify(DATA); DATA=d; base={server:Date.parse(DATA.now+"Z"),client:Date.now()}; last=Date.now(); if(changed) drawAll();}catch(e){} },15000);
  setInterval(()=>{const s=Math.round((Date.now()-last)/1000); $("age").textContent=s<20?"live":"updated "+s+"s ago";},1000);}
else $("age").textContent="snapshot";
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
