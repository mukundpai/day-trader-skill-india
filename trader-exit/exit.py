#!/usr/bin/env python3
"""Exit Planner for trader-exit: sets the stop and the target BEFORE you
enter, so you know when to get out. Standard library only. Long side only.
It never places an order.

    python3 exit.py plan                                    # from trader/entry.json: or-mid stop, 2R target
    python3 exit.py plan --stop or-mid --target 1R --write  # the reel: stop 358.32, target 370.04
    python3 exit.py plan --symbol TSLA --entry 364.18 --or-high 362.18 --or-low 354.47
    python3 exit.py plan --stop atr:1.5 --offline TSLA.json # ATR needs the session's bars
    python3 exit.py plan --symbol NVDA --entry 190.25 --setup level --stop pct:1
    python3 exit.py show                                    # the current trader/plan.json

Stops (a long's stop rounds DOWN to the cent, away from the entry):
  or-mid     the opening-range midpoint (the default for an orb entry)
  or-low     the opening-range low
  price:X    your price
  pct:X      X percent under the entry
  atr:K      K times the 14-bar ATR under the entry, on the session's bars up
             to the entry bar (--offline FILE or Yahoo). With fewer than 14
             bars by then it averages all of them and says so.
  A level setup has no opening-range default: give a stop.

Targets (round half up to the cent):
  2R (default), 1R, 1.5R ...   entry + R x risk, where risk = entry - stop
  price:X                      your price

Refused, with the reason: a stop at or above the entry, a target at or below
it, a risk under 0.05% of the price (too tight to survive the spread), an
entry.json that has not triggered (unless you give --entry), a short (v2
plans longs only).

flat_by (default 15:55, or "flat_by" in trader/config.json): out by then, win
or lose. On a 1:00 p.m. early close it moves up with the close (12:55).
"min_reward_risk" in the config (default 1.0) only warns here; trader-risk
enforces it.

A stop is a plan, not a guarantee: a gap or a fast market can fill past it.
Exit codes: plan 0 = a plan, 1 = refused or an error. show 0 = a plan exists.
"""

import argparse
import datetime
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
BACKOFF = 5.0
HOSTS = ("query2", "query1")
INTERVALS = {"1m": 60, "5m": 300}
DEFAULTS = {"flat_by": "15:55", "min_reward_risk": 1.0}
ATR_BARS = 14
MIN_RISK_PCT = Decimal("0.05")     # risk under 0.05% of the price is inside the spread's noise
CENT = Decimal("0.01")
EPOCH = datetime.datetime(1970, 1, 1)
NOTE = "A stop is a plan, not a guarantee: a gap or a fast market can fill past it."

NYSE_HOLIDAYS = {
    "2026-01-01": "New Year's Day",
    "2026-01-19": "Martin Luther King, Jr. Day",
    "2026-02-16": "Washington's Birthday",
    "2026-04-03": "Good Friday",
    "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth National Independence Day",
    "2026-07-03": "Independence Day (observed)",
    "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day",
    "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day",
    "2027-01-18": "Martin Luther King, Jr. Day",
    "2027-02-15": "Washington's Birthday",
    "2027-03-26": "Good Friday",
    "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth National Independence Day (observed)",
    "2027-07-05": "Independence Day (observed)",
    "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Day (observed)",
}
NYSE_EARLY_CLOSE = {  # 1:00 p.m. ET
    "2026-11-27": "day after Thanksgiving",
    "2026-12-24": "Christmas Eve",
    "2027-11-26": "day after Thanksgiving",
}
OPEN = datetime.time(9, 30)
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)


# ---------------------------------------------------------------- market: US (default) or India
# Written for the NYSE. With TRADER_MARKET=IN in the environment, or "market": "IN"
# in trader/config.json, it runs on the NSE instead: India time (IST, UTC+5:30, no
# daylight saving), 9:15 AM to 3:30 PM, the NSE holiday list, no early closes,
# Yahoo's NSE / BSE symbols kept as they are (RELIANCE.NS, BAJAJ-AUTO.NS, M&M.NS,
# 500325.BO) and rupees. The NYSE_* names below then hold the NSE calendar, so the
# rest of the code is the same for both markets.

NSE_HOLIDAYS = {  # NSE Capital Market segment: circular NSE/CMTR/71775 (2025-12-12) + NSE/CMTR/72260
    "2026-01-15": "Municipal Corporation Elections in Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
NSE_CALENDAR_YEARS = (2026,)  # NSE publishes each year's list in December; add 2027 when it is out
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
    DEFAULTS = dict(DEFAULTS, flat_by="15:15")  # out before the brokers' intraday auto square-off (~3:20 PM)
    NYSE_HOLIDAYS = NSE_HOLIDAYS
    NYSE_EARLY_CLOSE = {}  # the NSE has no early closes
    OPEN = datetime.time(9, 15)
    CLOSE = datetime.time(15, 30)


class PlanError(Exception):
    pass


# NSE tick sizes for the cash market (the April 2025 table, still in force in Dec 2026): an order
# price must be a whole number of ticks. Below Rs 250 the tick is 1 paisa, then 5 paise to Rs 1,000,
# 10 paise to Rs 5,000, 50 paise to Rs 10,000, Re 1 to Rs 20,000, Rs 5 above.
NSE_TICKS = ((250, "0.01"), (1000, "0.05"), (5000, "0.10"), (10000, "0.50"), (20000, "1"))


def nse_tick(price):
    p = Decimal(str(price))
    for upto, tick in NSE_TICKS:
        if (p < upto) if upto == 250 else (p <= upto):
            return Decimal(tick)
    return Decimal("5")


def to_tick(price, down=True):
    """A price on the NSE's tick grid: down (a long's stop, a long's target) or up."""
    p = Decimal(str(price))
    t = nse_tick(p)
    n = (p / t).to_integral_value(rounding=ROUND_FLOOR if down else ROUND_CEILING)
    return (n * t).quantize(CENT)


# ---------------------------------------------------------------- time

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    """Hours from UTC for New York: -4 in daylight time, -5 otherwise (US rule since 2007)."""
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


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=int(ts))


