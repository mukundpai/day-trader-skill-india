#!/usr/bin/env python3
"""Big-money tracker for India (NSE bulk and block deals). Standard library only.

The India stand-in for the Pelosi tracker. US members of Congress disclose their
trades; in India the public, same-day record of who moved big money in a stock
is NSE's bulk and block deal list:

  - a bulk deal is any client trading more than 0.5% of a company's listed
    shares in one day on the normal market; the broker reports it that day.
  - a block deal is one trade of at least Rs 10 crore in the block window
    (8:45 to 9:00 and 14:05 to 14:20).

NSE posts the latest day's list as two CSV files:
  https://nsearchives.nseindia.com/content/equities/bulk.csv
  https://nsearchives.nseindia.com/content/equities/block.csv
(Date, Symbol, Security Name, Client Name, Buy/Sell, Quantity Traded,
Trade Price / Wght. Avg. Price, Remarks)

    python3 deals.py today                       # both lists, biggest first
    python3 deals.py today --symbol RELIANCE     # one stock
    python3 deals.py today --min-crore 25        # only deals of Rs 25 crore or more
    python3 deals.py new                         # only deals not shown before
    python3 deals.py today --json

State: `new` remembers the deals it has shown in trader/state/deals.json, so
each one alerts once. Exit code 1 means nothing new (or nothing matched).
Deals in stocks in trader/portfolio.json or trader/watchlist.json (or given
with --tickers) are flagged with "<< yours".

Insider trades (SEBI PIT disclosures by promoters and directors) are on NSE at
https://www.nseindia.com/companies-listing/corporate-filings-insider-trading
behind a browser session; this tool does not read them.

It is fast. It is not early: the list is posted after the trade is done, and a
big buyer can sell the next day. Public data, read quickly; never a reason to
trade on its own.
"""

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import os
import sys
import urllib.error
import urllib.request

URLS = {"bulk": "https://nsearchives.nseindia.com/content/equities/bulk.csv",
        "block": "https://nsearchives.nseindia.com/content/equities/block.csv"}
PIT_URL = "https://www.nseindia.com/companies-listing/corporate-filings-insider-trading"
CRORE = 1e7


class DealsError(Exception):
    pass


# ---------------------------------------------------------------- reading

def download(url, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)",
        "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8-sig", errors="replace")
    except urllib.error.HTTPError as exc:
        raise DealsError("HTTP %s from NSE for %s" % (exc.code, url))
    except urllib.error.URLError as exc:
        raise DealsError("could not reach NSE (%s): %s" % (url, exc.reason))


def _num(text):
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _day(text):
    text = (text or "").strip()
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(text.title() if "-" in text else text, fmt).date().isoformat()
        except ValueError:
            continue
    return text or None


