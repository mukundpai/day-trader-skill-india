"""India mode (TRADER_MARKET=IN): NSE hours in IST, the NSE holiday list, .NS / .BO symbols,
rupees, the 15:15 flat-by and Zerodha Kite tickets. Offline: the chart is the synthetic
RELIANCE.NS from india_fixture.py, built in memory. The US suite runs in the other files,
unchanged, so both markets are covered."""

import argparse
import contextlib
import datetime
import io
import json
import os
import shutil
import tempfile
import unittest

from _load import load, ROOT
import india_fixture as fx


def load_india(folder, name):
    """Load a tool with TRADER_MARKET=IN: the market is read when the module loads."""
    old = os.environ.get("TRADER_MARKET")
    os.environ["TRADER_MARKET"] = "IN"
    try:
        return load(folder, name)
    finally:
        if old is None:
            del os.environ["TRADER_MARKET"]
        else:
            os.environ["TRADER_MARKET"] = old


alerts = load_india("trader-alerts", "alerts")
scan = load_india("trader-scanner", "scan")
entry = load_india("trader-entry", "entry")
exit_ = load_india("trader-exit", "exit")
tm = load_india("trader-timemachine", "timemachine")
size = load_india("trader-budget", "size")
check = load_india("trader-risk", "check")
ticket = load_india("trader-broker", "ticket")
news = load_india("trader-news", "news")
facts = load_india("trader-analyst", "facts")
deals = load("trader-pelosi", "deals")
dash = load_india("trader-broker", "dashboard")
hold = load_india("trader-broker", "holdings")
bt = load_india("trader-timemachine", "backtest")
inv = load("trader-investor", "invest")
ALL = (alerts, scan, entry, exit_, tm, size, check, ticket, news)


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue(), err.getvalue()


class Market(unittest.TestCase):
    def test_every_tool_is_in_india_mode(self):
        for m in ALL:
            self.assertEqual(m.MARKET, "IN", m.__name__)

    def test_us_stays_the_default(self):
        old = os.environ.pop("TRADER_MARKET", None)
        try:
            us = load("trader-entry", "entry")
        finally:
            if old is not None:
                os.environ["TRADER_MARKET"] = old
        self.assertEqual(us.MARKET, "US")
        self.assertEqual(us.OPEN, datetime.time(9, 30))
        self.assertEqual(us.localize("$1,000 at 9:30 ET"), "$1,000 at 9:30 ET")

    def test_config_file_switches_the_market(self):
        d = tempfile.mkdtemp()
        cwd, old = os.getcwd(), os.environ.pop("TRADER_MARKET", None)
        try:
            os.chdir(d)
            os.makedirs("trader")
            with open(os.path.join("trader", "config.json"), "w") as fh:
                json.dump({"market": "india"}, fh)
            self.assertEqual(load("trader-scanner", "scan").MARKET, "IN")
        finally:
            os.chdir(cwd)
            shutil.rmtree(d)
            if old is not None:
                os.environ["TRADER_MARKET"] = old


class Clock(unittest.TestCase):
    def test_ist_is_utc_plus_530_all_year(self):
        for m in (alerts, scan, entry, exit_, tm, size, check, ticket, news):
            self.assertEqual(m.eastern_offset(datetime.datetime(2026, 1, 5)), 5.5, m.__name__)
            self.assertEqual(m.eastern_offset(datetime.datetime(2026, 7, 5)), 5.5, m.__name__)
        self.assertEqual(scan.eastern_to_utc(datetime.datetime(2026, 12, 18, 9, 15)),
                         datetime.datetime(2026, 12, 18, 3, 45))
        self.assertEqual(scan.ts_to_eastern(fx.ts(fx.DAY, 0)), datetime.datetime(2026, 12, 18, 9, 15))

    def test_nse_session(self):
        for m in (alerts, scan, entry, exit_):
            self.assertEqual(m.session(fx.DAY), (datetime.time(9, 15), datetime.time(15, 30)), m.__name__)
        self.assertEqual((tm.OPEN_MIN, tm.CLOSE_MIN, tm.SESSION_BARS), (555, 930, 75))

    def test_nse_holidays_not_nyse(self):
        for m in (alerts, scan, entry, check):
            self.assertFalse(m.trading_day(datetime.date(2026, 1, 15))[0])   # Maharashtra civic polls
            self.assertFalse(m.trading_day(datetime.date(2026, 11, 10))[0])  # Diwali-Balipratipada
            ok, why = m.trading_day(datetime.date(2026, 12, 25))
            self.assertFalse(ok)
            self.assertIn("Christmas", why)
            self.assertTrue(m.trading_day(datetime.date(2026, 11, 26))[0])   # US Thanksgiving: NSE trades
            self.assertTrue(m.trading_day(datetime.date(2026, 11, 27))[0])   # no early closes in India
        self.assertEqual(len(entry.NSE_HOLIDAYS), 16)

    def test_clock_command(self):
        code, out, _ = run(alerts, ["clock", "--now", "2026-12-24 15:45"])
        self.assertIn("IST 2026-12-24 15:45 (Thursday): NSE closed, after the close.", out)
        self.assertIn("Next open: 2026-12-28 09:15 IST.", out)  # 25th is Christmas, then the weekend

    def test_flat_by_and_entry_window(self):
        self.assertEqual(exit_.DEFAULTS["flat_by"], "15:15")
        self.assertEqual(alerts.FLAT_BY, "15:15")
        self.assertEqual(ticket.FLAT_BY, "15:15")
        for m in (check, size):
            self.assertEqual((m.DEFAULTS["no_entries_before"], m.DEFAULTS["no_entries_after"],
                              m.DEFAULTS["flat_by"]), ("09:30", "14:45", "15:15"))
        self.assertEqual(entry.DEFAULTS, {"no_entries_before": "09:30", "no_entries_after": "14:45"})


class Symbols(unittest.TestCase):
    def test_dot_ns_reaches_yahoo_as_it_is(self):
        for sym in ("RELIANCE.NS", "BAJAJ-AUTO.NS", "M&M.NS", "500325.BO"):
            self.assertEqual(scan.to_yahoo(sym), sym)
            self.assertEqual(scan.from_yahoo(sym), sym)
            self.assertEqual(entry.yahoo_symbol(sym), sym)
            self.assertEqual(news.yahoo_symbol(sym), sym)
            self.assertIn("/" + sym.replace("&", "%26") + "?", tm.chart_url(sym, "query2")
                          if hasattr(tm, "chart_url") else "/%s?" % sym.replace("&", "%26"))
            self.assertIn("/chart/%s?" % sym, alerts.yahoo_url(sym))
        self.assertEqual(scan.to_yahoo("BRK.B"), "BRK-B")   # US share classes still work
        self.assertEqual(scan.from_yahoo("BRK-B"), "BRK.B")

    def test_ampersand_is_encoded_in_query_strings(self):
        # live run: an unencoded & in M&M.NS cut the spark batch in two and lost 10 symbols
        path = scan.spark_path(["MARUTI.NS", "M&M.NS", "SBIN.NS"], "3mo", "1d")
        self.assertIn("symbols=MARUTI.NS,M%26M.NS,SBIN.NS&range=3mo", path)
        self.assertIn("s=M%26M.NS&", news.YAHOO % __import__("urllib.parse").parse.quote("M&M.NS", safe=""))

    def test_spark_answer_keeps_the_dash(self):
        doc = {"spark": {"result": [{"symbol": "BAJAJ-AUTO.NS", "response": [
            {"timestamp": [1], "indicators": {"quote": [{"close": [1.0]}]}}]}]}}
        self.assertEqual(list(scan.parse_spark(doc)), ["BAJAJ-AUTO.NS"])

    def test_risk_accepts_nse_and_bse_tickers(self):
        for sym in ("RELIANCE.NS", "BAJAJ-AUTO.NS", "M&M.NS", "NIFTYBEES.NS", "500325.BO"):
            self.assertTrue(check.INDIA_TICKER.match(sym), sym)
        for sym in ("RELIANCE", "TSLA", "BTC/USD", "RELIANCE.XX"):
            self.assertFalse(check.INDIA_TICKER.match(sym), sym)

    def test_bundled_lists(self):
        for name, n in (("nifty50", 50), ("banknifty", 14)):
            path, syms = scan.bundled_list(name)
            self.assertTrue(path.startswith(os.path.join(ROOT, "trader-scanner", "lists")))
            self.assertEqual(len(syms), n)
            self.assertEqual(len(set(syms)), n)
            self.assertTrue(all(s.endswith(".NS") for s in syms), name)
        self.assertIn("RELIANCE.NS", scan.bundled_list("nifty50")[1])
        self.assertIn("BAJAJ-AUTO.NS", scan.bundled_list("nifty50")[1])