def parse_now(text):
    """--now -> naive UTC. A time without an offset is New York time."""
    if not text:
        return utc_now()
    t = text.strip()
    if t.upper().endswith(" ET"):
        t = t[:-3].strip()
    if re.match(r"^\d{1,2}:\d{2}$", t):
        t = "%s %s" % (to_eastern(utc_now()).date().isoformat(), t.zfill(5))
    t = t.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise PlanError('--now wants a New York time like "2026-10-19 10:15" (or ...Z for UTC)')
    if dt.tzinfo is None:
        return eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_hhmm(text, what):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise PlanError("%s wants a New York time like 15:55, not %r" % (what, text))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def parse_clock(text, what):
    """10:15 AM, 10:15, 3:05 PM -> time."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])?\s*$", str(text))
    if not m:
        raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3):
        if not 1 <= h <= 12:
            raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
        h = h % 12 + (12 if m.group(3).upper() == "PM" else 0)
    if h > 23 or mi > 59:
        raise PlanError("%s wants a time like 10:15 AM, not %r" % (what, text))
    return datetime.time(h, mi)


def hm(t):
    return "%02d:%02d" % (t.hour, t.minute)


def ampm(t):
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def session(d):
    """(open_time, close_time) in New York time, or None if closed all day."""
    if d.weekday() >= 5 or d.isoformat() in NYSE_HOLIDAYS:
        return None
    return OPEN, (EARLY if d.isoformat() in NYSE_EARLY_CLOSE else CLOSE)


# ---------------------------------------------------------------- money math (Decimal, to the cent)

def D(x, what="a number"):
    try:
        if isinstance(x, float):
            return Decimal(repr(x))
        return Decimal(str(x).strip().lstrip("$").replace(",", ""))
    except (InvalidOperation, ValueError):
        raise PlanError("%s is not a number: %r" % (what, x))


def cents(x):
    """Round half up to the cent."""
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def floor_cents(x):
    """A long's stop: round down, away from the entry."""
    return D(x).quantize(CENT, rounding=ROUND_FLOOR)


def money(x):
    return "$%s" % format(D(x).quantize(CENT), ",f")


def num(x):
    """1, 1.5, 2.25: a Decimal without trailing zeros."""
    s = format(D(x).normalize(), "f")
    return s


def ratio(x):
    """reward:risk for people: 1.0, 1.5, 1.37."""
    s = "%.2f" % float(x)
    return s[:-1] if s.endswith("0") else s


WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def parse_stop(text):
    t = str(text).strip().lower()
    if t in ("or-mid", "or_mid", "mid", "or-midpoint"):
        return "or_mid", None
    if t in ("or-low", "or_low", "low"):
        return "or_low", None
    m = re.match(r"^(price|pct|atr):\s*\$?([0-9][0-9,]*\.?[0-9]*)$", t)
    if not m:
        raise PlanError("--stop is or-mid, or-low, price:X, pct:X or atr:K (got %r)" % text)
    kind, val = m.group(1), D(m.group(2), "--stop")
    if val <= 0:
        raise PlanError("--stop %s needs a number above 0" % kind)
    if kind == "pct" and val >= 100:
        raise PlanError("--stop pct:X needs X under 100")
    return kind, val


def parse_target(text):
    t = str(text).strip()
    m = re.match(r"^([0-9]*\.?[0-9]+)\s*[Rr]$", t)
    if m:
        r = D(m.group(1), "--target")
        if r <= 0:
            raise PlanError("--target needs an R multiple above 0, like 1R or 2R")
        return "r", r
    m = re.match(r"^price:\s*\$?([0-9][0-9,]*\.?[0-9]*)$", t.lower())
    if m:
        return "price", D(m.group(1), "--target")
    raise PlanError("--target is 2R, 1R, 1.5R ... or price:X (got %r)" % text)


def r_label(r):
    n = int(r) if r == r.to_integral_value() else None
    return "%sR (%s times the risk)" % (num(r), WORDS.get(n, num(r)))