def deal_id(d):
    raw = "|".join(str(d.get(k)) for k in ("kind", "date", "symbol", "client", "side", "qty", "price"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def parse_csv(text, kind):
    """Rows of NSE's bulk.csv / block.csv as dicts (keys and values stripped)."""
    out = []
    reader = csv.DictReader(io.StringIO(text))
    for raw in reader:
        r = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        sym = r.get("Symbol", "").upper()
        if not sym:
            continue
        qty = _num(r.get("Quantity Traded"))
        price = _num(r.get("Trade Price / Wght. Avg. Price"))
        side = r.get("Buy/Sell", "").upper()
        side = {"B": "BUY", "S": "SELL", "P": "BUY"}.get(side, side)
        d = {"kind": kind, "date": _day(r.get("Date")), "symbol": sym,
             "yahoo": sym + ".NS", "name": r.get("Security Name") or None,
             "client": r.get("Client Name") or None, "side": side,
             "qty": int(qty) if qty is not None else None, "price": price,
             "value": round(qty * price, 2) if qty is not None and price is not None else None,
             "remarks": None if r.get("Remarks") in (None, "", "-", "NA") else r.get("Remarks")}
        d["id"] = deal_id(d)
        out.append(d)
    return out


def load_deals(kinds=("bulk", "block"), offline=None):
    deals = []
    for kind in kinds:
        if offline:
            path = os.path.join(offline, kind + ".csv")
            if not os.path.isfile(path):
                raise DealsError("offline: no file %s" % path)
            with open(path, encoding="utf-8-sig") as fh:
                text = fh.read()
        else:
            text = download(URLS[kind])
        if text.lstrip().startswith("<"):
            raise DealsError("NSE sent a web page instead of %s.csv (it blocks some networks; "
                             "open %s in a browser)" % (kind, URLS[kind]))
        deals.extend(parse_csv(text, kind))
    return deals


# ---------------------------------------------------------------- picking

def select(deals, symbols=None, min_crore=0.0, side=None, client=None):
    syms = {s.upper().replace(".NS", "").replace(".BO", "") for s in (symbols or [])}
    out = []
    for d in deals:
        if syms and d["symbol"] not in syms:
            continue
        if min_crore and (d["value"] or 0) < min_crore * CRORE:
            continue
        if side and d["side"] != side.upper():
            continue
        if client and client.lower() not in (d["client"] or "").lower():
            continue
        out.append(d)
    out.sort(key=lambda d: -(d["value"] or 0))
    return out


def summary(deals):
    """Per stock: rupees bought and sold in the list, and the net."""
    by = {}
    for d in deals:
        s = by.setdefault(d["symbol"], {"symbol": d["symbol"], "bought": 0.0, "sold": 0.0,
                                         "deals": 0})
        s["deals"] += 1
        if d["side"] == "BUY":
            s["bought"] += d["value"] or 0
        elif d["side"] == "SELL":
            s["sold"] += d["value"] or 0
    for s in by.values():
        s["net"] = s["bought"] - s["sold"]
    return sorted(by.values(), key=lambda s: -abs(s["net"]))


def watchlist(tickers=(), paths=("trader/portfolio.json", "trader/watchlist.json")):
    out = {t.upper().replace(".NS", "").replace(".BO", "") for t in tickers or ()}
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        items = data.get("positions") or data.get("hits") or data.get("tickers") or data.get("symbols") or [] \
            if isinstance(data, dict) else data
        for p in items:
            t = p.get("ticker") or p.get("symbol") if isinstance(p, dict) else p
            if t:
                out.add(str(t).upper().replace(".NS", "").replace(".BO", ""))
    return out


# ---------------------------------------------------------------- state

def load_state(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return {"seen": [], "last_check": None}


def save_state(path, state):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------- output

def lakh_group(whole):
    """"4000000" -> "40,00,000": the Indian way of grouping digits."""
    whole = str(whole)
    head, tail = whole[:-3], whole[-3:]
    if not head:
        return tail
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def crore(v):
    """Rupees -> "1,234.5" crore, grouped the Indian way (12,34,567.8)."""
    if v is None:
        return "-"
    neg, v = v < 0, abs(v) / CRORE
    whole, frac = ("%.1f" % v).split(".")
    return ("-" if neg else "") + lakh_group(whole) + "." + frac



def render(deals, watch=(), title="NSE bulk and block deals"):
    if not deals:
        return "No deals matched.\n"
    days = sorted({d["date"] for d in deals if d["date"]})
    out = ["%s, %s. Rs crore. Source: NSE (nsearchives.nseindia.com)." % (
        title, ", ".join(days) or "date not given"), ""]
    out.append("%-5s %-12s %-4s %14s %10s %9s  %s" % (
        "kind", "symbol", "side", "quantity", "price", "value", "client"))
    for d in deals:
        out.append("%-5s %-12s %-4s %14s %10s %9s  %s%s" % (
            d["kind"], d["symbol"], d["side"],
            lakh_group(d["qty"]) if d["qty"] is not None else "-",
            "%.2f" % d["price"] if d["price"] is not None else "-",
            crore(d["value"]), d["client"] or "-",
            "  << yours" if d["symbol"] in watch else ""))
    s = [x for x in summary(deals) if x["deals"] > 1 or x["symbol"] in watch][:8]
    if s:
        out.append("")
        out.append("Net by stock (in this list only):")
        for x in s:
            out.append("  %-12s bought %9s  sold %9s  net %+10s%s" % (
                x["symbol"], crore(x["bought"]), crore(x["sold"]),
                ("+" if x["net"] >= 0 else "") + crore(x["net"]),
                "  << yours" if x["symbol"] in watch else ""))
    out.append("")
    out.append("Posted after the trade. A buyer in a bulk deal can sell tomorrow, and the same "
               "client often shows up on both sides. Public data, read quickly: never a reason "
               "to trade on its own.")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- main

def _parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    for name, help_ in (("today", "the latest bulk and block deals"),
                        ("new", "only deals not shown before (exit 1 when none)")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--kind", choices=("all", "bulk", "block"), default="all")
        p.add_argument("--symbol", action="append", help="NSE symbol (repeat), e.g. RELIANCE")
        p.add_argument("--min-crore", type=float, default=0.0,
                       help="only deals worth at least this many crore")
        p.add_argument("--side", choices=("buy", "sell"))
        p.add_argument("--client", help="part of a client name, e.g. 'mutual fund'")
        p.add_argument("--tickers", nargs="*", help="also flag these as yours")
        p.add_argument("--portfolio", default="trader/portfolio.json")
        p.add_argument("--watchlist", default="trader/watchlist.json")
        p.add_argument("--offline", metavar="DIR", help="read bulk.csv and block.csv from DIR")
        p.add_argument("--json", action="store_true")
        if name == "new":
            p.add_argument("--state", default="trader/state/deals.json")
            p.add_argument("--dry-run", action="store_true", help="do not update the state file")
    return ap


def main(argv=None):
    args = _parser().parse_args(argv)
    if not args.cmd:
        _parser().print_help()
        return 2
    try:
        return _run(args)
    except (DealsError, OSError) as exc:
        print("deals: %s" % exc, file=sys.stderr)
        print("deals: NSE's own page: https://www.nseindia.com/report-detail/display-bulk-and-"
              "block-deals", file=sys.stderr)
        return 2


def _run(args):
    kinds = ("bulk", "block") if args.kind == "all" else (args.kind,)
    deals = load_deals(kinds, offline=args.offline)
    picked = select(deals, args.symbol, args.min_crore, args.side, args.client)
    watch = watchlist(args.tickers, (args.portfolio, args.watchlist))
    if args.cmd == "new":
        state = load_state(args.state)
        seen = set(state.get("seen", []))
        fresh = [d for d in picked if d["id"] not in seen]
        if not args.dry_run:
            # keep the last few thousand ids: NSE's file only holds the latest day
            state["seen"] = (state.get("seen", []) + [d["id"] for d in fresh])[-5000:]
            state["last_check"] = _dt.datetime.now().replace(microsecond=0).isoformat()
            save_state(args.state, state)
        if args.json:
            print(json.dumps(fresh, indent=2))
        elif fresh:
            sys.stdout.write(render(fresh, watch, "New NSE bulk and block deals"))
        else:
            print("Nothing new since %s." % (state.get("last_check") or "the last check"))
        return 0 if fresh else 1
    if args.json:
        print(json.dumps({"deals": picked, "summary": summary(picked)}, indent=2))
    else:
        sys.stdout.write(render(picked, watch))
    return 0 if picked else 1


if __name__ == "__main__":
    sys.exit(main())
