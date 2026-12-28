#!/usr/bin/env python3
"""Long-term investor (trader-investor): SIP backtests and a yearly portfolio review, India.

This is the slow side of the pack: money held for years, not days.

  sip      what a monthly SIP would have become: in stocks and ETFs (Yahoo daily bars,
           dividends reinvested) or mutual funds (daily NAVs from api.mfapi.in, or a NAV file
           you downloaded), side by side, with the yearly return (XIRR), the worst drop on the
           way and the buy-side charges for shares
  funds    find a mutual fund's scheme code by name (api.mfapi.in)
  review   your long-term portfolio (trader/investments.json, or --add): the mix by kind
           (core, mid / small, themes, gold and silver, debt, direct stocks), what is too
           concentrated, the tax if you sold now, and how to split the NEXT SIPs to move toward
           a sensible mix without selling anything

Nothing here buys or sells: the SIP and the switch are yours to set up in the app.
Python 3.8+, standard library only. History is not a forecast. Education and tooling, not
financial advice; for a plan of your own, see a SEBI-registered investment adviser.
"""

import argparse
import csv
import datetime
import json
import os
import sys
import time
import urllib.parse
import urllib.request

IST = datetime.timedelta(hours=5, minutes=30)
UA = "Mozilla/5.0 (day-trader-skill investor)"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d&events=div"
MFAPI = "https://api.mfapi.in/mf/%s"
MFSEARCH = "https://api.mfapi.in/mf/search?q=%s"
PATH = os.path.join("trader", "investments.json")

# Groww delivery buy-side charges for a SIP into shares or an ETF: brokerage 0.1 % or Rs 20,
# whichever is lower; STT 0.1 %; stamp duty 0.015 %; NSE 0.00297 %; SEBI 0.0001 %; GST 18 % on
# brokerage, exchange and SEBI. Mutual funds (Direct plans) have no buy charges here: their
# running cost is already inside the NAV. Shares are bought whole: a month's leftover cash waits.
BUY = {"brokerage_pct": 0.1, "brokerage_max": 20.0, "stt_pct": 0.1, "stamp_pct": 0.015,
       "exchange_pct": 0.00297, "sebi_pct": 0.0001, "gst_pct": 18.0}

# Tax on selling equity funds and shares (from 23 July 2024): held up to a year, short-term,
# 20 %; over a year, long-term, 12.5 % on the gains above Rs 1.25 lakh in a financial year.
STCG_PCT, LTCG_PCT, LTCG_FREE = 20.0, 12.5, 125000.0

BUCKETS = ["core", "mid_small", "themes", "commodities", "debt", "stocks"]
BUCKET_WORDS = {"core": "core (index, large cap, flexi cap)", "mid_small": "mid and small cap",
                "themes": "themes and sectors", "commodities": "gold and silver", "debt": "debt",
                "stocks": "direct stocks"}
CATEGORY = {
    "index": "core", "large": "core", "large cap": "core", "flexi": "core", "flexi cap": "core",
    "multi cap": "core", "large and mid": "core", "large & mid": "core", "focused": "core", "elss": "core",
    "value": "core", "contra": "core", "dividend yield": "core",
    "mid": "mid_small", "mid cap": "mid_small", "small": "mid_small", "small cap": "mid_small",
    "thematic": "themes", "sectoral": "themes", "theme": "themes", "sector": "themes",
    "gold": "commodities", "silver": "commodities", "commodity": "commodities",
    "debt": "debt", "liquid": "debt", "gilt": "debt", "bond": "debt",
    "stock": "stocks", "share": "stocks",
    "multi asset": "split", "multi-asset": "split", "hybrid": "split", "balanced advantage": "split",
}
# A multi-asset or hybrid fund is split by its own factsheet (equity_pct, debt_pct, gold_pct and
# silver_pct on the holding); without them, this typical split, flagged in the report.
DEFAULT_SPLIT = {"equity_pct": 50.0, "debt_pct": 30.0, "gold_pct": 15.0, "silver_pct": 5.0}
TARGETS = {"core": 50.0, "mid_small": 20.0, "themes": 10.0, "commodities": 10.0, "debt": 10.0}