def compute(entry, stop_rule, stop_param, target_rule, target_param, or_high=None, or_low=None,
            atr=None, atr_bars=None):
    """The stop, the target and the risk, in exact cents. Raises PlanError with the reason."""
    e = cents(entry)
    if e <= 0:
        raise PlanError("the entry price must be above $0")
    detail = ""
    if stop_rule in ("or_mid", "or_low"):
        if or_high is None or or_low is None:
            raise PlanError("an %s stop needs the opening range (--or-high and --or-low)" % stop_rule.replace("_", "-"))
        oh, ol = cents(or_high), cents(or_low)
        if oh <= ol:
            raise PlanError("the opening-range high %s must be above its low %s" % (money(oh), money(ol)))
        if stop_rule == "or_mid":
            raw = (oh + ol) / 2
            label = "opening-range midpoint"
            detail = "(%s + %s) / 2 = $%s" % (money(oh), money(ol), num(raw))
        else:
            raw, label = ol, "opening-range low"
    elif stop_rule == "price":
        raw, label = stop_param, "your price"
    elif stop_rule == "pct":
        raw = e * (1 - stop_param / 100)
        label = "%s%% under the entry" % num(stop_param)
        detail = "%s x (1 - %s%%) = $%s" % (money(e), num(stop_param), num(raw))
    elif stop_rule == "atr":
        if atr is None:
            raise PlanError("an atr stop needs the session's bars")
        a = D(round(atr, 6))
        raw = e - stop_param * a
        label = "%s x ATR(%d) under the entry" % (num(stop_param), atr_bars)
        detail = "ATR $%s over the %d bars to the entry%s" % (
            num(a.quantize(Decimal("0.0001"))), atr_bars, " (fewer than 14 so far)" if atr_bars < ATR_BARS else "")
    else:
        raise PlanError("unknown stop rule %r" % stop_rule)
    stop = floor_cents(raw)
    if INDIA:
        stop = to_tick(stop, down=True)
    if stop != D(raw):
        rounded = ("rounded down to the %s tick" % money(nse_tick(stop))) if INDIA else "rounded down"
        detail = (detail + ", " + rounded if detail else "$%s %s" % (num(raw), rounded))
    if stop >= e:
        raise PlanError("the stop %s (%s) is at or above the entry %s: a long's stop goes under the entry"
                        % (money(stop), label, money(e)))
    if stop <= 0:
        raise PlanError("the stop works out to %s: pick a stop above $0" % money(stop))
    risk = e - stop
    floor_risk = e * MIN_RISK_PCT / 100
    if risk < floor_risk:
        raise PlanError("the stop is %s under the entry, less than 0.05%% of the price (%s on %s): too tight to "
                        "survive the spread, normal wiggle would stop you out. Widen it."
                        % (money(risk), money(floor_risk.quantize(CENT, rounding=ROUND_HALF_UP)), money(e)))
    if target_rule == "r":
        target = cents(e + target_param * risk)
        t_label = r_label(target_param)
    else:
        target = cents(target_param)
        t_label = None
    if INDIA:
        target = to_tick(target, down=True)  # a sell limit on the grid, the side that fills first
    if target <= e:
        raise PlanError("the target %s is at or below the entry %s: a long's target goes above it"
                        % (money(target), money(e)))
    rr = ((target - e) / risk).quantize(CENT, rounding=ROUND_HALF_UP)
    if t_label is None:
        t_label = "your price (%sR)" % ratio(rr)
    return {"entry": e, "stop": stop, "stop_label": label, "stop_detail": detail, "target": target,
            "target_r": target_param if target_rule == "r" else rr, "target_label": t_label,
            "risk": risk, "reward_risk": rr}


# ---------------------------------------------------------------- bars for ATR (same reader as trader-entry)