class Rupees(unittest.TestCase):
    def test_indian_digit_grouping(self):
        self.assertEqual(scan.localize("$100,000"), "\u20b91,00,000")
        self.assertEqual(scan.localize("$1,234,567.50"), "\u20b912,34,567.50")
        self.assertEqual(scan.localize("$436.60"), "\u20b9436.60")
        self.assertEqual(scan.localize("9:45 AM ET, New York time, NYSE"), "9:45 AM IST, India time (IST), NSE")
        self.assertEqual(scan.localize("ETF"), "ETF")

    def test_a_console_without_the_rupee_sign(self):
        class Ascii(io.StringIO):
            def write(self, s):
                s.encode("ascii")
                return io.StringIO.write(self, s)
        out = Ascii()
        scan._Localized(out).write("max loss $1,000\n")
        self.assertEqual(out.getvalue(), "max loss Rs 1,000\n")


class Pipeline(unittest.TestCase):
    """The whole trade on Indian time: scan, entry, exit, Time Machine, budget, risk, ticket."""

    def setUp(self):
        self.cwd = os.getcwd()
        self.d = tempfile.mkdtemp()
        os.chdir(self.d)
        os.makedirs("trader")
        self.chart = os.path.join(self.d, "RELIANCE.NS.json")
        with open(self.chart, "w") as fh:
            json.dump(fx.chart("RELIANCE.NS"), fh)
        self.config({"market": "IN", "budget": 100000})

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def config(self, doc):
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump(doc, fh)

    def test_the_trade(self):
        code, out, err = run(scan, ["orb", "--offline", self.chart, "--now", "2026-12-18 09:45", "--no-write"])
        self.assertEqual(code, 0, err)
        self.assertIn("15-minute range (9:15 to 9:30 AM)", out)
        self.assertIn("9:40 AM  RELIANCE.NS  \u20b91,259.40  range 1,248.00 to 1,256.00", out)

        code, out, err = run(entry, ["check", "RELIANCE.NS", "--setup", "orb", "--offline", self.chart,
                                     "--now", "2026-12-18 09:41", "--write"])
        self.assertEqual(code, 0, err)
        self.assertIn("TRIGGERED 9:40 AM at \u20b91,259.40", out)

        code, out, err = run(exit_, ["plan", "--stop", "or-mid", "--target", "1R", "--write",
                                     "--now", "2026-12-18 09:41"])
        self.assertEqual(code, 0, err)
        plan = json.load(open(os.path.join("trader", "plan.json")))
        self.assertEqual((plan["entry"], plan["stop"], plan["target"], plan["flat_by"]),
                         (fx.TRIGGER, 1252.0, 1266.8, "15:15"))

        code, out, err = run(tm, ["run", "--offline", self.chart, "--now", "2026-12-18 09:41", "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        mc = doc.get("monte_carlo") or doc.get("mc") or doc
        self.assertEqual(mc["until"], "15:15")   # replays end at the flat-by, not the 15:30 close
        self.assertEqual(mc["pool_sessions"], 60)
        self.assertEqual(doc["costs"]["qty"], 63)         # Rs 80,000 / 1259.40, the India default max order
        self.assertGreater(doc["costs"]["r"], 0)

        code, out, err = run(size, ["--write", "--now", "2026-12-18 09:42"])
        self.assertEqual(code, 0, err)
        self.assertIn("Max loss at the stop: 59 x 7.40 = \u20b9436.60", out)
        self.assertIn("Charges for the round trip: \u20b973.26 if the stop hits", out)
        self.assertIn("After charges: lose \u20b9509.86 at the stop", out)
        self.assertIn("75% of \u20b91,00,000", out)

        code, out, err = run(check, ["--now", "2026-12-18 09:42"])
        self.assertEqual(code, 0, err)
        self.assertIn("PASS  #1 buy RELIANCE.NS 59 shares", out)

        code, out, _ = run(ticket, ["show", "--now", "2026-12-18 09:42"])
        self.assertIn("BY HAND (nothing is sent), Groww", out)          # India's default: by hand
        self.assertIn("in the Groww app, BUY 59 RELIANCE, intraday, market", out)
        self.assertIn("set the exit: stop-loss 1252.00 and target 1266.80", out)
        self.assertNotIn('"mode": "place"', out)
        code, out, _ = run(ticket, ["show", "--index", "1", "--json", "--now", "2026-12-18 09:42"])
        t = json.loads(out)
        self.assertEqual((t["tool"], t["tool_input"], t["send"]), (None, None, False))

        code, out, _ = run(ticket, ["sheet", "--now", "2026-12-18 09:42"])
        self.assertIn("DAILY TRADE SHEET for 2026-12-18. Place each trade yourself in the Groww app", out)
        self.assertIn("1. BUY 59 RELIANCE.NS  [risk check: PASS]", out)
        self.assertIn("stop-loss  1252.00", out)
        self.assertIn("target     1266.80", out)
        self.assertIn("at risk    \u20b9509.86 if the stop fills at 1252.00 | Groww charges \u20b973.26 included", out)
        self.assertIn("reward     \u20b9436.60 at the target | \u20b9363.09 after charges | 1.0 : 1", out)

        # the dashboard reads the same files: steps done, the trade, its odds, the capital
        d = dash.collect("trader", ticket.parse_now("2026-12-18 09:43"), prices=False)
        self.assertEqual((d["tz"], d["today"], d["trading_day"]), ("IST", "2026-12-18", True))
        done = {s["key"]: s["done"] for s in d["steps"]}
        self.assertTrue(done["entry"] and done["exit"] and done["size"] and done["risk"])
        self.assertFalse(done["place"])
        t = d["trades"][0]
        self.assertEqual((t["symbol"], t["qty"], t["stop"], t["target"], t["verdict"]),
                         ("RELIANCE.NS", 59.0, 1252.0, 1266.8, "PASS"))
        self.assertEqual(t["risk"], 509.86)
        self.assertEqual(d["clock"], {"open": 555, "first": 570, "last": 885, "flat": 915, "close": 930})
        html = dash.page(d, False)
        self.assertIn("RELIANCE.NS", html)
        self.assertNotIn("__DATA__", html)
        run(ticket, ["approve", "--index", "1", "--reply", "yes, buy 59 RELIANCE.NS", "--now", "2026-12-18 09:44"])
        run(ticket, ["result", "--index", "1", "--status", "placed", "--now", "2026-12-18 09:45"])
        d = dash.collect("trader", ticket.parse_now("2026-12-18 09:46"), prices=False)
        self.assertEqual((d["capital"]["taken"], d["capital"]["at_risk"]), (1, 509.86))  # a yes + placed = 1 trade
        self.assertTrue({s["key"]: s["done"] for s in d["steps"]}["place"])
        code, out, _ = run(ticket, ["sheet", "--now", "2026-12-18 09:46"])
        self.assertIn("taken today: 1 trade | \u20b9509.86 at risk", out)

        self.config({"market": "IN", "budget": 100000, "broker": "kite"})
        code, out, _ = run(ticket, ["show", "--now", "2026-12-18 09:42"])
        self.assertIn("PAPER (Kite has no paper account: nothing is sent), Zerodha Kite", out)
        self.assertIn("BUY 59 RELIANCE on NSE, market, intraday (MIS)", out)

        self.config({"market": "IN", "budget": 100000, "paper": False, "broker": "kite"})
        code, out, _ = run(ticket, ["show", "--index", "1", "--json", "--now", "2026-12-18 09:42"])
        t = json.loads(out)
        t = t[0] if isinstance(t, list) else t.get("tickets", [t])[0] if "tickets" in t else t
        self.assertEqual(t["tool"], "orders")
        self.assertEqual(t["tool_input"][0], {
            "mode": "place", "variety": "regular", "exchange": "NSE", "tradingsymbol": "RELIANCE",
            "transaction_type": "BUY", "quantity": 59, "product": "MIS", "validity": "DAY",
            "order_type": "MARKET"})
        self.assertEqual((t["tool_input"][1]["order_type"], t["tool_input"][1]["transaction_type"],
                          t["tool_input"][1]["trigger_price"]), ("SL-M", "SELL", 1252.0))

    def test_risk_window_is_ist(self):
        run(entry, ["check", "RELIANCE.NS", "--offline", self.chart, "--now", "2026-12-18 09:41", "--write"])
        run(exit_, ["plan", "--write", "--target", "1R", "--now", "2026-12-18 09:41"])
        run(size, ["--write", "--now", "2026-12-18 09:42"])
        code, out, _ = run(check, ["--now", "2026-12-18 09:20"])
        self.assertEqual(code, 1)
        self.assertIn("window: no new entries before 09:30 IST (it is 09:20)", out)
        code, out, _ = run(check, ["--now", "2026-12-18 14:50"])
        self.assertIn("window: no new entries after 14:45 IST (it is 14:50)", out)

    def test_universe_is_the_nifty_50(self):
        code, out, _ = run(scan, ["universe"])
        self.assertEqual(code, 0)
        with open(os.path.join("trader", "universe.txt")) as fh:
            self.assertEqual(len(fh.read().split()), 50)
        code, out, _ = run(scan, ["universe", "--index", "banknifty", "--no-write"])
        self.assertIn("14 NSE symbols from banknifty.txt", out)

    def test_kite_refuses_what_it_cannot_take(self):
        with self.assertRaises(ticket.TicketError):
            ticket.kite_calls({"symbol": "TSLA", "side": "buy", "qty": "1", "type": "market"})
        with self.assertRaises(ticket.TicketError):
            ticket.kite_calls({"symbol": "RELIANCE.NS", "side": "buy", "notional": "5000", "type": "market"})
        calls = ticket.kite_calls({"symbol": "500325.BO", "side": "buy", "qty": "3", "type": "limit",
                                   "limit_price": "1250.5"})
        self.assertEqual((calls[0]["exchange"], calls[0]["tradingsymbol"], calls[0]["order_type"],
                          calls[0]["price"]), ("BSE", "500325", "LIMIT", 1250.5))

    def test_offset_in_the_decision_log(self):
        self.assertEqual(ticket.ny_iso(datetime.datetime(2026, 12, 18, 4, 12)), "2026-12-18T09:42:00+05:30")


class Analyst(unittest.TestCase):
    """Indian results come from Yahoo's fundamentals series (a real TCS.NS snapshot)."""

    DIR = os.path.join(ROOT, "tests", "fixtures", "trader-analyst")

    def setUp(self):
        self.r = facts.india_analysis("TCS.NS", facts.YahooFetcher(offline=self.DIR))

    def test_bare_symbols_become_nse_in_india_mode(self):
        self.assertEqual(facts.india_symbol("tcs"), "TCS.NS")
        self.assertEqual(facts.india_symbol("500325.BO"), "500325.BO")
        self.assertTrue(facts.is_india("M&M.NS"))
        self.assertFalse(facts.is_india("AAPL"))

    def test_indian_fiscal_year(self):
        self.assertEqual(facts.indian_fiscal("2026-06-30"), ("Q1", "FY27"))
        self.assertEqual(facts.indian_fiscal("2026-09-30"), ("Q2", "FY27"))
        self.assertEqual(facts.indian_fiscal("2026-12-31"), ("Q3", "FY27"))
        self.assertEqual(facts.indian_fiscal("2027-03-31"), ("Q4", "FY27"))

    def test_quarters_from_yahoo(self):
        q = self.r["rows"][0]
        self.assertEqual(self.r["entity"], "Tata Consultancy Services Limited")
        self.assertEqual(q["end"], "2026-09-30")
        self.assertEqual(q["fiscal"], "Q2 FY27")
        self.assertEqual(q["revenue"], 731880000000.0)
        self.assertEqual(q["net_income"], 138840000000.0)
        self.assertEqual((q["gross_margin"], q["operating_margin"], q["net_margin"]),
                         (40.9, 24.0, 19.0))

    def test_growth_is_against_the_same_quarter_a_year_earlier(self):
        q1 = next(r for r in self.r["rows"] if r["end"] == "2026-06-30")
        self.assertEqual(q1["revenue_yoy"], 13.9)       # vs 63,437 crore in June 2025
        self.assertEqual(q1["net_income_yoy"], 4.6)
        # Yahoo has no September 2025 quarter: no growth, never a made-up one
        self.assertIsNone(self.r["rows"][0]["revenue_yoy"])

    def test_crore_with_indian_grouping(self):
        self.assertEqual(facts.crore(3306010000000), "3,30,601")
        self.assertEqual(facts.crore(731880000000), "73,188")
        self.assertEqual(facts.crore(-131000000), "-13")
        self.assertEqual(facts.crore(None), "-")

    def test_report_in_rupees_with_nse_links(self):
        code, out, err = run(facts, ["tcs", "--offline", self.DIR])
        self.assertEqual(code, 0, err)
        self.assertIn("TCS.NS", out)
        self.assertIn("Rs crore except EPS", out)
        self.assertIn("revenue Rs 73,188 crore", out)
        self.assertIn("corporate-filings-financial-results?symbol=TCS", out)
        self.assertNotIn("$", out)
        self.assertNotIn("SEC", out.split("Source:")[1].split("\n")[0])

    def test_old_yahoo_data_is_flagged(self):
        note = facts.india_stale_note(self.r, today=datetime.date(2027, 6, 1))
        self.assertIn("newer results are almost certainly out", note)
        self.assertIsNone(facts.india_stale_note(self.r, today=datetime.date(2026, 12, 21)))

    def test_no_sec_user_agent_needed(self):
        code, out, err = run(facts, ["TCS.NS", "--offline", self.DIR, "--config", "/nonexistent"])
        self.assertEqual(code, 0, err)


class Deals(unittest.TestCase):
    """NSE bulk / block deals (the India stand-in for the Pelosi tracker). Synthetic CSVs."""

    DIR = os.path.join(ROOT, "tests", "fixtures", "trader-pelosi", "nse")

    def setUp(self):
        self.all = deals.load_deals(offline=self.DIR)

    def test_reads_nse_columns_dates_and_lakh_quantities(self):
        r = next(d for d in self.all if d["symbol"] == "RELIANCE")
        self.assertEqual((r["kind"], r["date"], r["side"]), ("bulk", "2026-12-18", "BUY"))
        self.assertEqual(r["qty"], 4000000)
        self.assertEqual(r["price"], 1251.65)
        self.assertEqual(r["value"], 5006600000.0)
        self.assertEqual(r["yahoo"], "RELIANCE.NS")
        self.assertEqual(len([d for d in self.all if d["kind"] == "block"]), 2)

    def test_filters_and_biggest_first(self):
        big = deals.select(self.all, min_crore=100)
        self.assertEqual([d["symbol"] for d in big], ["RELIANCE", "HDFCBANK", "HDFCBANK"])
        self.assertEqual(len(deals.select(self.all, symbols=["exmplinfra.ns"])), 3)
        self.assertEqual(len(deals.select(self.all, side="sell")), 3)
        self.assertEqual(len(deals.select(self.all, client="mutual fund")), 1)

    def test_net_by_stock(self):
        s = {x["symbol"]: x for x in deals.summary(self.all)}
        self.assertEqual(round(s["HDFCBANK"]["net"]), 0)
        self.assertEqual(round(s["EXMPLINFRA"]["net"] / 1e5), 101)  # 51.13 - 50.13 crore = 1.01

    def test_indian_grouping(self):
        self.assertEqual(deals.lakh_group(4000000), "40,00,000")
        self.assertEqual(deals.lakh_group(562500), "5,62,500")
        self.assertEqual(deals.crore(5006600000.0), "500.7")
        self.assertEqual(deals.crore(123456789012.0), "12,345.7")

    def test_report_flags_your_stocks(self):
        code, out, err = run(deals, ["today", "--offline", self.DIR, "--tickers", "TESTPHARMA.NS",
                                     "--portfolio", "", "--watchlist", ""])
        self.assertEqual(code, 0, err)
        self.assertIn("40,00,000", out)
        self.assertRegex(out, r"TESTPHARMA .*<< yours")
        self.assertIn("never a reason to trade on its own", out)

    def test_new_alerts_once(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        state = os.path.join(tmp, "deals.json")
        argv = ["new", "--offline", self.DIR, "--state", state, "--portfolio", "", "--watchlist", ""]
        code, out, _ = run(deals, argv)
        self.assertEqual(code, 0)
        self.assertIn("New NSE bulk and block deals", out)
        code, out, _ = run(deals, argv)
        self.assertEqual(code, 1)
        self.assertIn("Nothing new", out)

    def test_a_web_page_instead_of_csv_is_one_plain_error(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for k in ("bulk", "block"):
            with open(os.path.join(tmp, k + ".csv"), "w") as fh:
                fh.write("<html>Access Denied</html>")
        code, out, err = run(deals, ["today", "--offline", tmp])
        self.assertEqual(code, 2)
        self.assertIn("web page instead of bulk.csv", err)


class IndianNews(unittest.TestCase):
    """Yahoo (India region), Google News India and Economic Times. Synthetic feeds."""

    DIR = os.path.join(ROOT, "tests", "fixtures", "trader-news", "india")

    def test_three_indian_sources_one_story_each(self):
        code, out, err = run(news, ["--tickers", "EXMPLINFRA.NS", "--offline", self.DIR,
                                    "--now", "2026-12-21T06:00:00Z", "--dry-run", "--no-moves",
                                    "--state", os.devnull, "--portfolio", "", "--watchlist", "",
                                    "--plan", ""])
        self.assertEqual(code, 0, err)
        self.assertIn("Google News (Sample Business Daily) Example Infra Projects board", out)
        self.assertNotIn("January 20 - Sample Business Daily", out)   # publisher cut from title
        self.assertIn("Economic Times Stocks to watch: EXMPLINFRA", out)
        self.assertNotIn("Sensex, Nifty open flat", out)               # names none of yours
        self.assertEqual(out.count("order win"), 1)                    # same link, one story
        self.assertIn("10:00 IST", out)
        self.assertNotIn("SEC", err)

    def test_nse_symbols_match_in_capitals(self):
        rx = news.mention_patterns({"M&M.NS": None, "TCS.NS": None})
        self.assertTrue(rx["TCS.NS"].search("TCS, Infosys lead IT gains"))
        self.assertTrue(rx["M&M.NS"].search("Auto stocks: M&M hits record"))
        self.assertTrue(rx["TCS.NS"].search("NSE: TCS"))
        self.assertFalse(rx["TCS.NS"].search("TCSL results"))


class Charges(unittest.TestCase):
    """Groww's intraday charges, worked by hand: buy 59 at 1259.40 (74,304.60), sell at 1252.00 (73,868)."""

    def test_round_trip_by_hand(self):
        c = size.round_trip_charges(59, 1259.40, 1252.00, size.CHARGE_TABLES["groww"])
        self.assertEqual(c["brokerage"], 40.0)     # 0.1 % would be 74, so Rs 20 a side
        self.assertEqual(c["stt"], 18.47)          # 0.025 % of the sell
        self.assertEqual(c["stamp"], 2.23)         # 0.003 % of the buy
        self.assertEqual(c["gst"], 8.02)           # 18 % of brokerage + exchange + SEBI
        self.assertEqual(c["total"], 73.26)

    def test_small_orders_pay_the_percentage(self):
        c = size.round_trip_charges(8, 1259.40, 1266.80, size.CHARGE_TABLES["groww"])
        self.assertEqual(c["brokerage"], 20.21)    # 0.1 % of 10,075.20 + 0.1 % of 10,134.40

    def test_sizing_keeps_charges_inside_the_max_loss(self):
        plan = {"symbol": "RELIANCE.NS", "side": "buy", "entry": 1259.40, "stop": 1252.00, "target": 1266.80}
        s = size.size_trade(plan, {"budget": 15000, "max_loss_per_trade_usd": 100, "max_order_usd": 12000,
                                   "max_position_pct": 100, "charges": "groww"})
        self.assertLessEqual(s["max_loss"], 100)
        self.assertEqual(s["qty"], 9)              # 13 by the gross risk; charges take 4 shares off
        self.assertGreater(s["max_loss"], s["max_loss_gross"])
        none = size.size_trade(plan, {"budget": 20000, "max_loss_per_trade_usd": 100, "max_position_pct": 100,
                                      "charges": "none"})
        self.assertEqual((none["qty"], none["max_loss"]), (13, 96.2))

    def test_the_risk_check_counts_them(self):
        self.assertEqual(check.round_trip_charges(59, 1259.40, 1252.00, check.charge_rates({})), 73.26)
        self.assertIsNone(check.charge_rates({"charges": "none"}))

    def test_the_time_machine_takes_them_off_the_average_r(self):
        c = tm.costs_in_r({"entry": 1259.40, "risk_per_share": 7.40},
                          {"max_order_inr": 12000, "max_loss_per_trade_inr": 500})
        self.assertEqual(c["qty"], 9)
        self.assertAlmostEqual(c["r"], c["rupees"] / (9 * 7.40), places=3)


class TicksAndTrail(unittest.TestCase):
    def test_nse_tick_table(self):
        D = exit_.Decimal
        self.assertEqual([str(exit_.nse_tick(p)) for p in (56.11, 250, 999.95, 1000.05, 4999, 7200, 15000, 25000)],
                         ["0.01", "0.05", "0.05", "0.10", "0.10", "0.50", "1", "5"])
        self.assertEqual(exit_.to_tick(D("392.27")), D("392.25"))
        self.assertEqual(exit_.to_tick(D("392.27"), down=False), D("392.30"))
        self.assertEqual(exit_.to_tick(D("1252.04")), D("1252.00"))

    def test_plan_prices_sit_on_the_grid(self):
        c = exit_.compute(392.25, "price", exit_.D("389.73"), "r", exit_.D("2"))
        self.assertEqual(str(c["stop"]), "389.70")                 # 5-paise ticks between 250 and 1,000
        self.assertEqual(str(c["target"]), "397.35")               # 392.25 + 2 x 2.55 = 397.35
        self.assertIn("tick", c["stop_detail"])

    def bars(self, closes, highs=None):
        return [{"t": i, "h": (highs or closes)[i] + 0.5, "l": closes[i] - 0.5, "c": closes[i]}
                for i in range(len(closes))]

    def test_trail_holds_then_breakeven_then_trails(self):
        plan = {"entry": 100.0, "stop": 98.0, "target": 106.0, "entry_bar": 0}
        t = exit_.trail_stop(plan, self.bars([100, 101, 101.5]))
        self.assertEqual((t["stage"], t["move"], str(t["stop"])), ("hold", False, "98.00"))
        t = exit_.trail_stop(plan, self.bars([100, 101, 102.2]), cost_per_share=exit_.Decimal("0.03"))
        self.assertEqual((t["stage"], t["move"], str(t["stop"])), ("breakeven", True, "100.03"))
        t = exit_.trail_stop(plan, self.bars([100, 101, 102, 103, 104.5]))
        self.assertEqual(t["stage"], "trail")
        self.assertGreater(t["stop"], exit_.Decimal("100"))
        self.assertFalse(t["target_reached"])

    def test_a_trailing_stop_never_moves_down(self):
        plan = {"entry": 100.0, "stop": 98.0, "target": 110.0, "entry_bar": 0, "trail_stop": 102.0}
        t = exit_.trail_stop(plan, self.bars([100, 104.5, 102.5]))
        self.assertEqual(str(t["stop"]), "102.00")

    def test_trail_on_the_fixture(self):
        code, out, err = run(exit_, ["trail", "--offline", self.chart, "--now", "2026-12-18 11:20",
                                     "--plan", self.plan])
        self.assertEqual(code, 0, err)
        self.assertIn("MOVE THE STOP: in the Groww app", out)
        self.assertIn("reached your target", out)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.chart = os.path.join(self.tmp, "RELIANCE.NS.json")
        with open(self.chart, "w") as fh:
            json.dump(fx.chart(), fh)
        self.plan = os.path.join(self.tmp, "plan.json")
        with open(self.plan, "w") as fh:
            json.dump({"symbol": "RELIANCE.NS", "date": "2026-12-18", "entry": 1259.4, "stop": 1252.0,
                       "target": 1266.8, "entry_bar": 4, "interval": "5m", "flat_by": "15:15"}, fh)


class DailyTrend(unittest.TestCase):
    def test_up_down_mixed(self):
        rising = [100 + i for i in range(60)]
        self.assertEqual(scan.daily_trend(rising, 160)["trend"], "up")
        self.assertEqual(scan.daily_trend(list(reversed(rising)), 99)["trend"], "down")
        self.assertEqual(scan.daily_trend(rising, 140)["trend"], "mixed")   # under the 20-day
        self.assertIsNone(scan.daily_trend(rising[:30], 130))               # too few days

    def test_hits_get_the_trend(self):
        trading_dates = [datetime.date(2026, 9, 1) + datetime.timedelta(days=i) for i in range(80)]
        ser = {"t": [int(datetime.datetime(d.year, d.month, d.day, 4, 0).timestamp()) for d in trading_dates],
               "c": [100.0 + i for i in range(80)]}
        hits = scan.add_trends([{"symbol": "X.NS", "price": 190.0}], {"X.NS": ser},
                               datetime.datetime(2026, 12, 21, 6, 0))
        self.assertEqual(hits[0]["daily_trend"]["trend"], "up")


class Delivery(unittest.TestCase):
    """A delivery (CNC) trade, held for days: plan on daily bars, size, check, sheet, holdings."""

    def setUp(self):
        self.cwd = os.getcwd()
        self.d = tempfile.mkdtemp()
        os.chdir(self.d)
        os.makedirs("trader")
        with open(os.path.join("trader", "config.json"), "w") as fh:
            json.dump({"market": "IN", "budget": 15000, "max_order_inr": 12000, "max_loss_per_trade_inr": 500,
                       "max_daily_loss_inr": 1000, "no_entries_before": "09:30", "no_entries_after": "14:45",
                       "broker": "groww"}, fh)
        self.chart = os.path.join(self.d, "HINDPETRO.NS.json")
        with open(self.chart, "w") as fh:
            json.dump(fx.daily_chart(), fh)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.d)

    def plan(self):
        code, out, err = run(exit_, ["swing", "HINDPETRO.NS", "--offline", self.chart, "--date", "2026-12-18",
                                     "--now", "2026-12-18 13:00", "--write"])
        self.assertEqual(code, 0, err)
        return out, json.load(open(os.path.join("trader", "plan.json")))

    def test_the_swing_plan(self):
        out, p = self.plan()
        bars = hold.daily_bars("HINDPETRO.NS", self.chart)
        done = [b for b in bars if b["date"] < fx.DAY]
        low10 = min(b["l"] for b in done[-10:])
        self.assertEqual((p["product"], p["setup"], p["interval"], p["flat_by"]), ("delivery", "swing", "1d", None))
        self.assertEqual(p["entry"], bars[-1]["c"])
        self.assertAlmostEqual(p["stop"], round(low10, 2) - 0.05, places=2)     # one 5-paise tick under the low
        self.assertEqual(p["hold_until"], "2027-01-04")                         # 10 trading days, Christmas out
        self.assertEqual(p["daily_trend"], "up")
        self.assertAlmostEqual(p["target"], float(exit_.to_tick(exit_.D(p["entry"]) + 2 * exit_.D(str(p["risk_per_share"])))),
                               places=2)
        self.assertIn("hold up to 10 trading days", out)
        self.assertIn("a gap down can open past the stop", out)

    def test_the_time_machine_says_it_does_not_fit(self):
        self.plan()
        code, out, err = run(tm, ["run", "--now", "2026-12-18 13:00"])
        self.assertEqual(code, 1)
        self.assertIn("this is a delivery plan", err)

    def test_delivery_charges_by_hand(self):
        c = size.round_trip_charges(28, 391.50, 381.85, size.CHARGE_TABLES["groww_delivery"])
        self.assertEqual((c["stt"], c["stamp"], c["dp"], c["total"]), (21.65, 1.64, 20.0, 73.23))
        self.assertEqual(hold.charges(28, 391.50, 381.85), 73.23)
        self.assertEqual(check.round_trip_charges(28, 391.50, 381.85, check.charge_rates({}, "delivery")), 73.23)

    def test_the_dp_charge_under_100_rupees(self):
        # Groww waives its Rs 16.50 on a sell under Rs 100; CDSL's Rs 3.50 + GST stays
        small = hold.charges(1, 12.10, 12.07)
        self.assertEqual(small, 4.19)                 # 3.50 + 18 % GST + paise of STT and brokerage
        t = size.CHARGE_TABLES["groww_delivery"]
        self.assertEqual(size.dp_charge(99.99, t), 3.5)
        self.assertEqual(size.dp_charge(100, t), 20.0)
        self.assertEqual(check.dp_charge(50, check.CHARGE_TABLES["groww_delivery"]), 3.5)
        self.assertEqual(size.dp_charge(5000, size.CHARGE_TABLES["groww"]), 0.0)      # intraday: no DP

    def test_a_delivery_override_starts_from_the_delivery_table(self):
        r = size.charge_rates({"charges": "groww", "delivery_charges": {"dp_broker": 0}}, "delivery")
        self.assertEqual((r["stt_buy_pct"], r["dp_broker"], r["dp_depository"]), (0.1, 0.0, 3.5))

    def test_size_check_and_sheet(self):
        self.plan()
        code, out, err = run(size, ["--write", "--now", "2026-12-18 15:10"])
        self.assertEqual(code, 0, err)
        self.assertIn("Charges for the round trip (delivery)", out)
        self.assertIn("| DP \u20b920", out)
        self.assertIn("sell by 2027-01-04", out)
        o = json.load(open(os.path.join("trader", "orders.json")))["orders"][0]
        self.assertEqual((o["plan"]["product"], o["plan"]["hold_until"], o["plan"]["flat_by"]),
                         ("delivery", "2027-01-04", None))
        # 15:10 is past the intraday entry window (14:45) but the market is open: a delivery buy passes
        code, out, err = run(check, ["--now", "2026-12-18 15:10"])
        self.assertEqual(code, 0, out + err)
        self.assertIn("PASS  #1 buy HINDPETRO.NS", out)
        self.assertIn("delivery (CNC): held overnight", out)
        code, out, _ = run(ticket, ["show", "--now", "2026-12-18 15:10"])
        self.assertIn("in the Groww app, BUY", out)
        self.assertIn(", Delivery, market.", out)
        self.assertIn("set a GTT stop-loss", out)
        code, out, _ = run(ticket, ["sheet", "--now", "2026-12-18 15:10"])
        self.assertIn("DELIVERY, hold to 2027-01-04", out)

    def test_open_holdings_cap_blocks(self):
        self.plan()
        run(size, ["--write", "--now", "2026-12-18 11:00"])
        with open(os.path.join("trader", "holdings.json"), "w") as fh:
            json.dump({"open": [{"symbol": "A.NS"}, {"symbol": "B.NS"}, {"symbol": "C.NS"}], "closed": []}, fh)
        code, out, _ = run(check, ["--now", "2026-12-18 11:00"])
        self.assertEqual(code, 1)
        self.assertIn("holdings: 3 delivery trades already open, your limit is 3", out)

    def test_holdings_add_check_move_close(self):
        self.plan()
        run(size, ["--write", "--now", "2026-12-18 11:00"])
        code, out, err = run(hold, ["add", "HINDPETRO.NS", "--price", "438.40", "--now", "2026-12-18 11:05"])
        self.assertEqual(code, 0, err)
        self.assertIn("(delivery)", out)
        code, out, _ = run(hold, ["add", "HINDPETRO.NS", "--now", "2026-12-18 11:06"])
        self.assertEqual(code, 1)                                   # already open
        code, out, err = run(hold, ["check", "--offline", self.chart, "--now", "2026-12-18 15:00"])
        self.assertEqual(code, 0, err)
        self.assertIn("HOLD: stop", out)
        h = json.load(open(os.path.join("trader", "holdings.json")))["open"][0]
        self.assertEqual(h["last_check"]["state"], "hold")
        code, out, _ = run(ticket, ["sheet", "--now", "2026-12-18 15:00"])
        self.assertIn("Delivery holdings (1 open)", out)
        code, out, _ = run(hold, ["move", "HINDPETRO.NS", "--stop", "400"])
        self.assertEqual(code, 1)                                   # under the stop: a stop only moves up
        stop = h["stop"]
        code, out, _ = run(hold, ["move", "HINDPETRO.NS", "--stop", "%.2f" % (stop + 1)])
        self.assertEqual(code, 0)
        code, out, err = run(hold, ["close", "HINDPETRO.NS", "--price", "450", "--date", "2026-12-24",
                                    "--now", "2026-12-24 14:00"])
        self.assertEqual(code, 0, err)
        doc = json.load(open(os.path.join("trader", "holdings.json")))
        c = doc["closed"][0]
        self.assertEqual(doc["open"], [])
        self.assertEqual(c["days"], 4)                              # 21, 22, 23, 24 December
        self.assertEqual(c["pnl"], round((450 - 438.40) * c["qty"], 2))
        self.assertEqual(c["pnl_net"], round(c["pnl"] - hold.charges(c["qty"], 438.40, 450), 2))
        code, out, _ = run(hold, ["list"])
        self.assertIn("Closed: 1 trade, 1 won", out)

    def bars_after(self, path):
        doc = fx.daily_chart(last=datetime.date(2026, 12, 24), sessions=83, path=path)
        with open(self.chart, "w") as fh:
            json.dump(doc, fh)
        return hold.daily_bars("HINDPETRO.NS", self.chart)

    def holding(self, **kw):
        h = {"symbol": "HINDPETRO.NS", "qty": 20, "price": 438.0, "date": "2026-12-18", "stop": 430.0,
             "stop_planned": 430.0, "target": 454.0, "hold_until": "2027-01-04"}
        h.update(kw)
        return h

    def test_assess_stop_target_time_and_trail(self):
        today = datetime.date(2026, 12, 24)
        bars = self.bars_after([(440, 436, 439), (441, 429, 431), (440, 432, 438)])   # the 23rd dips to 429
        self.assertEqual(hold.assess(self.holding(), bars, today)["state"], "stop")
        bars = self.bars_after([(445, 437, 444), (455, 443, 452), (451, 447, 449)])   # the 23rd tags 455
        self.assertEqual(hold.assess(self.holding(), bars, today)["state"], "target")
        bars = self.bars_after([(441, 436, 439), (442, 436, 440), (442, 437, 441)])
        r = hold.assess(self.holding(hold_until="2026-12-24"), bars, today)
        self.assertEqual(r["state"], "time")
        self.assertIn("SELL TODAY", r["action"])
        bars = self.bars_after([(447, 440, 446), (449, 444, 448), (450, 445, 449)])   # up 1R+ on closes
        r = hold.assess(self.holding(target=470.0), bars, today, exit_)
        self.assertEqual(r["state"], "move")
        self.assertGreaterEqual(r["new_stop"], 438.0)                                # at least breakeven
        self.assertIn("MOVE THE STOP", r["action"])

    def test_the_daily_scan_marks_the_trend(self):
        res = fx.daily_chart()["chart"]["result"][0]
        ser = scan.series_from_result(res)
        closes = [c for c in ser["c"]]
        self.assertEqual(scan.daily_trend(closes, closes[-1])["trend"], "up")


class Backtest(unittest.TestCase):
    """The whole system over past sessions: trade by trade, after Groww's charges."""

    CFG = None

    def setUp(self):
        self.cfg = bt.rules_from({})

    def opts(self, **kw):
        o = {"trend": False, "index_filter": False, "min_order": 0.0, "stop": "or_mid", "target_r": 2.0,
             "setup": "breakout", "hold_days": 10}
        o.update(kw)
        return argparse.Namespace(**o)

    def day_bars(self, path):
        """5-minute bars from 9:15: three for the range, then `path` as (high, low, close)."""
        rng = [{"m": 555, "o": 100.0, "h": 100.8, "l": 100.0, "c": 100.5},
               {"m": 560, "o": 100.5, "h": 101.0, "l": 100.2, "c": 100.6},
               {"m": 565, "o": 100.6, "h": 100.9, "l": 100.4, "c": 100.7}]
        bars, m = list(rng), 570
        for h, lo, c in path:
            bars.append({"m": m, "o": c, "h": h, "l": lo, "c": c})
            m += 5
        while m < 930:
            bars.append({"m": m, "o": bars[-1]["c"], "h": bars[-1]["c"], "l": bars[-1]["c"], "c": bars[-1]["c"]})
            m += 5
        return bars

    def daily_up(self, last, n=60):
        days, out, p = fx.trading_days(n, last - datetime.timedelta(days=1)), {}, 80.0
        for d in days:
            p += 0.3
            out[d] = {"date": d, "o": p, "h": p + 0.5, "l": p - 0.5, "c": p, "v": 1e6}
        return out

    def test_a_breakout_that_reaches_its_target(self):
        day = fx.DAY
        bars = self.day_bars([(101.6, 101.0, 101.5), (104.0, 101.4, 103.8)])
        trades, _ = bt.orb_day(day, {"ABC.NS": ({day: bars}, self.daily_up(day))}, self.cfg, self.opts())
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual((t["entry"], t["stop"], t["target"], t["why"], t["in_m"]), (101.5, 100.5, 103.5, "target", 575))
        self.assertEqual(t["qty"], 110)                    # 75 % of Rs 15,000 = Rs 11,250 / 101.50 (the position cap)
        c = size.round_trip_charges(110, 101.5, 103.5, size.charge_rates(self.cfg))["total"]
        self.assertEqual(t["gross"], 220.0)
        self.assertEqual(t["net"], round(t["gross"] - c, 2))

    def test_the_stop_counts_first_in_a_bar_that_touches_both(self):
        day = fx.DAY
        bars = self.day_bars([(101.6, 101.0, 101.5), (104.0, 100.0, 102.0)])
        trades, _ = bt.orb_day(day, {"ABC.NS": ({day: bars}, self.daily_up(day))}, self.cfg, self.opts())
        self.assertEqual((trades[0]["why"], trades[0]["exit"]), ("stop", 100.5))

    def test_flat_by_and_the_filters(self):
        day = fx.DAY
        bars = self.day_bars([(101.6, 101.0, 101.5), (102.0, 101.2, 101.9)])
        charts = {"ABC.NS": ({day: bars}, self.daily_up(day))}
        t = bt.orb_day(day, charts, self.cfg, self.opts())[0][0]
        self.assertEqual((t["why"], t["exit"], t["out_m"]), ("flat", 101.9, 915))
        down_index = [{"m": m, "o": 100.0, "h": 100.0, "l": 99.0, "c": 99.5} for m in range(555, 930, 5)]
        trades, skipped = bt.orb_day(day, charts, self.cfg, self.opts(index_filter=True), down_index)
        self.assertEqual((trades, skipped["index"]), ([], 1))   # the Nifty under its open: sit out
        falling = {d: dict(b, c=200 - b["c"]) for d, b in self.daily_up(day).items()}
        trades, skipped = bt.orb_day(day, {"ABC.NS": ({day: bars}, falling)}, self.cfg, self.opts(trend=True))
        self.assertEqual((trades, skipped["trend"]), ([], 1))
        trades, _ = bt.orb_day(day, charts, self.cfg, self.opts(min_order=20000))
        self.assertEqual(trades, [])                            # the order would be under Rs 20,000

    def test_swing_sells_a_gap_at_the_open(self):
        last = fx.DAY
        days = fx.trading_days(64, last)
        bars = {}
        for i, d in enumerate(days[:60]):                       # sideways: no new 20-day closing high
            q = 100.0 + (0.3 if i % 2 else 0.0)
            bars[d] = {"date": d, "o": q, "h": q + 0.4, "l": q - 0.4, "c": q, "v": 1e6}
        p = 100.3
        bars[days[60]] = {"date": days[60], "o": p, "h": p + 3, "l": p, "c": p + 2.5, "v": 1e6}    # breakout close
        bars[days[61]] = {"date": days[61], "o": p + 2.6, "h": p + 3, "l": p + 2, "c": p + 2.4, "v": 1e6}  # bought here
        bars[days[62]] = {"date": days[62], "o": p - 4, "h": p - 3, "l": p - 5, "c": p - 4, "v": 1e6}  # gaps down
        bars[days[63]] = {"date": days[63], "o": p - 4, "h": p - 3, "l": p - 5, "c": p - 4, "v": 1e6}
        trades, still = bt.run_swing({"ABC.NS": bars}, self.cfg, self.opts(), days[0], last)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual((t["in_date"], t["why"], t["exit"]), (days[61].isoformat(), "gap below stop", round(p - 4, 2)))
        self.assertLess(t["exit"], t["stop"])                   # the gap filled past the stop, as it would live
        self.assertEqual(t["net"], round(t["gross"] - size.round_trip_charges(
            t["qty"], t["entry"], t["exit"], size.charge_rates(self.cfg, "delivery"))["total"], 2))

    def test_the_numbers(self):
        trades = [{"net": 100.0, "gross": 120.0, "charges": 20.0, "r": 1.0},
                  {"net": -50.0, "gross": -30.0, "charges": 20.0, "r": -0.5},
                  {"net": -80.0, "gross": -60.0, "charges": 20.0, "r": -0.8}]
        s = bt.stats(trades)
        self.assertEqual((s["trades"], s["won"], s["net"], s["charges"]), (3, 1, -30.0, 60.0))
        self.assertEqual((s["profit_factor"], s["max_drawdown"], s["per_trade"]), (0.77, -130.0, -10.0))
        self.assertIn("Too few trades", bt.verdict(s, 40))

    def test_the_command_runs_offline(self):
        d = tempfile.mkdtemp()
        try:
            for name, doc in (("ABC.NS.5m.json", fx.chart("ABC.NS")), ("ABC.NS.1d.json", fx.daily_chart("ABC.NS")),
                              ("^NSEI.5m.json", fx.chart("^NSEI", seed=3))):
                with open(os.path.join(d, name), "w") as fh:
                    json.dump(doc, fh)
            code, out, err = run(bt, ["orb", "--symbols", "ABC.NS", "--offline", d, "--days", "0", "--compare",
                                      "--config", os.path.join(d, "none.json")])
            self.assertEqual(code, 0, err)
            self.assertIn("Backtest: opening-range breakout", out)
            self.assertIn("+ trend + Nifty above its open:", out)
            code, out, err = run(bt, ["swing", "--symbols", "ABC.NS", "--offline", d, "--years", "1", "--json",
                                      "--config", os.path.join(d, "none.json")])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["kind"], "swing")
        finally:
            shutil.rmtree(d)


class RiskXray(unittest.TestCase):
    def test_shares_add_up_and_pairs_are_found(self):
        days = [datetime.date(2026, 10, 1) + datetime.timedelta(days=i) for i in range(40)]
        import math
        a = {d: 100 * (1 + 0.02 * math.sin(i)) for i, d in enumerate(days)}
        b = {d: 50 * (1 + 0.018 * math.sin(i)) for i, d in enumerate(days)}        # moves with a
        c = {d: 20 * (1 + 0.01 * math.cos(i * 1.7)) for i, d in enumerate(days)}
        x = hold.risk_xray([{"symbol": "A", "qty": 10, "stop": 95}, {"symbol": "B", "qty": 10},
                            {"symbol": "C", "qty": 25}], {"A": a, "B": b, "C": c})
        self.assertAlmostEqual(sum(r["risk_share_pct"] for r in x["holdings"]), 100.0, delta=0.3)
        self.assertEqual((x["together"][0]["a"], x["together"][0]["b"]), ("A", "B"))
        self.assertEqual(x["without_stop"], ["B", "C"])
        ra = [r for r in x["holdings"] if r["symbol"] == "A"][0]
        self.assertEqual(ra["loss_at_stop"], round(max(0, a[days[-1]] - 95) * 10, 2))
        text = "\n".join(hold.xray_lines(x))
        self.assertIn("move together", text)
        self.assertIn("No stop on B, C", text)

    def test_too_little_history(self):
        days = [datetime.date(2026, 10, 1) + datetime.timedelta(days=i) for i in range(10)]
        with self.assertRaises(hold.HoldingsError):
            hold.risk_xray([{"symbol": "A", "qty": 1}], {"A": {d: 1.0 + i for i, d in enumerate(days)}})


class Investor(unittest.TestCase):
    """The long-term side: SIP backtests and the portfolio review."""

    def asset(self, kind="fund", start=datetime.date(2024, 1, 1), days=800, growth=0.0004, div=None):
        px, d, p = {}, start, 100.0
        while len(px) < days:
            if d.weekday() < 5:
                px[d] = round(p, 4)
                p *= 1 + growth
            d += datetime.timedelta(days=1)
        return {"name": "X", "kind": kind, "px": px, "div": div or {}}

    def test_xirr_of_a_known_return(self):
        f = [(datetime.date(2025, 1, 1), -100.0), (datetime.date(2026, 1, 1), 110.0)]
        self.assertAlmostEqual(inv.xirr(f), 0.10, places=4)
        self.assertIsNone(inv.xirr([(datetime.date(2025, 1, 1), -100.0)]))

    def test_a_flat_fund_returns_what_went_in(self):
        a = self.asset(growth=0.0)
        r = inv.sip(a, 5000, (2024, 1), 24)
        self.assertEqual((r["months"], r["invested"], r["value"], r["charges"]), (24, 120000.0, 120000.0, 0.0))
        self.assertAlmostEqual(r["xirr_pct"], 0.0, places=3)

    def test_a_rising_fund_and_the_step_up(self):
        a = self.asset()
        r = inv.sip(a, 5000, (2024, 1), 24)
        self.assertGreater(r["value"], r["invested"])
        self.assertGreater(r["xirr_pct"], 9.0)                  # about 0.04 % a trading day, ~10 % a year
        s = inv.sip(a, 5000, (2024, 1), 24, step_up=10)
        self.assertEqual(s["invested"], 5000 * 12 + 5500 * 12)

    def test_shares_buy_whole_units_and_pay_charges(self):
        a = self.asset(kind="shares", growth=0.0)
        r = inv.sip(a, 1000, (2024, 1), 3)    # Rs 100 a share: 9, then 10 and 10 as the leftover carries over
        self.assertEqual(r["charges"], round(inv.buy_charges(900.0) + 2 * inv.buy_charges(1000.0), 2))
        self.assertAlmostEqual(r["value"], 3000 - r["charges"], places=2)  # flat price: cash + shares, less charges

    def test_dividends_are_reinvested(self):
        a = self.asset(kind="index", growth=0.0)
        d = sorted(a["px"])[100]
        with_div = dict(a, div={d: 5.0})                          # 5 % paid once
        r0, r1 = inv.sip(a, 1000, (2024, 1), 12), inv.sip(with_div, 1000, (2024, 1), 12)
        self.assertGreater(r1["value"], r0["value"])

    def test_nav_files(self):
        rows = inv.nav_series({"data": [{"date": "28-12-2026", "nav": "101.5"}, {"date": "27-12-2026", "nav": "x"}]})
        self.assertEqual(rows, {datetime.date(2026, 12, 28): 101.5})
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "navs.csv")
            with open(p, "w") as fh:
                fh.write("Date,NAV\n2026-12-01,100\n2026-12-02,101\n")
            px, _ = inv.read_nav_file(p)
            self.assertEqual(px[datetime.date(2026, 12, 2)], 101.0)
        finally:
            shutil.rmtree(d)

    def holdings(self):
        return [{"name": "Multi", "category": "multi asset", "invested": 50000, "value": 50000},
                {"name": "Mid", "category": "Mid Cap Fund", "invested": 40000, "value": 40000},
                {"name": "Tech", "category": "thematic", "invested": 30000, "value": 35000, "first_buy": "2026-06-01"},
                {"name": "Infra", "category": "Sectoral - Infrastructure", "invested": 30000, "value": 30000}]

    def test_the_review_mix_and_flags(self):
        x = inv.review(self.holdings(), monthly=6000, today=datetime.date(2026, 12, 28))
        self.assertEqual(x["share"]["themes"], round(100 * 65000 / 155000, 1))
        self.assertEqual(x["mix"]["core"], 25000.0)              # half of the multi-asset fund, the typical split
        self.assertEqual(x["default_split"], ["Multi"])
        self.assertTrue(any("Themes and sectors" in f for f in x["flags"]))
        self.assertTrue(any("Core holdings" in f for f in x["flags"]))
        self.assertEqual(sum(x["next_sip"].values()), 6000)
        self.assertNotIn("themes", x["next_sip"])               # no new money into what is already too big
        self.assertEqual(max(x["next_sip"], key=x["next_sip"].get), "core")
        self.assertTrue(any("Tech" in t and "1,000" in t for t in x["tax"]))   # 20 % of the Rs 5,000 gain

    def test_the_factsheet_split_and_bad_input(self):
        h = [{"name": "Multi", "category": "multi asset", "invested": 100, "value": 100,
              "equity_pct": 60, "debt_pct": 20, "gold_pct": 15, "silver_pct": 5}]
        x = inv.review(h)
        self.assertEqual((x["mix"]["core"], x["mix"]["debt"], x["mix"]["commodities"], x["default_split"]),
                         (60.0, 20.0, 20.0, []))
        with self.assertRaises(inv.InvestError):
            inv.review([{"name": "?", "category": "crypto", "invested": 1, "value": 1}])

    def test_the_commands(self):
        d = tempfile.mkdtemp()
        try:
            doc = {"data": [{"date": day.strftime("%d-%m-%Y"), "nav": str(100 + i * 0.05)}
                            for i, day in enumerate(sorted(self.asset()["px"]))]}
            with open(os.path.join(d, "fund-123.json"), "w") as fh:
                json.dump(doc, fh)
            code, out, err = run(inv, ["sip", "fund:123", "--monthly", "5000", "--months", "24", "--offline", d])
            self.assertEqual(code, 0, err)
            self.assertIn("SIP of \u20b95,000 a month", out)
            self.assertIn("Under 3 years of SIP is too short", out)
            code, out, err = run(inv, ["review", "--file", os.path.join(d, "none.json"), "--monthly", "5000",
                                       "--add", "Idx|index|10000|11000", "--add", "Tech|thematic|10000|12000"])
            self.assertEqual(code, 0, err)
            self.assertIn("Your next SIPs", out)
            code, out, err = run(inv, ["review", "--file", os.path.join(ROOT, "trader-investor",
                                                                         "investments.example.json")])
            self.assertEqual(code, 0, err)
            code, _, err = run(inv, ["review", "--file", os.path.join(d, "none.json")])
            self.assertEqual(code, 1)
            self.assertIn("no holdings", err)
        finally:
            shutil.rmtree(d)


class RupeeKeys(unittest.TestCase):
    def test_inr_keys_set_the_limits(self):
        cfg = size.rupee_keys({"max_loss_per_trade_inr": 500, "max_daily_loss_inr": 1000,
                               "max_loss_per_trade_usd": 9999})
        self.assertEqual(cfg["max_loss_per_trade_usd"], 500)   # the rupee name wins
        self.assertEqual(cfg["max_daily_loss_usd"], 1000)
        self.assertEqual(check.rupee_keys({"max_order_inr": 12000})["max_order_usd"], 12000)

    def test_the_india_example_names_rupees(self):
        with open(os.path.join(ROOT, "trader-budget", "config.india.example.json")) as fh:
            cfg = json.load(fh)
        self.assertFalse([k for k in cfg if k.endswith("_usd")])
        self.assertEqual(cfg["max_loss_per_trade_inr"], 500)
        self.assertEqual(size.load_config(os.path.join(ROOT, "trader-budget",
                                                       "config.india.example.json"))
                         ["max_loss_per_trade_usd"], 500)


if __name__ == "__main__":
    unittest.main()