class InvestError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def inr(x, sign=False):
    x = float(x)
    neg = x < 0
    whole = "%.0f" % abs(x)
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else ("+" if sign and x > 0 else "")) + "\u20b9" + whole


def pct(x, sign=True):
    return ("%+.1f%%" if sign else "%.1f%%") % x


def _get(url, what):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # network trouble is one plain line, not a traceback
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise InvestError("could not fetch %s: %s" % (what, last))


def month_add(y, m, k):
    m0 = m - 1 + k
    return y + m0 // 12, m0 % 12 + 1


def parse_month(text):
    try:
        y, m = text.split("-")[:2]
        return int(y), int(m)
    except ValueError:
        raise InvestError("expected a month like 2025-01, got %r" % text)


# ---------------------------------------------------------------- prices

def yahoo_series(doc):
    """(prices {date: close}, dividends {date: per share}) from a Yahoo v8 chart."""
    try:
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        ts = res["timestamp"] or []
    except (KeyError, IndexError, TypeError):
        raise InvestError("Yahoo returned something unexpected")
    px = {}
    for i, t in enumerate(ts):
        c = q["close"][i] if i < len(q.get("close") or []) else None
        if t is None or c is None:
            continue
        px[(datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(t)) + IST).date()] = float(c)
    div = {}
    for ev in ((res.get("events") or {}).get("dividends") or {}).values():
        d = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=int(ev["date"])) + IST).date()
        div[d] = div.get(d, 0.0) + float(ev["amount"])
    return px, div


def nav_series(doc_or_rows):
    """{date: nav} from an mfapi.in document, or rows of (date text, nav text)."""
    rows = doc_or_rows.get("data") if isinstance(doc_or_rows, dict) else doc_or_rows
    out = {}
    for r in rows or []:
        d, v = (r.get("date"), r.get("nav")) if isinstance(r, dict) else (r[0], r[1])
        v = _f(str(v).replace(",", ""))
        if v is None or v <= 0:
            continue
        for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
            try:
                out[datetime.datetime.strptime(str(d).strip(), fmt).date()] = v
                break
            except ValueError:
                pass
    if not out:
        raise InvestError("no NAVs found (expected dates and NAVs)")
    return out


def read_nav_file(path):
    if not os.path.exists(path):
        raise InvestError("no NAV file %s" % path)
    with open(path, encoding="utf-8-sig") as fh:
        text = fh.read()
    if text.lstrip().startswith("{"):
        doc = json.loads(text)
        return nav_series(doc), (doc.get("meta") or {}).get("scheme_name")
    rows = [r for r in csv.reader(text.splitlines()) if len(r) >= 2]
    if rows and _f(rows[0][1].replace(",", "")) is None:
        rows = rows[1:]  # a header row
    return nav_series(rows), None


def load_asset(spec, offline=None, years=10):
    """One thing to SIP into -> {name, kind, px, div}.

    SYMBOL.NS / ^NSEI       shares, an ETF or an index, from Yahoo
    fund:CODE               a mutual fund by its AMFI scheme code, from api.mfapi.in
    nav:PATH[=NAME]         a mutual fund from a NAV file (mfapi JSON, or CSV date,nav)"""
    if spec.startswith("nav:"):
        path, _, name = spec[4:].partition("=")
        px, meta = read_nav_file(path)
        return {"name": name or meta or os.path.basename(path), "kind": "fund", "px": px, "div": {}}
    if spec.startswith("fund:"):
        code = spec[5:].strip()
        if offline:
            px, meta = read_nav_file(os.path.join(offline, "fund-%s.json" % code))
        else:
            doc = _get(MFAPI % urllib.parse.quote(code), "the NAVs of scheme %s from api.mfapi.in" % code)
            if not doc.get("data"):
                raise InvestError("api.mfapi.in has no NAVs for scheme %s" % code)
            px, meta = nav_series(doc), (doc.get("meta") or {}).get("scheme_name")
        return {"name": meta or "scheme %s" % code, "kind": "fund", "px": px, "div": {}}
    sym = spec.strip().upper()
    if not (sym.startswith("^") or sym.endswith((".NS", ".BO"))):
        sym += ".NS"
    if offline:
        p = os.path.join(offline, sym + ".json")
        if not os.path.exists(p):
            raise InvestError("no offline chart %s" % p)
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
    else:
        doc = _get(YAHOO % (urllib.parse.quote(sym), "%dy" % max(1, years)), "%s's daily chart from Yahoo" % sym)
    px, div = yahoo_series(doc)
    if not px:
        raise InvestError("no prices for %s" % sym)
    kind = "index" if sym.startswith("^") else "shares"
    return {"name": sym, "kind": kind, "px": px, "div": div}