def _open_url(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _sleep(seconds):
    time.sleep(seconds)


def yahoo_get(path):
    """query2 first, query1 on 429 or 5xx; one retry after a pause on 429."""
    last = "no answer"
    for host in HOSTS:
        url = "https://%s.finance.yahoo.com%s" % (host, path)
        for attempt in (0, 1):
            try:
                return _open_url(url)
            except urllib.error.HTTPError as e:
                code, body = e.code, None
                try:
                    if code == 404:     # Yahoo says why in the body: an unknown ticker
                        body = e.read().decode("utf-8", "replace")
                except Exception:
                    body = None
                finally:
                    e.close()
                if code == 404:
                    if body:
                        return body
                    raise PlanError("Yahoo has no chart at %s (HTTP 404)" % url.split("?")[0])
                last = "HTTP %d" % code
                if code == 429 and attempt == 0:
                    _sleep(BACKOFF)
                    continue
                if code == 429 or code >= 500:
                    break
                raise PlanError("Yahoo answered HTTP %d for %s" % (code, url.split("?")[0]))
            except urllib.error.URLError as e:
                last = "could not connect: %s" % (e.reason,)
                break
            except OSError as e:
                last = "network error: %s" % (e,)
                break
    raise PlanError("Yahoo did not answer (%s on query2 and query1): wait a minute and try again" % last)


def read_text(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load_chart(sym, interval, day, offline=None, rng=None):
    ysym = sym.upper() if sym.upper().endswith(INDIA_SUFFIXES) else sym.upper().replace(".", "-")
    if offline:
        path = offline
        if os.path.isdir(offline):
            path = os.path.join(offline, ysym + ".json")
            if not os.path.exists(path):
                path += ".gz"
        if not os.path.exists(path):
            raise PlanError("no offline file %s" % path)
        try:
            text = read_text(path)
        except (OSError, ValueError) as e:
            raise PlanError("could not read %s: %s" % (path, e))
    else:
        back = (to_eastern(utc_now()).date() - day).days
        if rng is None:
            rng = "1d" if back <= 0 else "5d" if back <= 6 else "1mo" if back <= 28 else "60d"
        if interval == "1m" and back > 6:
            raise PlanError("Yahoo keeps 1-minute bars for about a week")
        text = yahoo_get("/v8/finance/chart/%s?range=%s&interval=%s" % (ysym, rng, interval))
    try:
        data = json.loads(text)
        res = data["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        raise PlanError("Yahoo returned something unexpected for %s" % sym)
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise PlanError("Yahoo has no data for %s: %s" % (sym, err.get("description") or "unknown ticker"))
    r = res[0] or {}
    meta = r.get("meta") or {}
    if str(meta.get("symbol") or ysym).upper() != ysym:
        raise PlanError("the chart file holds %s, not %s" % (meta.get("symbol"), sym))
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0] or {}

    def at(key, i):
        arr = q.get(key) or []
        return arr[i] if i < len(arr) else None

    bars = []
    for i, t in enumerate(r.get("timestamp") or []):
        c = at("close", i)
        if t is None or c is None:
            continue
        h, lo = at("high", i), at("low", i)
        bars.append({"t": int(t), "h": float(c if h is None else h), "l": float(c if lo is None else lo),
                     "c": float(c)})
    return {"bars": bars, "data_time": meta.get("regularMarketTime")}


def session_bars(chart, day, interval, upto_slot=None, now_utc=None):
    """Closed, on-grid bars of one New York session, oldest first (the live tick is dropped)."""
    step = INTERVALS[interval]
    s = session(day)
    if not s:
        return []
    open_dt = datetime.datetime.combine(day, s[0])
    close_dt = datetime.datetime.combine(day, s[1])
    if now_utc is None and chart.get("data_time"):
        now_utc = utc_of(chart["data_time"])
    local = to_eastern(now_utc) if now_utc else None
    out = {}
    for b in chart["bars"]:
        if b["t"] % step:
            continue
        et = to_eastern(utc_of(b["t"]))
        if et.date() != day or not (open_dt <= et < close_dt):
            continue
        if local and et + datetime.timedelta(seconds=step) > local:
            continue
        slot = int((et - open_dt).total_seconds()) // step
        if upto_slot is not None and slot > upto_slot:
            continue
        out[slot] = b
    return [out[k] for k in sorted(out)]


def atr_of(bars, n=ATR_BARS):
    """Average true range of the last n bars (all of them if fewer). The first
    bar of the session uses its own high - low (no overnight gap)."""
    trs, prev = [], None
    for b in bars:
        tr = b["h"] - b["l"]
        if prev is not None:
            tr = max(tr, abs(b["h"] - prev), abs(b["l"] - prev))
        trs.append(tr)
        prev = b["c"]
    use = trs[-n:]
    return sum(use) / len(use), len(use)


# ---------------------------------------------------------------- plan

def read_json(path, what):
    if not path or not os.path.exists(path):
        raise PlanError("no %s at %s" % (what, path))
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise PlanError("%s is not valid JSON: %s" % (path, e))


def read_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        doc = read_json(path, "config")
        for k in DEFAULTS:
            if doc.get(k) is not None:
                cfg[k] = doc[k]
    return cfg


def resolve_flat_by(day, explicit, cfg, entry_time):
    """(HH:MM, note). The config's flat-by moves up with a 1:00 p.m. early close."""
    t = parse_hhmm(explicit or cfg.get("flat_by") or DEFAULTS["flat_by"], "--flat-by" if explicit else "flat_by")
    note = ""
    s = session(day) if day else None
    if s:
        close_dt = datetime.datetime.combine(day, s[1])
        at = datetime.datetime.combine(day, t)
        if at >= close_dt:
            if explicit:
                raise PlanError("--flat-by %s is at or after the %s close on %s" % (hm(t), ampm(s[1]), day))
            moved = at - (datetime.datetime.combine(day, CLOSE) - close_dt)
            if moved.time() <= OPEN:
                raise PlanError("flat_by %s in the config is at or after the close" % hm(t))
            t = moved.time()
            note = "moved up for the 1:00 p.m. early close (%s)" % NYSE_EARLY_CLOSE.get(day.isoformat(), "")
    if entry_time and entry_time >= t:
        raise PlanError("the entry at %s is at or after your flat-by %s: there is no time left to hold it"
                        % (ampm(entry_time), hm(t)))
    return hm(t), note


def gather(a):
    """The entry facts, from trader/entry.json or the flags."""
    if a.symbol and a.from_path:
        raise PlanError("use --from or --symbol, not both")
    if a.side in ("sell", "short"):
        raise PlanError("v2 plans longs only: no stops above a short entry. Plan a buy instead.")
    if a.symbol:
        if a.entry is None:
            raise PlanError("--symbol needs --entry PRICE")
        if (a.or_high is None) != (a.or_low is None):
            raise PlanError("give both --or-high and --or-low, or neither")
        info = {"symbol": a.symbol.upper(), "entry": a.entry, "setup": a.setup or ("orb" if a.or_high is not None else "level"),
                "date": a.date, "entry_time": a.time, "entry_bar": a.entry_bar, "interval": a.interval or "5m",
                "or_high": a.or_high, "or_low": a.or_low, "or_minutes": a.or_minutes, "source": "flags"}
    else:
        path = a.from_path or "trader/entry.json"
        doc = read_json(path, "entry (run /trader-entry first, or give --symbol and --entry)")
        if str(doc.get("side") or "buy").lower() not in ("buy", "long"):
            raise PlanError("%s is a %s: v2 plans longs only" % (path, doc.get("side")))
        if doc.get("status") != "triggered" and a.entry is None:
            raise PlanError("%s says %s is %s, not triggered: plan once it triggers, or give --entry PRICE to plan ahead"
                            % (path, doc.get("symbol"), doc.get("status") or "unknown"))
        orr = doc.get("opening_range") or {}
        info = {"symbol": str(doc.get("symbol") or "").upper(), "entry": a.entry if a.entry is not None else doc.get("price"),
                "setup": a.setup or doc.get("setup") or "orb", "date": a.date or doc.get("date"),
                "entry_time": a.time or (doc.get("time") if a.entry is None else None),
                "entry_bar": a.entry_bar if a.entry_bar is not None else (doc.get("bar_index") if a.entry is None else None),
                "interval": a.interval or doc.get("interval") or "5m",
                "or_high": a.or_high if a.or_high is not None else orr.get("high"),
                "or_low": a.or_low if a.or_low is not None else orr.get("low"),
                "or_minutes": orr.get("minutes") or a.or_minutes, "source": path}
        if not info["symbol"] or info["entry"] is None:
            raise PlanError("%s has no symbol or price" % path)
    if info["interval"] not in INTERVALS:
        raise PlanError("interval is 5m or 1m")
    return info


def build_plan(a, now_utc):
    info = gather(a)
    cfg = read_config(a.config)
    stop_text = a.stop
    if not stop_text:
        if info["setup"] != "orb":
            raise PlanError("a %s setup has no opening-range stop to default to: give --stop price:X, pct:X or atr:K"
                            % info["setup"])
        stop_text = "or-mid"
    stop_rule, stop_param = parse_stop(stop_text)
    target_rule, target_param = parse_target(a.target or "2R")
    day = None
    if info["date"]:
        try:
            day = datetime.date.fromisoformat(str(info["date"]))
        except ValueError:
            raise PlanError("date wants YYYY-MM-DD, not %r" % info["date"])
    else:
        day = to_eastern(now_utc).date()
    entry_time = parse_clock(info["entry_time"], "the entry time") if info["entry_time"] else None
    atr = atr_n = None
    if stop_rule == "atr":
        chart = load_chart(info["symbol"], info["interval"], day, a.offline)
        bars = session_bars(chart, day, info["interval"], info["entry_bar"], parse_now(a.now) if a.now else None)
        if len(bars) < 3:
            raise PlanError("an atr stop needs at least 3 closed %s bars of %s on %s by the entry; found %d"
                            % (info["interval"], info["symbol"], day, len(bars)))
        atr, atr_n = atr_of(bars)
    c = compute(info["entry"], stop_rule, stop_param, target_rule, target_param, info["or_high"], info["or_low"],
                atr, atr_n)
    flat_by, flat_note = resolve_flat_by(day, a.flat_by, cfg, entry_time)
    orr = None
    if info["or_high"] is not None and info["or_low"] is not None:
        orr = {"high": float(cents(info["or_high"])), "low": float(cents(info["or_low"])),
               "minutes": int(info["or_minutes"] or 15)}
    plan = {"created_by": "trader-exit", "symbol": info["symbol"], "side": "buy", "date": day.isoformat(),
            "setup": info["setup"], "entry": float(c["entry"]),
            "entry_time": ampm(entry_time) if entry_time else None,
            "entry_bar": info["entry_bar"], "interval": info["interval"], "opening_range": orr,
            "stop": float(c["stop"]), "stop_rule": stop_rule, "stop_label": c["stop_label"],
            "target": float(c["target"]), "target_r": float(c["target_r"]), "target_label": c["target_label"],
            "risk_per_share": float(c["risk"]), "reward_risk": float(c["reward_risk"]), "flat_by": flat_by,
            "stop_detail": c["stop_detail"], "created_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "note": NOTE}
    if atr is not None:
        plan["atr"] = round(atr, 4)
        plan["atr_bars"] = atr_n
    warnings = []
    if flat_note:
        warnings.append("Flat-by %s: %s." % (flat_by, flat_note))
    mrr = cfg.get("min_reward_risk")
    try:
        if mrr is not None and c["reward_risk"] < D(mrr):
            warnings.append("Reward:risk %s is under your min_reward_risk %s in the config: trader-risk checks that."
                            % (ratio(c["reward_risk"]), num(D(mrr))))
    except PlanError:
        pass
    today = to_eastern(now_utc).date()
    if day != today:
        warnings.append("This plan is for %s, not today (%s)." % (day.isoformat(), today.isoformat()))
    return plan, warnings


def describe(plan):
    day = datetime.date.fromisoformat(plan["date"])
    setup = {"orb": "opening-range breakout", "level": "close above a level"}.get(plan["setup"], plan["setup"])
    e = D(plan["entry"])
    risk = D(plan["risk_per_share"])
    pct = (risk / e * 100).quantize(CENT, rounding=ROUND_HALF_UP)
    when = ""
    if plan.get("entry_time"):
        when = " at %s" % plan["entry_time"]
        if plan.get("entry_bar") is not None:
            when += " (bar %d)" % plan["entry_bar"]
    if plan.get("product") == "delivery":
        return describe_swing(plan)
    out = ["Exit plan: %s long, %s, %s on %s bars" % (
        plan["symbol"], day.strftime("%a %Y-%m-%d"), setup, "5-minute" if plan["interval"] == "5m" else "1-minute")]
    out.append("  Entry         %s%s" % (money(plan["entry"]), when))
    out.append("  Stop          %s  %s%s" % (money(plan["stop"]), plan["stop_label"],
                                             (": " + plan["stop_detail"]) if plan.get("stop_detail") else ""))
    out.append("  Target        %s  %s" % (money(plan["target"]), plan["target_label"]))
    out.append("  Risk a share  %s (%s%% of the entry)" % (money(plan["risk_per_share"]), pct))
    out.append("  Reward:risk   %s" % ratio(plan["reward_risk"]))
    out.append("  Flat by       %s ET, win or lose: no overnight hold" % plan["flat_by"])
    out.append("Set before the entry. If price hits the stop, you are out; never move it further away.")
    out.append(NOTE)
    return out


def cmd_plan(a):
    now = parse_now(a.now)
    plan, warnings = build_plan(a, now)
    if a.write:
        d = os.path.dirname(a.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, indent=2)
            fh.write("\n")
    if a.json:
        print(json.dumps(dict(plan, warnings=warnings), indent=2))
        return 0
    for line in describe(plan):
        print(line)
    for w in warnings:
        print("Note: " + w)
    if a.write:
        print("Wrote %s." % a.write)
    print("Next: /trader-timemachine replays it, then /trader-budget sizes it to your max loss. Nothing was placed.")
    return 0


def cmd_show(a):
    if not os.path.exists(a.plan):
        print("No plan at %s yet. Make one: exit.py plan --write" % a.plan)
        return 1
    plan = read_json(a.plan, "plan")
    for k in ("symbol", "date", "entry", "stop", "target", "risk_per_share", "reward_risk", "flat_by"):
        if plan.get(k) is None:
            raise PlanError("%s is missing %r: make a new plan with exit.py plan --write" % (a.plan, k))
    if a.json:
        print(json.dumps(plan, indent=2))
        return 0
    for line in describe(dict({"setup": "orb", "interval": "5m", "stop_label": "", "target_label": ""}, **plan)):
        print(line)
    today = to_eastern(parse_now(a.now)).date().isoformat()
    if plan["date"] != today:
        print("Note: this plan is for %s, not today (%s)." % (plan["date"], today))
    return 0


# ---------------------------------------------------------------- swing: a delivery trade held for days
# Delivery (CNC in Groww): bought today, held for days, sold later. The plan is made on DAILY bars:
#   stop    under the lowest low of the last 10 completed sessions (one tick under), or K x ATR(14)
#           of the daily bars, or your price
#   target  2R by default
#   time    sell after --hold-days trading days (10) if neither the stop nor the target came
# There is no flat-by: it is held overnight, so a gap can open past the stop. The plan says so.

SWING_LOOKBACK = 10
SWING_HOLD_DAYS = 10


def daily_bars(chart, today):
    """[{date, h, l, c}] one bar a day up to and including today, oldest first."""
    out = {}
    for b in chart["bars"]:
        d = to_eastern(utc_of(b["t"])).date()
        if d <= today:
            out[d] = dict(b, date=d)
    return [out[k] for k in sorted(out)]


def add_trading_days(day, n):
    d, left = day, n
    while left > 0:
        d += datetime.timedelta(days=1)
        if session(d):
            left -= 1
    return d


def swing_plan(symbol, bars, today, entry=None, stop_text=None, target_text=None, hold_days=SWING_HOLD_DAYS,
               lookback=SWING_LOOKBACK):
    """Daily bars -> a delivery plan dict. Raises PlanError with the reason."""
    done = [b for b in bars if b["date"] < today]
    if len(done) < max(lookback, 20):
        raise PlanError("a swing plan needs at least %d completed daily bars of %s; found %d"
                        % (max(lookback, 20), symbol, len(done)))
    price = D(round(entry if entry is not None else bars[-1]["c"], 2), "--entry")
    stop_text = (stop_text or "swing-low").strip().lower()
    atr = atr_n = None
    if stop_text in ("swing-low", "swing", "swing_low"):
        low = D(round(min(b["l"] for b in done[-lookback:]), 2))
        raw = low - (nse_tick(low) if INDIA else CENT)
        rule, param, label = "price", raw, "under the %d-day low %s" % (lookback, num(low))
    else:
        rule, param = parse_stop(stop_text)
        if rule in ("or_mid", "or_low"):
            raise PlanError("a swing plan has no opening range: use swing-low, atr:K, pct:X or price:X")
        label = None
        if rule == "atr":
            atr, atr_n = atr_of(done)
    target_rule, target_param = parse_target(target_text or "2R")
    c = compute(price, rule, param, target_rule, target_param, atr=atr, atr_bars=atr_n)
    if label:
        c["stop_label"] = label
    closes = [b["c"] for b in done]
    sma20 = sum(closes[-20:]) / 20.0
    sma50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else None
    p = float(price)
    trend = None
    if sma50 is not None:
        trend = "up" if p > sma20 > sma50 else "down" if p < sma20 < sma50 else "mixed"
    hold_days = int(hold_days)
    if not 1 <= hold_days <= 60:
        raise PlanError("--hold-days must be between 1 and 60 trading days")
    plan = {"created_by": "trader-exit", "symbol": symbol.upper(), "side": "buy", "date": today.isoformat(),
            "setup": "swing", "product": "delivery", "entry": float(c["entry"]), "entry_time": None,
            "entry_bar": None, "interval": "1d", "opening_range": None,
            "stop": float(c["stop"]), "stop_rule": "swing_low" if label else rule, "stop_label": c["stop_label"],
            "target": float(c["target"]), "target_r": float(c["target_r"]), "target_label": c["target_label"],
            "risk_per_share": float(c["risk"]), "reward_risk": float(c["reward_risk"]), "flat_by": None,
            "hold_days": hold_days, "hold_until": add_trading_days(today, hold_days).isoformat(),
            "stop_detail": c["stop_detail"], "daily_trend": trend,
            "sma20": round(sma20, 2), "sma50": round(sma50, 2) if sma50 is not None else None, "note": NOTE}
    if atr is not None:
        plan["atr"], plan["atr_bars"] = round(atr, 4), atr_n
    warn = []
    pct = c["risk"] / c["entry"] * 100
    if pct > 8:
        warn.append("the stop is %s%% under the entry: a wide stop means few shares for your max loss"
                    % num(pct.quantize(CENT)))
    if trend == "down":
        warn.append("the price is under its 20- and 50-day averages and they are falling: buying against the "
                    "daily trend is the weaker trade")
    return plan, warn


def describe_swing(plan):
    e, risk = D(plan["entry"]), D(plan["risk_per_share"])
    pct = (risk / e * 100).quantize(CENT, rounding=ROUND_HALF_UP)
    day = datetime.date.fromisoformat(plan["date"])
    trend = {"up": "with the daily trend (above its 20- and 50-day averages)",
             "down": "AGAINST the daily trend (under its 20- and 50-day averages)",
             "mixed": "daily trend mixed"}.get(plan.get("daily_trend"), "daily trend unknown")
    return ["Delivery plan: %s, buy %s and hold up to %d trading days, on daily bars"
            % (plan["symbol"], day.strftime("%a %Y-%m-%d"), plan["hold_days"]),
            "  Entry         %s, %s" % (money(plan["entry"]), trend),
            "  Stop          %s  %s%s" % (money(plan["stop"]), plan["stop_label"],
                                         (": " + plan["stop_detail"]) if plan.get("stop_detail") else ""),
            "  Target        %s  %s" % (money(plan["target"]), plan["target_label"]),
            "  Risk a share  %s (%s%% of the entry)" % (money(plan["risk_per_share"]), pct),
            "  Reward:risk   %s" % ratio(plan["reward_risk"]),
            "  Sell by       %s (end of the day) if neither the stop nor the target came first" % plan["hold_until"],
            "Held overnight: a gap down can open past the stop, and the loss can be bigger than planned.",
            NOTE]


def cmd_swing(a):
    now = parse_now(a.now)
    today = to_eastern(now).date()
    if a.date:
        today = datetime.date.fromisoformat(a.date)
    chart = load_chart(a.symbol, "1d", today, a.offline, rng="6mo")
    plan, warn = swing_plan(a.symbol, daily_bars(chart, today), today, a.entry, a.stop, a.target, a.hold_days)
    plan["created_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if a.write:
        d = os.path.dirname(a.write)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.write, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, indent=2)
            fh.write("\n")
    if a.json:
        print(json.dumps(dict(plan, warnings=warn), indent=2))
        return 0
    for line in describe_swing(plan):
        print(line)
    for w in warn:
        print("Note: " + w + ".")
    if a.write:
        print("Wrote %s." % a.write)
    print("Next: /trader-budget sizes it with delivery charges, /trader-risk checks it, then the sheet. Nothing was placed.")
    return 0


# ---------------------------------------------------------------- trail: move the stop up as it works
# One rule, in steps of R (R = entry minus the planned stop), measured on 5-minute CLOSES so a
# single wick does not move anything:
#   under 1R   keep the planned stop: moving it early gets you shaken out on noise
#   1R         stop to breakeven: the entry (plus the charges a share in India), the trade can no
#              longer lose money
#   2R         trail: the highest close since the entry minus 1.5 x ATR(14), never under breakeven
#   3R         tighter: also under the lowest low of the last three bars
# A trailing stop only ever moves up. Out by flat-by either way.

TRAIL_ATR_K = Decimal("1.5")


def trail_stop(plan, bars, current=None, cost_per_share=Decimal("0")):
    """plan: entry, stop, target, entry_bar; bars: the session's closed bars, oldest first.
    Returns the advice as a dict (pure: no files, no network)."""
    e, planned = D(plan["entry"], "the plan's entry"), D(plan["stop"], "the plan's stop")
    r = e - planned
    if r <= 0:
        raise PlanError("the plan's stop is not under its entry")
    cur = D(current, "--current") if current is not None else D(plan.get("trail_stop") or planned)
    after = bars[int(plan.get("entry_bar") or -1) + 1:] if plan.get("entry_bar") is not None else bars
    if not after:
        return {"stage": "waiting", "r_now": None, "best_close": None, "stop": cur, "move": False, "hit": False,
                "why": "no closed bar after the entry yet"}
    best = D(round(max(b["c"] for b in after), 2))
    last = D(round(after[-1]["c"], 2))
    hit = any(D(round(b["l"], 4)) <= cur for b in after[-1:])
    r_best = (best - e) / r
    breakeven = e + cost_per_share
    if INDIA:
        breakeven = to_tick(breakeven, down=False)
    else:
        breakeven = breakeven.quantize(CENT, rounding=ROUND_CEILING)
    new, stage, why = cur, "hold", "under 1R so far: keep the planned stop"
    if r_best >= 1:
        stage, new = "breakeven", max(cur, breakeven)
        why = "up 1R (best close %s): stop to breakeven %s" % (num(best), num(breakeven))
    if r_best >= 2:
        a, n = atr_of(bars)
        trail = best - TRAIL_ATR_K * D(round(a, 6))
        stage = "trail"
        why = "up %sR: highest close %s minus 1.5 x ATR(%d) %s" % (
            ratio(r_best), num(best), n, num(D(round(a, 4))))
        new = max(new, trail)
    if r_best >= 3:
        swing = D(round(min(b["l"] for b in after[-3:]), 4))
        if swing > new:
            new, stage = swing, "tight"
            why = "up %sR: under the lowest low of the last three bars %s" % (ratio(r_best), num(swing))
    new = to_tick(new, down=True) if INDIA else floor_cents(new)
    new = max(new, cur)
    tgt = D(plan["target"]) if plan.get("target") is not None else None
    reached = tgt is not None and any(D(round(b["h"], 4)) >= tgt for b in after)
    return {"target_reached": reached, "stage": stage, "r_now": ((last - e) / r).quantize(CENT), "r_best": r_best.quantize(CENT),
            "best_close": best, "last": last, "stop": new, "was": cur, "move": new > cur, "hit": hit,
            "locked": ((new - e)).quantize(CENT), "why": why}


def charges_a_share(sym, path):
    """The round-trip charges a share trader-budget worked out for this symbol, or 0."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return Decimal("0")
    for o in (doc.get("orders") if isinstance(doc, dict) else None) or []:
        p = o.get("plan") or {}
        if str(o.get("symbol", "")).upper() == sym.upper() and p.get("charges_at_stop") and o.get("qty"):
            return (D(p["charges_at_stop"]) / D(o["qty"])).quantize(Decimal("0.0001"))
    return Decimal("0")


def cmd_trail(a):
    plan = read_json(a.plan, "plan (make one with exit.py plan --write)")
    for k in ("symbol", "date", "entry", "stop"):
        if plan.get(k) is None:
            raise PlanError("%s is missing %r" % (a.plan, k))
    day = datetime.date.fromisoformat(plan["date"])
    now = parse_now(a.now)
    chart = load_chart(plan["symbol"], plan.get("interval") or "5m", day, a.offline)
    bars = session_bars(chart, day, plan.get("interval") or "5m", now_utc=now)
    cost = D(a.charges) if a.charges is not None else charges_a_share(plan["symbol"], a.orders)
    t = trail_stop(plan, bars, a.current, cost)
    if a.json:
        print(json.dumps({k: (float(v) if isinstance(v, Decimal) else v) for k, v in t.items()}, indent=2))
    else:
        sym = plan["symbol"].upper()
        if t["stage"] == "waiting":
            print("%s: %s. Stop stays at %s." % (sym, t["why"], money(t["stop"])))
        else:
            print("%s: entry %s, last close %s (%sR), best close %s (%sR)." % (
                sym, money(D(plan["entry"])), money(t["last"]), num(t["r_now"]), money(t["best_close"]),
                num(t["r_best"])))
            print("Rule: " + t["why"] + ".")
            if t["target_reached"]:
                print("The price reached your target %s: if the target order was in, you are already out "
                      "with the profit. Trail only what is still open." % money(D(plan["target"])))
            if t["hit"]:
                print("The last bar traded at or under your stop %s: if your stop-loss order was in, you are "
                      "out. Check the Groww app." % money(t["was"]))
            elif t["move"]:
                locked = t["locked"]
                print("MOVE THE STOP: in the Groww app, modify your stop-loss from %s to %s. %s" % (
                    money(t["was"]), money(t["stop"]),
                    ("That locks in %s a share." % money(locked)) if locked > 0 else
                    "That is breakeven: this trade can no longer lose money." if locked == 0 else
                    "That cuts the risk to %s a share." % money(-locked)))
            else:
                print("Keep the stop-loss at %s." % money(t["stop"]))
            print("A trailing stop only moves up. Out by %s either way." % (plan.get("flat_by") or DEFAULTS["flat_by"]))
    if a.write and t["move"] and not t["hit"]:
        plan["trail_stop"] = float(t["stop"])
        plan["trail_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(a.plan, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, indent=2)
            fh.write("\n")
        print("Saved the new stop to %s (trail_stop). Move the stop alert too: alerts.py add --from-plan." % a.plan)
    return 0


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Exit Planner (trader-exit): the stop and target before the entry.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan", help="set the stop and target")
    p.add_argument("--from", dest="from_path", metavar="PATH", help="entry.json to plan from (default trader/entry.json)")
    p.add_argument("--symbol")
    p.add_argument("--entry", type=float, help="entry price (or a plan-ahead price with --from)")
    p.add_argument("--or-high", type=float)
    p.add_argument("--or-low", type=float)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--setup", choices=["orb", "level"])
    p.add_argument("--date", help="session date YYYY-MM-DD (default: the entry's, or today)")
    p.add_argument("--time", help="entry time, e.g. 10:15 AM")
    p.add_argument("--entry-bar", type=int)
    p.add_argument("--interval", choices=["5m", "1m"])
    p.add_argument("--side", default="buy", choices=["buy", "long", "sell", "short"], help="v2: buy only")
    p.add_argument("--stop", help="or-mid (orb default), or-low, price:X, pct:X, atr:K")
    p.add_argument("--target", help="2R (default), 1R, 1.5R, price:X")
    p.add_argument("--flat-by", help="HH:MM New York (default: config flat_by, %s)" % DEFAULTS["flat_by"])
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--offline", metavar="PATH", help="saved Yahoo chart JSON for an atr stop")
    p.add_argument("--now", help='pretend it is this New York time, e.g. "2026-10-19 10:15"')
    p.add_argument("--write", nargs="?", const="trader/plan.json", metavar="PATH",
                   help="save the plan (default trader/plan.json)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show", help="print the current plan")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("swing", help="a delivery trade held for days: stop, target and sell-by on daily bars")
    p.add_argument("symbol")
    p.add_argument("--entry", type=float, help="your buy price (default: the latest price)")
    p.add_argument("--stop", help="swing-low (default: under the 10-day low), atr:K, pct:X or price:X")
    p.add_argument("--target", help="2R (default), 1.5R, 3R, price:X")
    p.add_argument("--hold-days", type=int, default=SWING_HOLD_DAYS, help="sell after this many trading days (10)")
    p.add_argument("--date", help="the buy day, YYYY-MM-DD (default today)")
    p.add_argument("--offline", metavar="PATH", help="saved Yahoo daily chart JSON instead of the network")
    p.add_argument("--now")
    p.add_argument("--write", nargs="?", const="trader/plan.json", metavar="PATH")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("trail", help="move the stop up as the trade works (breakeven at 1R, trail from 2R)")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--current", type=float, help="your stop now, if you already moved it")
    p.add_argument("--charges", type=float, help="charges a share, added to breakeven (default: the plan's)")
    p.add_argument("--orders", default="trader/orders.json", help="where trader-budget left the charges")
    p.add_argument("--offline", metavar="PATH", help="saved Yahoo chart JSON instead of the network")
    p.add_argument("--now")
    p.add_argument("--write", action="store_true", help="save the new stop into the plan")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"plan": cmd_plan, "show": cmd_show, "trail": cmd_trail, "swing": cmd_swing}[a.cmd](a)
    except PlanError as e:
        print("exit.py: %s" % e, file=sys.stderr)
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
