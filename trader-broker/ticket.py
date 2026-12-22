#!/usr/bin/env python3
"""Order tickets and the decision log for trader-broker. Standard library only.

This tool never talks to a broker and never places anything. It does its
work around the one moment that matters, your yes:

  show      renders each proposed order as a plain-English ticket plus the
            exact JSON Claude will send to Alpaca's place_stock_order tool.
            A bracket order shows its stop-loss, take-profit and the max loss
            at the stop. An order is READY only if trader-risk passed THIS
            exact order today (matched by fingerprint) and nobody has decided
            on it yet.
  approve   records your explicit yes for ONE order, with your reply word for
            word. It refuses "yes to all", "sure", "ok", a yes that names a
            different stock or amount, and any order that is not READY.
  decline   records a no.
  result    records what happened after the Allow once / Deny card:
            placed (with the broker's order id), denied, or failed.
  fill      records a fill in trader/portfolio.json (cash and shares).
  flatten   builds a sell ticket that closes a symbol's open position by
            flat_by. It still goes through trader-risk and your yes.
  log       prints today's decisions.

    python3 ticket.py show                    # every order, READY or not
    python3 ticket.py show --index 1 --json   # one ticket as JSON
    python3 ticket.py approve --index 1 --reply "yes"
    python3 ticket.py result --index 1 --status placed --broker-id 61e6...
    python3 ticket.py fill --symbol TSLA --side buy --qty 8 --price 364.20
    python3 ticket.py flatten --symbol TSLA --qty 8
    python3 ticket.py log

Everything is written to trader/state/broker.json (append only). Dates are
New York dates; --now "2026-10-19 10:15" pins the clock.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

ALPACA_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                 "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                 "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                 "stop_loss_limit_price", "advanced_instructions")
STRING_FIELDS = ("qty", "notional", "limit_price", "stop_price", "trail_price", "trail_percent",
                 "take_profit_limit_price", "stop_loss_stop_price", "stop_loss_limit_price")
TIF_WORDS = {"day": "good for today", "gtc": "good until canceled", "opg": "at the open",
             "cls": "at the close", "ioc": "immediate or cancel", "fok": "fill or kill"}
YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DEFAULT_BROKER = "alpaca"
FLAT_BY = "15:55"
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later",
               "hold", "unless", "if"}


# ---------------------------------------------------------------- market: US (default) or India
# Written for the NYSE. With TRADER_MARKET=IN in the environment, or "market": "IN"
# in trader/config.json, it runs on the NSE instead: India time (IST, UTC+5:30, no
# daylight saving), 9:15 AM to 3:30 PM, the NSE holiday list, no early closes,
# Yahoo's NSE / BSE symbols kept as they are (RELIANCE.NS, BAJAJ-AUTO.NS, M&M.NS,
# 500325.BO) and rupees. The NYSE_* names below then hold the NSE calendar, so the
# rest of the code is the same for both markets.

INDIA_SUFFIXES = (".NS", ".BO")


def _market():
    m = os.environ.get("TRADER_MARKET")
    if not m:
        try:
            with open(os.path.join("trader", "config.json"), encoding="utf-8") as fh:
                m = json.load(fh).get("market")
        except (OSError, ValueError, AttributeError):
            m = None
    return "IN" if str(m or "").strip().upper() in ("IN", "INDIA", "NSE", "BSE") else "US"


MARKET = _market()
INDIA = MARKET == "IN"
if INDIA:
    DEFAULT_BROKER = "groww"  # by hand in the Groww app: nothing is ever sent ("kite" for Zerodha's MCP)
    FLAT_BY = "15:15"


class TicketError(Exception):
    pass


# ---------------------------------------------------------------- time (New York, no tz files)

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    """Hours from UTC for New York: -4 in daylight time, -5 otherwise.
    DST runs from 2:00 a.m. on the second Sunday of March to 2:00 a.m. on the
    first Sunday of November (US rule since 2007)."""
    if INDIA:
        return 5.5  # IST is UTC+5:30 all year
    y = utc.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))   # 2:00 EST
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))    # 2:00 EDT
    naive = utc.replace(tzinfo=None)
    return -4 if start <= naive < end else -5


def to_eastern(utc):
    return utc.replace(tzinfo=None) + datetime.timedelta(hours=eastern_offset(utc))


def eastern_to_utc(local):
    for off in ((5.5,) if INDIA else (-4, -5)):
        utc = local - datetime.timedelta(hours=off)
        if eastern_offset(utc) == off:
            return utc
    return local - datetime.timedelta(hours=5.5 if INDIA else -5)


def parse_now(text):
    """ISO time -> naive UTC. A time without an offset is taken as New York time."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise TicketError("--now wants a time like \"2026-10-19 10:15\" (New York) or ...Z (UTC)")
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def ny_iso(now_utc):
    """naive UTC -> "2026-10-19T10:15:00-04:00" (New York wall clock with its offset)."""
    mins = int(round(eastern_offset(now_utc) * 60))
    return "%s%s%02d:%02d" % (to_eastern(now_utc).replace(microsecond=0).isoformat(),
                              "-" if mins < 0 else "+", abs(mins) // 60, abs(mins) % 60)


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise TicketError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise TicketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def rec_day(rec):
    """The trading day a decision belongs to: its "date" (the day it was made under), else the day of "at"."""
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


# ---------------------------------------------------------------- the order

def fingerprint(order):
    """Same function as trader-risk/check.py: identifies the exact order."""
    core = {k: order[k] for k in ALPACA_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _str_num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f == int(f) else repr(f)
    return str(v)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def tool_input(order):
    """The exact arguments for place_stock_order: Alpaca's parameter names,
    numbers as strings (its signature types qty, notional and prices as str).
    "why" and "plan" are ours and are never sent."""
    out = {}
    for k in ALPACA_FIELDS:
        if k in order and order[k] is not None:
            out[k] = _str_num(order[k]) if k in STRING_FIELDS else order[k]
    return out


# Brokers you place orders with by hand: the tool never sends anything to them.
MANUAL_BROKERS = {"groww": "Groww", "manual": "your broker"}


def _lim(cfg, name):
    """A money limit from the config: the rupee name (_inr) first, then the US name (_usd)."""
    for k in (name + "_inr", name + "_usd"):
        if _f(cfg.get(k)) is not None:
            return _f(cfg[k])
    return None


def manual_lines(order, broker):
    """What to do by hand, in plain words: nothing is sent to any broker."""
    app = MANUAL_BROKERS.get(broker, "your broker")
    side = str(order.get("side", "")).upper()
    q = _str_num(order.get("qty"))
    sym = str(order.get("symbol", "?")).upper()
    base = sym.rsplit(".", 1)[0] if sym.endswith((".NS", ".BO")) else sym
    typ = str(order.get("type", "market")).lower()
    how = "limit %s" % _p(order["limit_price"]) if typ == "limit" and order.get("limit_price") else "market"
    stop, target = order.get("stop_loss_stop_price"), order.get("take_profit_limit_price")
    plan = order.get("plan") or {}
    if plan.get("product") == "delivery":
        out = ["  BY HAND, nothing is sent: in the %s app, %s %s %s, Delivery, %s." % (app, side, q, base, how)]
        if stop is not None:
            out.append("  Once it fills: set a GTT stop-loss to sell %s at %s%s." % (
                q, _p(stop), (" and a GTT target at %s" % _p(target)) if target is not None else ""))
            out.append("  (A GTT stays for days; a plain stop-loss order ends at the close and must be placed")
            out.append("  again each morning. Groww may ask you to authorise the sell with CDSL TPIN.)")
        out.append("  Once it fills, record it: holdings.py add %s --price FILL. Sell by %s if neither has hit." % (
            sym, plan.get("hold_until") or "the plan's sell-by day"))
        return out
    out = ["  BY HAND, nothing is sent: in the %s app, %s %s %s, intraday, %s." % (app, side, q, base, how)]
    if stop is not None or target is not None:
        out.append("  Once it fills, set the exit: %s%s%s." % (
            "stop-loss %s" % _p(stop) if stop is not None else "",
            " and " if stop is not None and target is not None else "",
            "target %s" % _p(target) if target is not None else ""))
        out.append("  (Use the app's stop-loss / target on the intraday order if it offers them; otherwise")
        out.append("  place the stop-loss sell yourself and watch the target with trader-alerts.)")
    return out


def _today_records(state, today):
    """Today's taken orders, one per order: the latest record for each (a yes, then "placed",
    is one trade, not two)."""
    latest_by = {}
    for r in (state or {}).get("orders", []):
        if r.get("date") == today:
            latest_by[r.get("fingerprint") or id(r)] = r
    return [r for r in latest_by.values() if r.get("status") in ("approved", "placed", "filled")]


def daily_sheet(orders, cfg, risk, state, today):
    """The day's plan on one page: capital, limits, and each trade by hand."""
    budget = _f(cfg.get("budget"))
    per_trade = _lim(cfg, "max_loss_per_trade")
    per_day = _lim(cfg, "max_daily_loss")
    max_trades = cfg.get("max_trades_per_day")
    taken = [r for r in _today_records(state, today) if r.get("kind", "entry") == "entry"
             and r.get("product") != "delivery"]   # delivery trades have their own section below
    used = sum(_f(r.get("max_loss")) or 0 for r in taken)
    broker = str(cfg.get("broker", DEFAULT_BROKER)).lower()
    app = MANUAL_BROKERS.get(broker, broker.title() if broker else "your broker")
    out = ["DAILY TRADE SHEET for %s. Place each trade yourself in the %s app: nothing is sent."
           % (today, app), ""]
    out.append("Capital")
    out.append("  budget %s | max loss a trade %s | max loss today %s | at most %s trades"
               % (_money(budget) if budget else "-", _money(per_trade) if per_trade else "-",
                  _money(per_day) if per_day else "-", max_trades if max_trades else "-"))
    out.append("  taken today: %d trade%s | %s at risk%s" % (
        len(taken), "" if len(taken) == 1 else "s", _money(used),
        " | %s of today's loss limit left" % _money(max(per_day - used, 0)) if per_day else ""))
    out.append("  entries %s to %s, flat by %s (IST in India mode)" % (
        cfg.get("no_entries_before", "-"), cfg.get("no_entries_after", "-"), cfg.get("flat_by", FLAT_BY)))
    out.append("")
    total_cap = total_risk = 0.0
    n = 0
    for i, o in enumerate(orders, 1):
        ready, label, rv = status_of(o, risk, state, today)
        side = str(o.get("side", "")).upper()
        q = _f(o.get("qty"))
        plan = o.get("plan") or {}
        entry = _f(o.get("limit_price")) or _f(plan.get("entry"))
        stop, target = _f(o.get("stop_loss_stop_price")) or _f(plan.get("stop")), \
            _f(o.get("take_profit_limit_price")) or _f(plan.get("target"))
        loss, _ = max_loss(o)
        verdict = (rv or {}).get("verdict") or "not checked"
        out.append("%d. %s %s %s%s  [risk check: %s]" % (
            i, side, _str_num(o.get("qty")), str(o.get("symbol", "?")).upper(),
            ("  DELIVERY, hold to %s" % plan.get("hold_until")) if plan.get("product") == "delivery" else "",
            verdict))
        typ = str(o.get("type", "market")).lower()
        out.append("   entry      %s" % ("limit %s" % _p(entry) if typ == "limit" and entry
                                         else "market (about %s)" % _p(entry) if entry else "market"))
        if stop:
            out.append("   stop-loss  %s" % _p(stop))
        if target:
            out.append("   target     %s" % _p(target))
        if q and entry:
            cap = q * entry
            out.append("   capital    %s%s" % (_money(round(cap, 2)), " (%d%% of the budget)"
                                                % round(100 * cap / budget) if budget else ""))
            if side == "BUY":
                total_cap += cap
        if loss is not None:
            line = "   at risk    %s if the stop fills at %s" % (_money(loss), _p(stop))
            if _f(plan.get("charges_at_stop")):
                line += " | Groww charges %s included" % _money(_f(plan["charges_at_stop"]))
            if per_trade:
                line += " (limit %s)" % _money(per_trade)
            out.append(line)
            total_risk += loss
        if q and entry and target:
            gain = round(abs(target - entry) * q, 2)
            rr = abs(target - entry) / abs(entry - stop) if stop and entry != stop else None
            net = _f(plan.get("reward_net"))
            out.append("   reward     %s at the target%s%s" % (
                _money(gain), (" | %s after charges" % _money(net)) if net is not None else "",
                " | %.1f : 1" % rr if rr else ""))
        if o.get("why"):
            out.append("   why        %s" % o["why"])
        if verdict != "PASS":
            out.append("   SKIP IT: %s" % label)
        n += 1
        out.append("")
    out.append("If every trade on this sheet is taken: %s of capital, %s at risk if every stop is hit%s."
               % (_money(round(total_cap, 2)), _money(round(total_risk, 2)),
                  " (today's loss limit is %s)" % _money(per_day) if per_day else ""))
    out.extend(holdings_lines(cfg))
    out.append("After a fill, tell Claude the price so it is logged (ticket.py fill). Close every intraday "
               "trade by %s. Not financial advice." % cfg.get("flat_by", FLAT_BY))
    return "\n".join(out)


def holdings_lines(cfg, path=os.path.join("trader", "holdings.json")):
    """The open delivery (CNC) holdings, from trader-broker/holdings.py, for the sheet."""
    doc = read_json(path, "holdings", required=False) or {}
    held = [h for h in doc.get("open", []) if isinstance(h, dict)]
    if not held:
        return []
    out = ["", "Delivery holdings (%d open%s)" % (len(held), (", limit %s" % cfg["max_open_deliveries"])
                                                  if cfg.get("max_open_deliveries") else "")]
    for h in held:
        act = (h.get("last_check") or {}).get("action") or "run holdings.py check"
        out.append("  %s %s @ %s | stop %s | target %s | sell by %s | %s" % (
            _str_num(h.get("qty")), str(h.get("symbol", "?")).upper(), _p(h.get("price")), _p(h.get("stop")),
            _p(h.get("target")) if h.get("target") else "-", h.get("hold_until") or "-", act))
    out.append("")
    return out


def cmd_sheet(a):
    orders, cfg, risk, state, today, now = _load(a)
    print(daily_sheet(orders, cfg, risk, state, today))
    return 0


def kite_calls(order):
    """The exact arguments for the Kite MCP server's "orders" tool (github.com/zerodha/kite-mcp-server),
    one dict per call: the entry, then for a bracket the stop-loss as an SL-M order once the entry fills.
    Kite has no bracket orders and no OCO for intraday (MIS) orders, so the take-profit is not sent: the
    target is watched by trader-alerts and closed by hand. Raises TicketError for what Kite cannot take."""
    sym = str(order.get("symbol", "")).upper()
    if sym.endswith(".NS"):
        exchange, tsym = "NSE", sym[:-3]
    elif sym.endswith(".BO"):
        exchange, tsym = "BSE", sym[:-3]
    else:
        raise TicketError("Kite trades NSE / BSE symbols (RELIANCE.NS), not %s" % sym)
    q = _f(order.get("qty"))
    if not q or q != int(q):
        raise TicketError("Kite takes whole shares only: %s has no whole-share qty (size it with "
                          "--whole-shares)" % sym)
    side = str(order.get("side", "")).upper()
    typ = str(order.get("type", "market")).lower()
    entry = {"mode": "place", "variety": "regular", "exchange": exchange, "tradingsymbol": tsym,
             "transaction_type": side, "quantity": int(q), "product": "MIS", "validity": "DAY"}
    if typ == "market":
        entry["order_type"] = "MARKET"
    elif typ == "limit" and _f(order.get("limit_price")):
        entry["order_type"] = "LIMIT"
        entry["price"] = _f(order["limit_price"])
    else:
        raise TicketError("this Kite ticket takes market or limit orders, not %r" % typ)
    calls = [entry]
    stop = _f(order.get("stop_loss_stop_price"))
    if stop:
        calls.append(dict(entry, transaction_type="SELL" if side == "BUY" else "BUY", order_type="SL-M",
                          trigger_price=stop))
        calls[-1].pop("price", None)
    return calls


def _money(v):
    f = float(v)
    s = "{:,.2f}".format(f)
    return "$" + (s[:-3] if s.endswith(".00") else s)


def _p(v):
    return "%.2f" % float(v)


def is_bracket(order):
    oc = str(order.get("order_class") or "").lower()
    legs = order.get("take_profit_limit_price") is not None or order.get("stop_loss_stop_price") is not None
    return oc == "bracket" or (not oc and legs)


def max_loss(order):
    """(dollars, stop) lost if the stop fills exactly at the stop, or (None, stop)."""
    stop = _f(order.get("stop_loss_stop_price")) or _f((order.get("plan") or {}).get("stop"))
    q = _f(order.get("qty"))
    if not stop or not q:
        return None, stop
    plan = order.get("plan") or {}
    if str(order.get("type", "market")) == "limit" and _f(order.get("limit_price")):
        entry = _f(order["limit_price"])
    elif _f(plan.get("max_loss")) is not None:
        return round(_f(plan["max_loss"]), 2), stop
    else:
        entry = _f(plan.get("entry"))
    if not entry:
        return None, stop
    risk = abs(entry - stop)
    return round(q * int(round(risk * 100)) / 100.0, 2), stop


def plain_parts(order):
    """The ticket in plain words, one part per line."""
    side = str(order.get("side", "")).upper()
    sym = order.get("symbol", "?")
    typ = str(order.get("type", "market"))
    tif = TIF_WORDS.get(str(order.get("time_in_force", "day")), order.get("time_in_force"))
    if is_bracket(order):
        how = "limit %s" % _p(order["limit_price"]) if typ == "limit" and order.get("limit_price") else typ
        parts = ["%s %s %s, %s, %s" % (side, _str_num(order.get("qty")), sym, how, tif)]
        if order.get("stop_loss_stop_price") is not None:
            leg = "stop-loss %s" % _p(order["stop_loss_stop_price"])
            if order.get("stop_loss_limit_price") is not None:
                leg += " (limit %s)" % _p(order["stop_loss_limit_price"])
            parts.append(leg)
        if order.get("take_profit_limit_price") is not None:
            parts.append("take-profit %s" % _p(order["take_profit_limit_price"]))
        loss, stop = max_loss(order)
        if loss is not None:
            parts.append("max loss about %s if the stop fills at %s (it can fill worse in a fast market)"
                         % (_money(loss), _p(stop)))
        return parts
    if order.get("notional") is not None:
        what = "%s of %s" % (_money(order["notional"]), sym)
    else:
        q = _str_num(order.get("qty"))
        what = "%s share%s of %s" % (q, "" if q == "1" else "s", sym)
    if typ == "limit":
        how = "limit order at %s" % _money(order.get("limit_price"))
    elif typ == "stop":
        how = "stop order at %s" % _money(order.get("stop_price"))
    elif typ == "stop_limit":
        how = "stop %s, limit %s" % (_money(order.get("stop_price")), _money(order.get("limit_price")))
    else:
        how = "%s order" % typ.replace("_", " ")
    return ["%s %s, %s, %s" % (side, what, how, tif)]


def plain(order):
    """BUY $1,250 of AAPL, market order, good for today
    BUY 8 TSLA, market, good for today / stop-loss 358.32 / take-profit 370.04 / max loss about $46.88 ..."""
    return " / ".join(plain_parts(order))


def amount_numbers(order):
    nums = []
    for k in ("notional", "qty", "limit_price", "stop_loss_stop_price", "take_profit_limit_price",
              "stop_loss_limit_price"):
        if order.get(k) is not None:
            v = _f(order[k])
            if v is not None:
                nums.append(v)
    loss, _ = max_loss(order)
    if loss is not None:
        nums.append(loss)
    return nums


def parse_yes(reply, order, batch_symbols=()):
    """Is this reply an explicit yes for THIS one order? Returns (ok, why)."""
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = str(order.get("symbol", "")).upper()
    tokens = set(re.findall(r"[A-Z][A-Z.\-]{0,6}", raw.upper()))
    others = {s.upper() for s in batch_symbols} - {sym}
    named = tokens & others
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (
                ", ".join(_str_num(n) for n in nums), plain(order))
    return True, "explicit yes for %s" % plain(order)


# ---------------------------------------------------------------- state

def load_state(path):
    return read_json(path, "broker state", required=False) or {"orders": []}


def latest(state, fp, today):
    """The latest decision recorded today for this fingerprint, or None."""
    found = None
    for rec in state.get("orders", []):
        if rec.get("fingerprint") == fp and rec_day(rec) == today:
            found = rec
    return found


def risk_verdict(risk, fp, today):
    if not risk:
        return None, "trader-risk has not checked these orders (run check.py)"
    if risk.get("date") != today:
        return None, "the risk check is from %s, not today; run check.py again" % risk.get("date")
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            return r, None
    return None, "this exact order was not in the last risk check (it changed or is new); run check.py again"


def status_of(order, risk, state, today):
    """(ready, label, risk_result)"""
    fp = fingerprint(order)
    rv, why = risk_verdict(risk, fp, today)
    if rv is None:
        return False, "NOT READY: " + why, None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        st = rec.get("status")
        if st == "approved":
            return False, "APPROVED by you at %s, waiting for the place_stock_order call" % rec.get("at"), rv
        return False, "DONE: %s at %s" % (st, rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


def kind_of(order, rv):
    """entry or exit, as trader-risk saw it (older checks: a buy is an entry)."""
    if rv and rv.get("kind"):
        return rv["kind"]
    return "entry" if str(order.get("side", "")).lower() == "buy" else "exit"


# ---------------------------------------------------------------- rendering

def render(order, idx, total, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    broker = str(cfg.get("broker", DEFAULT_BROKER)).lower()
    paper = cfg.get("paper", True)
    acct = "PAPER account" if paper else "LIVE ACCOUNT, REAL MONEY"
    name = {"ibkr": "Interactive Brokers", "kite": "Zerodha Kite"}.get(broker, "Alpaca")
    if broker in MANUAL_BROKERS:
        name, acct = MANUAL_BROKERS[broker].replace("your broker", "by hand"), "BY HAND (nothing is sent)"
    if broker == "kite" and paper:
        acct = "PAPER (Kite has no paper account: nothing is sent)"
    lines = ["ORDER %d of %d, %s, %s" % (idx, total, acct, name)]
    for part in plain_parts(order):
        lines.append("  " + part)
    if order.get("why"):
        lines.append("  why: " + order["why"])
    lines.append("  " + label)
    for w in (rv or {}).get("warnings", []):
        lines.append("  note: " + w)
    if broker == "ibkr":
        lines.append("  Claude drafts this with the Interactive Brokers connector. IBKR sends it to your")
        lines.append("  IBKR account, and it only goes to the market after you approve it there.")
    elif broker == "kite":
        lines += kite_lines(order, paper)
    elif broker in MANUAL_BROKERS:
        lines += manual_lines(order, broker)
    else:
        lines.append("  Claude will call place_stock_order with exactly:")
        for l in json.dumps(tool_input(order), indent=2).splitlines():
            lines.append("    " + l)
        if is_bracket(order):
            lines.append("  Alpaca places the entry, then the stop-loss and the take-profit as two orders")
            lines.append("  that cancel each other: when one fills, the other is canceled.")
    if ready and (broker in MANUAL_BROKERS or (broker == "kite" and paper)):
        lines.append("  Reply \"yes\" to log it as taken (you place it yourself), or \"no\" to skip it.")
    elif ready:
        lines.append("  Reply \"yes\" to place this one order, or \"no\" to skip it.")
        if broker == "kite":
            lines.append("  Claude's own card asks again, then Kite asks you to approve it in its own form.")
        elif broker != "ibkr":
            lines.append("  Claude's own card then asks again: Allow once places it, Deny stops it.")
    return "\n".join(lines), ready


def kite_lines(order, paper):
    try:
        calls = kite_calls(order)
    except TicketError as e:
        return ["  KITE CANNOT TAKE THIS ORDER: %s." % e]
    if paper:
        out = ["  Kite has no paper trading, so nothing goes to Zerodha (\"paper\": true). To take it, place",
               "  it yourself in the Kite app: %s %d %s on %s, %s, intraday (MIS)."
               % (calls[0]["transaction_type"], calls[0]["quantity"], calls[0]["tradingsymbol"],
                  calls[0]["exchange"], calls[0]["order_type"].lower())]
        if len(calls) > 1:
            out.append("  Then a stop-loss (SL-M) %s at trigger %s once it fills."
                       % (calls[1]["transaction_type"], _p(calls[1]["trigger_price"])))
        return out
    out = ["  Claude will call the Kite connector's orders tool with exactly:"]
    for l in json.dumps(calls[0], indent=2).splitlines():
        out.append("    " + l)
    if len(calls) > 1:
        out.append("  and once the entry fills, the stop-loss (Kite has no bracket orders):")
        for l in json.dumps(calls[1], indent=2).splitlines():
            out.append("    " + l)
    if order.get("take_profit_limit_price") is not None:
        out.append("  The take-profit %s is NOT sent: Kite has no OCO for intraday orders. trader-alerts"
                   % _p(order["take_profit_limit_price"]))
        out.append("  rings at the target; then cancel the stop and sell (each one a new ticket).")
    out.append("  MIS positions are squared off by Zerodha around 3:20 PM if still open.")
    return out


def ticket_json(order, idx, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    loss, stop = max_loss(order)
    if str(cfg.get("broker", DEFAULT_BROKER)).lower() == "kite":
        try:
            calls, err = kite_calls(order), None
        except TicketError as e:
            calls, err = [], str(e)
        return {"index": idx, "ready": ready and not err, "status": label if not err else "KITE CANNOT TAKE IT: " + err,
                "plain": plain(order), "fingerprint": fingerprint(order), "paper": bool(cfg.get("paper", True)),
                "broker": "kite", "tool": "orders", "tool_input": calls, "send": not cfg.get("paper", True),
                "why": order.get("why", ""), "bracket": is_bracket(order), "max_loss": loss, "stop": stop}
    if str(cfg.get("broker", DEFAULT_BROKER)).lower() in MANUAL_BROKERS:
        return {"index": idx, "ready": ready, "status": label, "plain": plain(order),
                "fingerprint": fingerprint(order), "paper": bool(cfg.get("paper", True)),
                "broker": str(cfg.get("broker", DEFAULT_BROKER)).lower(), "tool": None, "tool_input": None,
                "send": False, "by_hand": manual_lines(order, str(cfg.get("broker", DEFAULT_BROKER)).lower()),
                "why": order.get("why", ""), "bracket": is_bracket(order), "max_loss": loss, "stop": stop}
    return {"index": idx, "ready": ready, "status": label, "plain": plain(order),
            "fingerprint": fingerprint(order), "paper": bool(cfg.get("paper", True)),
            "broker": cfg.get("broker", DEFAULT_BROKER), "tool": "place_stock_order",
            "tool_input": tool_input(order), "why": order.get("why", ""),
            "bracket": is_bracket(order), "max_loss": loss, "stop": stop}


# ---------------------------------------------------------------- fills -> portfolio

def apply_fill(portfolio_path, cfg, symbol, side, qty, price, date):
    """Record a filled order in trader/portfolio.json: cash and shares, with a
    cost-basis lot per buy (oldest lots are relieved first on a sell)."""
    pf = read_json(portfolio_path, "portfolio", required=False)
    if pf is None:
        budget = cfg.get("budget")
        if not budget:
            raise TicketError("no %s yet and no budget in the config to start it from" % portfolio_path)
        pf = {"cash": float(budget), "positions": []}
    symbol = symbol.upper()
    qty, price = float(qty), float(price)
    if qty <= 0 or price <= 0:
        raise TicketError("a fill needs a positive qty and price")
    cost = round(qty * price, 2)
    pos = None
    for p in pf.setdefault("positions", []):
        if str(p.get("ticker", "")).upper() == symbol:
            pos = p
    if side == "buy":
        if pos is None:
            pos = {"ticker": symbol, "shares": 0.0, "lots": []}
            pf["positions"].append(pos)
        lots = pos.setdefault("lots", [])
        lots.append({"id": "%s-%d" % (symbol, len(lots) + 1), "date": date, "shares": qty, "cost": cost})
        pos["shares"] = round(float(pos.get("shares", 0)) + qty, 6)
        pf["cash"] = round(float(pf.get("cash", 0)) - cost, 2)
    else:
        if pos is None or float(pos.get("shares", 0)) + 1e-9 < qty:
            raise TicketError("cannot record selling %s %s: the portfolio holds %s"
                              % (_str_num(qty), symbol, pos.get("shares", 0) if pos else 0))
        left = qty
        for lot in sorted(pos.get("lots", []), key=lambda l: l.get("date", "")):
            if left <= 1e-9:
                break
            take = min(left, float(lot["shares"]))
            per = float(lot["cost"]) / float(lot["shares"]) if float(lot["shares"]) else 0
            lot["cost"] = round(float(lot["cost"]) - per * take, 2)
            lot["shares"] = round(float(lot["shares"]) - take, 6)
            left -= take
        pos["lots"] = [l for l in pos.get("lots", []) if float(l["shares"]) > 1e-9]
        pos["shares"] = round(float(pos["shares"]) - qty, 6)
        if pos["shares"] <= 1e-9:
            pf["positions"].remove(pos)
        pf["cash"] = round(float(pf.get("cash", 0)) + cost, 2)
    write_json(portfolio_path, pf)
    return pf


def log_fill(state_path, now, today, symbol, side, qty, price):
    """A fill in the log, so trader-risk can count day trades (a buy and a sell the same day)."""
    state = load_state(state_path)
    state.setdefault("orders", []).append({
        "at": ny_iso(now), "date": today, "status": "filled", "symbol": symbol.upper(), "side": side,
        "qty": _str_num(float(qty)), "price": float(price),
        "plain": "%s %s %s at %s" % (side.upper(), _str_num(float(qty)), symbol.upper(), _p(price))})
    write_json(state_path, state)


# ---------------------------------------------------------------- commands

def _clock(a):
    now = parse_now(getattr(a, "now", None))
    today = getattr(a, "today", None) or to_eastern(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", today):
        raise TicketError("--today wants a date like 2026-10-19")
    return now, today


def _load(a):
    doc = read_json(a.orders, "orders file (run trader-budget, or ticket.py flatten, first)")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    if not isinstance(orders, list) or not orders:
        raise TicketError("no orders in %s" % a.orders)
    cfg = read_json(a.config, "config", required=False) or {}
    risk = read_json(a.risk, "risk check", required=False)
    state = load_state(a.state)
    now, today = _clock(a)
    return orders, cfg, risk, state, today, now


def _pick(orders, index):
    if index is None:
        raise TicketError("say which order: --index N")
    if not 1 <= index <= len(orders):
        raise TicketError("there is no order %d (there are %d)" % (index, len(orders)))
    return orders[index - 1]


def cmd_show(a):
    orders, cfg, risk, state, today, now = _load(a)
    picks = [(a.index, _pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    if a.json:
        out = [ticket_json(o, i, cfg, risk, state, today) for i, o in picks]
        print(json.dumps(out[0] if a.index else out, indent=2))
        return 0 if any(t["ready"] for t in out) else 1
    blocks, any_ready = [], False
    for i, o in picks:
        text, ready = render(o, i, len(orders), cfg, risk, state, today)
        blocks.append(text)
        any_ready = any_ready or ready
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. Education and tooling, "
          "not financial advice.")
    return 0 if any_ready else 1


def cmd_approve(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    ready, label, rv = status_of(order, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    ok, why = parse_yes(a.reply, order, [o.get("symbol", "") for o in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again with the ticket for order %d." % (why, a.index))
        return 1
    loss, stop = max_loss(order)
    rec = {"at": ny_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "qty": order.get("qty"), "kind": kind_of(order, rv), "max_loss": loss, "stop": stop,
           "plain": plain(order), "status": "approved", "reply": a.reply,
           "paper": bool(cfg.get("paper", True)), "broker": cfg.get("broker", DEFAULT_BROKER)}
    if (order.get("plan") or {}).get("product") == "delivery":
        rec["product"] = "delivery"
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded your yes for order %d: %s." % (a.index, plain(order)))
    broker = str(cfg.get("broker", DEFAULT_BROKER)).lower()
    if broker == "ibkr":
        print("Now draft it with the Interactive Brokers connector; approve it in your IBKR account.")
    elif broker in MANUAL_BROKERS:
        print("Nothing is sent: place it yourself in the %s app if you take it." % MANUAL_BROKERS[broker])
        print("Then: ticket.py result --index %d --status placed|failed, and ticket.py fill ... once it fills."
              % a.index)
    elif broker == "kite" and cfg.get("paper", True):
        print("Kite has no paper account, so nothing is sent: place it yourself in the Kite app if you take it.")
        print("Then: ticket.py result --index %d --status placed|failed, and ticket.py fill ... once it fills."
              % a.index)
    elif broker == "kite":
        try:
            calls = kite_calls(order)
        except TicketError as e:
            raise TicketError("recorded, but Kite cannot take it: %s" % e)
        print("Now call the Kite connector's orders tool with exactly:")
        print(json.dumps(calls[0], indent=2))
        if len(calls) > 1:
            print("Once it fills, the stop-loss (its own ticket, its own yes):")
            print(json.dumps(calls[1], indent=2))
        print("Claude's card shows Allow once / Deny, then Kite asks for its own approval. Then: ticket.py "
              "result --index %d --status placed|denied|failed" % a.index)
    else:
        print("Now call place_stock_order with exactly:")
        print(json.dumps(tool_input(order), indent=2))
        print("Claude's card shows Allow once / Deny. Then: ticket.py result --index %d --status "
              "placed|denied|failed" % a.index)
    return 0


def cmd_decline(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    rec = {"at": ny_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "plain": plain(order), "status": "declined", "reply": a.reply or "no"}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded: you said no to order %d (%s). Nothing was sent." % (a.index, plain(order)))
    return 0


def cmd_result(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    if not rec or rec.get("status") != "approved":
        raise TicketError("order %d has no yes recorded today; a result can only follow an approval" % a.index)
    new = {"at": ny_iso(now), "date": today, "index": a.index, "fingerprint": fp, "symbol": rec["symbol"],
           "side": rec["side"], "plain": rec["plain"], "status": a.status}
    for k in ("qty", "kind", "max_loss", "stop", "product"):
        if rec.get(k) is not None:
            new[k] = rec[k]
    if a.broker_id:
        new["broker_order_id"] = a.broker_id
    if a.note:
        new["note"] = a.note
    state["orders"].append(new)
    write_json(a.state, state)
    print("Recorded order %d as %s." % (a.index, a.status))
    if a.status == "placed" and a.filled_qty and a.filled_price:
        apply_fill(a.portfolio, cfg, rec["symbol"], rec["side"], a.filled_qty, a.filled_price, today)
        log_fill(a.state, now, today, rec["symbol"], rec["side"], a.filled_qty, a.filled_price)
        print("Added the fill to %s." % a.portfolio)
    elif a.status == "placed":
        print("When it fills, record it: ticket.py fill --symbol %s --side %s --qty Q --price P"
              % (rec["symbol"], rec["side"]))
        if rec.get("kind") == "entry" and is_bracket(order):
            print("When the stop-loss or the take-profit fills later, record that sell the same way.")
    return 0


def cmd_fill(a):
    cfg = read_json(a.config, "config", required=False) or {}
    now = parse_now(a.now)
    date = a.date or to_eastern(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise TicketError("--date wants a date like 2026-10-19")
    pf = apply_fill(a.portfolio, cfg, a.symbol, a.side, a.qty, a.price, date)
    log_fill(a.state, now, date, a.symbol, a.side, a.qty, a.price)
    print("Recorded %s %s %s at %s on %s in %s. Cash now %s." % (a.side, a.qty, a.symbol.upper(),
                                                                _money(a.price), date, a.portfolio,
                                                                _money(pf["cash"])))
    return 0


def cmd_flatten(a):
    cfg = read_json(a.config, "config", required=False) or {}
    sym = a.symbol.strip().upper()
    now, today = _clock(a)
    source = "the broker, get_open_position"
    if a.qty is not None:
        qty = _f(a.qty)
        if qty is None or qty <= 0:
            raise TicketError("--qty wants the number of shares you hold, like --qty 8")
    else:
        pf = read_json(a.portfolio, "portfolio", required=False) or {}
        qty = sum(_f(p.get("shares", p.get("qty"))) or 0 for p in pf.get("positions", [])
                  if str(p.get("ticker") or p.get("symbol") or "").upper() == sym)
        source = a.portfolio
        if qty <= 1e-9:
            raise TicketError("nothing to flatten: no %s shares in %s. Check the broker (get_open_position "
                              "%s) and pass --qty if you do hold some" % (sym, a.portfolio, sym))
    plan = read_json(a.plan, "plan", required=False) or {}
    flat_by = (plan.get("flat_by") if str(plan.get("symbol", "")).upper() == sym else None) \
        or cfg.get("flat_by") or FLAT_BY
    order = {"symbol": sym, "side": "sell", "qty": _str_num(qty), "type": "market", "time_in_force": "day",
             "why": "flat by %s New York: closes the %s day trade before the close (qty from %s)"
             % (flat_by, sym, source)}
    old = read_json(a.orders, "orders", required=False)
    replaced = len(old.get("orders", [])) if isinstance(old, dict) else 0
    doc = {"created_by": "trader-broker", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "proposed",
           "paper": bool(cfg.get("paper", True)),
           "note": "Flatten ticket. Nothing is placed until trader-risk passes it and you say yes in the chat.",
           "source": "ticket.py flatten %s on %s" % (sym, today), "orders": [order]}
    write_json(a.orders, doc)
    print("Flatten %s: %s (flat by %s New York)." % (sym, plain(order), flat_by))
    print("Wrote it to %s%s." % (a.orders, (" (it replaced %d earlier proposal%s)"
                                             % (replaced, "" if replaced == 1 else "s")) if replaced else ""))
    if a.qty is None:
        print("The qty comes from %s. Check it against get_open_position %s before you say yes." % (source, sym))
    print("Next:")
    print("  1. trader-risk: check.py. A sell that only closes what you hold is never blocked by the daily")
    print("     limits or the entry window.")
    print("  2. ticket.py show, then the user's yes for this one order.")
    if str(cfg.get("broker", DEFAULT_BROKER)).lower() in MANUAL_BROKERS:
        print("  3. In the app, cancel any open stop-loss or target order for it first, then sell. Intraday")
        print("     positions are squared off by the broker near the close anyway.")
    elif str(cfg.get("broker", DEFAULT_BROKER)).lower() == "kite":
        print("  3. Cancel the open SL-M stop first (Kite orders tool: mode list, then mode cancel), or the")
        print("     stop can fire after you have sold. Zerodha squares off MIS positions around 3:20 PM anyway.")
    else:
        print("  3. If the bracket's stop-loss and take-profit are still open, Alpaca holds these shares for them")
        print("     and rejects a new sell. Cancel them first: get_orders (status open, nested true), then")
        print("     cancel_order_by_id for each open leg (Needs approval). Then place_stock_order with the ticket.")
    return 0


def cmd_log(a):
    state = load_state(a.state)
    now, today = _clock(a)
    rows = [r for r in state.get("orders", []) if a.all or rec_day(r) == today]
    if not rows:
        print("No decisions recorded%s." % ("" if a.all else " today"))
        return 1
    for r in rows:
        extra = (" id " + r["broker_order_id"]) if r.get("broker_order_id") else ""
        reply = (' reply "%s"' % r["reply"]) if r.get("reply") and r["status"] in ("approved", "declined") else ""
        loss = (" max loss %s" % _money(r["max_loss"])) if r.get("max_loss") is not None and r["status"] == "placed" else ""
        idx = ("#%s" % r["index"]) if r.get("index") is not None else "  "
        print("%s  %s %-9s %s%s%s%s" % (r.get("at"), idx, r.get("status"), r.get("plain"), reply, loss, extra))
    placed = sum(1 for r in rows if r.get("status") == "placed")
    print("%d placed%s." % (placed, "" if a.all else " today"))
    return 0


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Order tickets and your yes (trader-broker). Never places orders.")
    sub = ap.add_subparsers(dest="cmd")

    def clock(p):
        p.add_argument("--now", help="pretend it is this New York time, e.g. \"2026-10-19 10:15\"")
        p.add_argument("--today", help="YYYY-MM-DD (default: today in New York)")

    def common(p):
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--risk", default="trader/state/risk.json")
        p.add_argument("--state", default="trader/state/broker.json")
        clock(p)

    p = sub.add_parser("show", help="render the tickets")
    common(p)
    p.add_argument("--index", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("sheet", help="the day's trade sheet: capital, limits, each trade to place by hand")
    common(p)
    p = sub.add_parser("approve", help="record the user's explicit yes for one order")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply", required=True, help="the user's reply, word for word")
    p = sub.add_parser("decline", help="record a no")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply")
    p = sub.add_parser("result", help="record what happened after the Allow once / Deny card")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--status", required=True, choices=["placed", "denied", "failed"])
    p.add_argument("--broker-id")
    p.add_argument("--note")
    p.add_argument("--filled-qty")
    p.add_argument("--filled-price")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p = sub.add_parser("fill", help="record a fill in trader/portfolio.json")
    p.add_argument("--symbol", required=True)
    p.add_argument("--side", required=True, choices=["buy", "sell"])
    p.add_argument("--qty", required=True)
    p.add_argument("--price", required=True)
    p.add_argument("--date", help="YYYY-MM-DD (default: today in New York)")
    p.add_argument("--now")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--state", default="trader/state/broker.json")
    p = sub.add_parser("flatten", help="a sell ticket that closes a symbol's position by flat_by")
    p.add_argument("--symbol", required=True)
    p.add_argument("--qty", help="shares you hold, from get_open_position (default: trader/portfolio.json)")
    p.add_argument("--orders", default="trader/orders.json", help="where the ticket is written")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--config", default="trader/config.json")
    clock(p)
    p = sub.add_parser("log", help="today's decisions")
    p.add_argument("--state", default="trader/state/broker.json")
    clock(p)
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"show": cmd_show, "sheet": cmd_sheet, "approve": cmd_approve, "decline": cmd_decline, "result": cmd_result,
                "fill": cmd_fill, "flatten": cmd_flatten, "log": cmd_log}[a.cmd](a)
    except TicketError as e:
        print("ticket.py: %s" % e, file=sys.stderr)
        return 1


# ---------------------------------------------------------------- India wording
# In India mode everything printed goes through localize(): New York / ET -> IST,
# NYSE -> NSE, $ -> rupees in Indian digit grouping (Rs 1,00,000). US output is untouched.

_WORDING = [
    (re.compile(r"New York time"), "India time (IST)"),
    (re.compile(r"\(New York\)"), "(IST)"),
    (re.compile(r"New York"), "IST"),
    (re.compile(r"\bNYSE\b"), "NSE"),
    (re.compile(r"\bET\b"), "IST"),
]
_DOLLARS = re.compile(r"\$(\d[\d,]*)(\.\d+)?")


def _rupees(m):
    whole, frac = m.group(1).replace(",", ""), m.group(2) or ""
    head, tail = whole[:-3], whole[-3:]
    if head:
        head = ",".join(re.findall(r"\d{1,2}(?=(?:\d\d)*$)", head)) + ","
    return "\u20b9" + head + tail + frac


def localize(text):
    if not INDIA:
        return text
    for rx, new in _WORDING:
        text = rx.sub(new, text)
    return _DOLLARS.sub(_rupees, text)


class _Localized(object):
    """A stdout / stderr wrapper that localizes what is written to it."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        text = localize(text)
        try:
            return self._stream.write(text)
        except UnicodeEncodeError:  # a console that cannot show the rupee sign
            return self._stream.write(text.replace("\u20b9", "Rs "))

    def __getattr__(self, name):
        return getattr(self._stream, name)


def main(argv=None):
    if not INDIA or isinstance(sys.stdout, _Localized):
        return _main(argv)
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _Localized(out), _Localized(err)
    try:
        return _main(argv)
    finally:
        sys.stdout, sys.stderr = out, err


if __name__ == "__main__":
    sys.exit(main())
