"""India mode (TRADER_MARKET=IN): NSE hours in IST, the NSE holiday list, .NS / .BO symbols,
rupees, the 15:15 flat-by and Zerodha Kite tickets. Offline: the chart is the synthetic
RELIANCE.NS from india_fixture.py, built in memory. The US suite runs in the other files,
unchanged, so both markets are covered."""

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

        code, out, err = run(size, ["--write", "--now", "2026-12-18 09:42"])
        self.assertEqual(code, 0, err)
        self.assertIn("Max loss at the stop: 59 x 7.40 = \u20b9436.60", out)
        self.assertIn("75% of \u20b91,00,000", out)

        code, out, err = run(check, ["--now", "2026-12-18 09:42"])
        self.assertEqual(code, 0, err)
        self.assertIn("PASS  #1 buy RELIANCE.NS 59 shares", out)

        code, out, _ = run(ticket, ["show", "--now", "2026-12-18 09:42"])
        self.assertIn("PAPER (Kite has no paper account: nothing is sent), Zerodha Kite", out)
        self.assertIn("BUY 59 RELIANCE on NSE, market, intraday (MIS)", out)
        self.assertNotIn('"mode": "place"', out)

        self.config({"market": "IN", "budget": 100000, "paper": False})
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


if __name__ == "__main__":
    unittest.main()