# ---------------------------------------------------------------- the SIP (pure)

def buy_charges(value, rates=BUY):
    if value <= 0:
        return 0.0
    brk = min(value * rates["brokerage_pct"] / 100, rates["brokerage_max"])
    exch = value * rates["exchange_pct"] / 100
    sebi = value * rates["sebi_pct"] / 100
    gst = (brk + exch + sebi) * rates["gst_pct"] / 100
    return round(brk + exch + sebi + gst + value * rates["stt_pct"] / 100 + value * rates["stamp_pct"] / 100, 2)


def xirr(flows):
    """Yearly return of dated cash flows [(date, amount)], out negative, in positive."""
    if not flows or all(v <= 0 for _, v in flows) or all(v >= 0 for _, v in flows):
        return None
    t0 = flows[0][0]

    def npv(r):
        return sum(v / (1 + r) ** ((d - t0).days / 365.0) for d, v in flows)
    lo, hi = -0.9999, 100.0
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        if npv(mid) > 0:
            lo = mid
        else:
            hi = mid
    return mid


def sip(asset, monthly, start, months, day=1, step_up=0.0, charges=True, whole=None):
    """Run a monthly SIP -> the result (a dict). Pure: no files, no network.

    Each month buys on the first trading day on or after `day`. Shares and ETFs buy whole
    units (the leftover waits for the next month) and pay the buy charges; funds and indices
    buy fractional units, no charges. Dividends are reinvested at that day's close."""
    px = asset["px"]
    days = sorted(px)
    whole = asset["kind"] == "shares" if whole is None else whole
    fees = charges and asset["kind"] == "shares"
    units, cash, invested, fee_total = 0.0, 0.0, 0.0, 0.0
    flows, path, buys = [], [], []
    y, m = start
    amount = float(monthly)
    di = sorted(asset["div"])
    dpos = 0
    for k in range(months):
        if k and k % 12 == 0 and step_up:
            amount = round(amount * (1 + step_up / 100.0), 2)
        yy, mm = month_add(y, m, k)
        want = datetime.date(yy, mm, min(day, 28))
        d = next((x for x in days if x >= want), None)
        if d is None or (d.year, d.month) != (yy, mm):
            continue
        while dpos < len(di) and di[dpos] <= d:  # dividends paid since the last buy
            if units > 0:
                pd = next((x for x in days if x >= di[dpos]), None)
                if pd is not None:
                    units += units * asset["div"][di[dpos]] / px[pd]
            dpos += 1
        price = px[d]
        cash += amount
        invested += amount
        flows.append((d, -amount))
        if whole:
            q = int(cash // (price * (1 + 0.0012)))
            while q > 0 and q * price + (buy_charges(q * price) if fees else 0) > cash:
                q -= 1
            cost = q * price
            fee = buy_charges(cost) if fees and q else 0.0
            units += q
            cash -= cost + fee
        else:
            fee = buy_charges(cash) if fees else 0.0
            units += (cash - fee) / price
            cash = 0.0
        fee_total += fee
        buys.append(d)
        path.append((d, units * price + cash, invested))
    if not buys:
        raise InvestError("%s has no prices in that period" % asset["name"])
    last = days[-1]
    while dpos < len(di) and di[dpos] <= last:
        if units > 0:
            pd = next((x for x in days if x >= di[dpos]), None)
            if pd is not None:
                units += units * asset["div"][di[dpos]] / px[pd]
        dpos += 1
    value = units * px[last] + cash
    flows.append((last, value))
    worst, worst_at = 0.0, None
    for d, v, inv in path + [(last, value, invested)]:
        gap = v / inv - 1 if inv else 0.0
        if gap < worst:
            worst, worst_at = gap, d
    r = xirr(flows)
    return {"name": asset["name"], "kind": asset["kind"], "from": buys[0].isoformat(), "to": last.isoformat(),
            "months": len(buys), "invested": round(invested, 2), "value": round(value, 2),
            "gain": round(value - invested, 2), "gain_pct": round(100 * (value / invested - 1), 2),
            "xirr_pct": round(100 * r, 2) if r is not None else None, "charges": round(fee_total, 2),
            "worst_pct": round(100 * worst, 2), "worst_at": worst_at.isoformat() if worst_at else None,
            "dividends": bool(asset["div"])}


def sip_lines(rows, monthly, step_up):
    out = []
    first = rows[0]
    out.append("SIP of %s a month%s, %s to %s (%d months)"
               % (inr(monthly), (", stepped up %g%% a year" % step_up) if step_up else "",
                  first["from"], first["to"], first["months"]))
    out.append("")
    out.append("  %-34s %10s %10s %9s %8s %10s" % ("", "invested", "now", "gain", "XIRR*", "worst dip"))
    for r in sorted(rows, key=lambda r: -r["value"]):
        out.append("  %-34s %10s %10s %9s %8s %10s"
                   % (r["name"][:34], inr(r["invested"]), inr(r["value"]), pct(r["gain_pct"]),
                      "-" if r["xirr_pct"] is None else pct(r["xirr_pct"]), pct(r["worst_pct"])))
    out.append("  * XIRR: the yearly return, counting when each SIP went in. Worst dip: the lowest the SIP's")
    out.append("    value fell below the money put in, at a month's buy.")
    if any(r["charges"] for r in rows):
        out.append("  Shares and ETFs: whole units, Groww's buy charges included (%s in all here)."
                   % inr(sum(r["charges"] for r in rows)))
    if any(r["dividends"] for r in rows):
        out.append("  Dividends reinvested where Yahoo lists them. Fund NAVs already include theirs.")
    short = [r for r in rows if r["months"] < 36]
    if short:
        out.append("Under 3 years of SIP is too short to judge a long-term investment: a weak stretch and a "
                   "strong one each look decisive and are not.")
    out.append("Hindsight, not a forecast: the best of the past is not a pick for the future. No tax counted.")
    return out


# ---------------------------------------------------------------- the review (pure)

def bucket_of(h):
    cat = str(h.get("category") or "").strip().lower()
    if h.get("kind") == "stock" and not cat:
        return "stocks"
    if cat in CATEGORY:
        return CATEGORY[cat]
    for k, v in CATEGORY.items():  # "Mid Cap Fund", "Sectoral - Infrastructure"
        if k in cat:
            return v
    raise InvestError("unknown category %r for %s: use index, large cap, flexi cap, mid cap, small cap, "
                      "thematic, sectoral, multi asset, gold, silver, debt or stock" % (h.get("category"), h.get("name")))


def review(holdings, targets=None, monthly=None, months=12, today=None):
    """The portfolio -> the review (a dict). Pure: no files, no network."""
    if not holdings:
        raise InvestError("no holdings to review")
    targets = dict(TARGETS if targets is None else targets)
    today = today or datetime.date.today()
    mix = {b: 0.0 for b in BUCKETS}
    rows, flags, defaulted = [], [], []
    total_inv = total_val = 0.0
    for h in holdings:
        inv, val = _f(h.get("invested")), _f(h.get("value"))
        if inv is None or val is None or inv < 0 or val < 0:
            raise InvestError("%s needs invested and value in rupees" % h.get("name"))
        b = bucket_of(h)
        if b == "split":
            sp = {k: _f(h.get(k)) for k in DEFAULT_SPLIT}
            if any(v is None for v in sp.values()):
                sp = dict(DEFAULT_SPLIT)
                defaulted.append(h.get("name"))
            tot = sum(sp.values()) or 100.0
            mix["core"] += val * sp["equity_pct"] / tot
            mix["debt"] += val * sp["debt_pct"] / tot
            mix["commodities"] += val * (sp["gold_pct"] + sp["silver_pct"]) / tot
        else:
            mix[b] += val
        total_inv += inv
        total_val += val
        first = h.get("first_buy")
        held = None
        if first:
            held = (today - datetime.date.fromisoformat(first)).days
        rows.append({"name": h.get("name"), "bucket": b, "invested": inv, "value": val,
                     "gain": round(val - inv, 2), "gain_pct": round(100 * (val / inv - 1), 2) if inv else None,
                     "sip": _f(h.get("sip_monthly")) or 0.0, "held_days": held})
    share = {b: round(100 * mix[b] / total_val, 1) if total_val else 0.0 for b in BUCKETS}
    big = max(rows, key=lambda r: r["value"])
    if share["themes"] > 25:
        flags.append("Themes and sectors are %.0f%% of the portfolio: one theme falling out of favour can hold the "
                     "whole thing back for years. Many investors keep them under about 10 to 15 %%." % share["themes"])
    if share["core"] < 40:
        flags.append("Core holdings (index, large or flexi cap) are only %.0f%%: a core fund that owns the whole "
                     "market is what the rest should sit around." % share["core"])
    if total_val and big["value"] / total_val > 0.4 and len(rows) > 1:
        flags.append("%s alone is %.0f%% of the money." % (big["name"], 100 * big["value"] / total_val))
    if share["commodities"] > 20:
        flags.append("Gold and silver add up to %.0f%%, counting what the multi-asset funds hold: more than the "
                     "usual 5 to 15 %%." % share["commodities"])
    if share["stocks"] > 30:
        flags.append("Direct stocks are %.0f%%: single companies carry more risk than a fund of many." % share["stocks"])
    # the next SIPs: split new money toward the targets, no selling
    sip_total = monthly if monthly is not None else sum(r["sip"] for r in rows)
    plan = {}
    if sip_total and sip_total > 0:
        new = sip_total * months
        tb = {b: targets.get(b, 0.0) for b in BUCKETS if b != "stocks"}
        scale = sum(tb.values()) or 100.0
        fund_val = total_val - mix["stocks"]
        gaps = {b: max(0.0, (fund_val + new) * tb[b] / scale - mix[b]) for b in tb}
        g = sum(gaps.values())
        if g > 0:
            plan = {b: round(sip_total * gaps[b] / g / 50) * 50 for b in tb if gaps[b] > 0}
            diff = round(sip_total - sum(plan.values()))
            if plan and diff:
                top = max(plan, key=lambda b: plan[b])
                plan[top] += diff
    tax = []
    for r in rows:
        if r["held_days"] is not None and r["held_days"] < 365 and r["gain"] > 0:
            tax.append("%s: held under a year, so selling now is short-term: about %s tax on the %s gain, plus "
                       "any exit load." % (r["name"], inr(r["gain"] * STCG_PCT / 100), inr(r["gain"])))
    return {"invested": round(total_inv, 2), "value": round(total_val, 2), "gain": round(total_val - total_inv, 2),
            "gain_pct": round(100 * (total_val / total_inv - 1), 2) if total_inv else None,
            "holdings": rows, "mix": {b: round(mix[b], 2) for b in BUCKETS}, "share": share,
            "targets": targets, "flags": flags, "sip_total": sip_total, "months": months, "next_sip": plan,
            "tax": tax, "default_split": defaulted}


EXAMPLES = {"core": "a Nifty 50 or Nifty Next 50 index fund, or a flexi cap fund",
            "mid_small": "a mid cap or small cap fund (or a Nifty Midcap 150 index fund)",
            "themes": "the theme or sector funds you already have", "commodities": "a gold or silver fund or ETF",
            "debt": "a short-duration debt or money-market fund"}


def review_lines(x):
    out = ["Long-term review: %d holdings | invested %s | now %s | %s (%s)"
           % (len(x["holdings"]), inr(x["invested"]), inr(x["value"]), inr(x["gain"], True),
              pct(x["gain_pct"]) if x["gain_pct"] is not None else "-"), ""]
    for r in sorted(x["holdings"], key=lambda r: -r["value"]):
        out.append("  %-44s %10s %8s  %s" % (str(r["name"])[:44], inr(r["value"]),
                                          pct(r["gain_pct"]) if r["gain_pct"] is not None else "-",
                                          BUCKET_WORDS.get(r["bucket"], "multi-asset (split below)")))
    out.append("")
    out.append("The mix (multi-asset funds split into their parts):")
    for b in BUCKETS:
        if x["mix"][b] or x["targets"].get(b):
            tgt = x["targets"].get(b)
            out.append("  %-34s %6s%%   %s" % (BUCKET_WORDS[b], x["share"][b],
                                            ("a sensible target: about %g%%" % tgt) if tgt else ""))
    if x["default_split"]:
        out.append("  (%s: split %g%% equity / %g%% debt / %g%% gold / %g%% silver, a typical mix; set equity_pct, "
                   "debt_pct, gold_pct, silver_pct from the fund's factsheet for the real one.)"
                   % (", ".join(x["default_split"]), DEFAULT_SPLIT["equity_pct"], DEFAULT_SPLIT["debt_pct"],
                      DEFAULT_SPLIT["gold_pct"], DEFAULT_SPLIT["silver_pct"]))
    if x["flags"]:
        out.append("")
        out.append("What stands out:")
        out += ["  - " + f for f in x["flags"]]
    out.append("")
    if x["next_sip"]:
        out.append("Your next SIPs, %s a month for %d months, toward that mix WITHOUT selling anything:"
                   % (inr(x["sip_total"]), x["months"]))
        for b, amt in sorted(x["next_sip"].items(), key=lambda kv: -kv[1]):
            if amt > 0:
                out.append("  %8s a month into %s: e.g. %s" % (inr(amt), BUCKET_WORDS[b], EXAMPLES[b]))
        zero = [BUCKET_WORDS[b] for b in BUCKETS if b != "stocks" and not x["next_sip"].get(b)]
        if zero:
            out.append("  Nothing new into %s for now: already at or above its share." % ", ".join(zero))
    else:
        out.append("Add sip_monthly to each holding (or pass --monthly) to see how to split the next SIPs.")
    out.append("")
    out.append("Before selling anything:")
    out += ["  - " + t for t in x["tax"]] or []
    out.append("  - Equity held over a year: 12.5%% tax on gains above %s in a financial year; under a year: 20%%. "
               "Most equity funds also charge about 1%% to sell within a year: check the exit load in the app."
               % inr(LTCG_FREE))
    out.append("  - Moving future SIPs costs nothing; selling to rearrange costs tax and loads. Prefer the SIPs.")
    out.append("Review once a year, not on a month's returns. Not financial advice: for a plan of your own, a "
               "fee-only SEBI-registered investment adviser (RIA).")
    return out


# ---------------------------------------------------------------- commands

def cmd_sip(a):
    if not a.assets:
        raise InvestError("name what to SIP into: SYMBOL.NS, fund:CODE or nav:FILE (see --help)")
    assets = [load_asset(s, a.offline, a.years + 1) for s in a.assets]
    end_day = max(max(x["px"]) for x in assets)
    if a.start:
        start = parse_month(a.start)
        months = a.months
    else:
        months = a.months
        start = month_add(end_day.year, end_day.month, -(months - 1))
    monthly = a.monthly
    if monthly is None and a.total:
        monthly = a.total / months
    if not monthly or monthly <= 0:
        raise InvestError("give --monthly (or --total) in rupees")
    rows = [sip(x, monthly, start, months, a.day, a.step_up, not a.no_charges) for x in assets]
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        print("\n".join(sip_lines(rows, monthly, a.step_up)))
    return 0


def cmd_funds(a):
    doc = _get(MFSEARCH % urllib.parse.quote(a.query), "the fund search on api.mfapi.in")
    hits = [d for d in doc if not a.direct or "direct" in str(d.get("schemeName", "")).lower()]
    if a.growth:
        hits = [d for d in hits if "growth" in str(d.get("schemeName", "")).lower()]
    if not hits:
        print("No funds found for %r." % a.query)
        return 1
    for d in hits[:25]:
        print("  fund:%-8s %s" % (d.get("schemeCode"), d.get("schemeName")))
    return 0


def parse_add(spec):
    parts = [p.strip() for p in spec.split("|")]
    if len(parts) < 4:
        raise InvestError("--add wants \"NAME|CATEGORY|INVESTED|VALUE[|SIP A MONTH[|FIRST BUY YYYY-MM-DD]]\", got %r"
                          % spec)
    h = {"name": parts[0], "category": parts[1], "invested": _f(parts[2].replace(",", "")),
         "value": _f(parts[3].replace(",", ""))}
    if len(parts) > 4 and parts[4]:
        h["sip_monthly"] = _f(parts[4].replace(",", ""))
    if len(parts) > 5 and parts[5]:
        h["first_buy"] = parts[5]
    return h


def cmd_review(a):
    holdings, targets = [], None
    if os.path.exists(a.file):
        with open(a.file, encoding="utf-8") as fh:
            doc = json.load(fh)
        holdings = list(doc.get("holdings") or [])
        targets = doc.get("targets")
    holdings += [parse_add(s) for s in a.add or []]
    if not holdings:
        raise InvestError("no holdings: write %s (see investments.example.json) or pass --add" % a.file)
    x = review(holdings, targets, a.monthly, a.months)
    if a.json:
        print(json.dumps(x, indent=2, default=str))
    else:
        print("\n".join(review_lines(x)))
    return 0


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Long-term investor: SIP backtests and a portfolio review (India).")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("sip", help="what a monthly SIP would have become")
    p.add_argument("assets", nargs="*", metavar="ASSET", help="SYMBOL.NS, ^NSEI, fund:CODE or nav:FILE[=NAME]")
    p.add_argument("--monthly", type=float, help="rupees a month")
    p.add_argument("--total", type=float, help="or: the total to spread over the months")
    p.add_argument("--months", type=int, default=24, help="how many monthly buys (default 24)")
    p.add_argument("--from", dest="start", help="first month YYYY-MM (default: --months back from the latest)")
    p.add_argument("--day", type=int, default=1, help="the SIP day of the month (default 1)")
    p.add_argument("--step-up", type=float, default=0.0, help="raise the SIP by this %% each year")
    p.add_argument("--years", type=int, default=10, help=argparse.SUPPRESS)
    p.add_argument("--no-charges", action="store_true", help="leave out the buy charges on shares")
    p.add_argument("--offline", metavar="DIR", help="DIR/SYMBOL.json charts and DIR/fund-CODE.json NAVs")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("funds", help="find a fund's scheme code by name")
    p.add_argument("query")
    p.add_argument("--direct", action="store_true", help="Direct plans only")
    p.add_argument("--growth", action="store_true", help="Growth options only")
    p = sub.add_parser("review", help="the mix, what is concentrated, the next SIPs and the tax")
    p.add_argument("--file", default=PATH, help="the portfolio (default trader/investments.json)")
    p.add_argument("--add", action="append", metavar="NAME|CATEGORY|INVESTED|VALUE[|SIP[|FIRST BUY]]")
    p.add_argument("--monthly", type=float, help="your total SIP a month (default: the holdings' sip_monthly)")
    p.add_argument("--months", type=int, default=12, help="plan the next SIPs over this many months (default 12)")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 2
    try:
        return {"sip": cmd_sip, "funds": cmd_funds, "review": cmd_review}[a.cmd](a)
    except InvestError as e:
        print("invest.py: %s" % e, file=sys.stderr)
        return 1


def main(argv=None):
    return _main(argv)


if __name__ == "__main__":
    sys.exit(main())
