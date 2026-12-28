# The Day Trader skill

<p align="center">
  <img src=".github/assets/hero.svg" alt="Day Trader skill, India edition: 11 Claude skills that scan the Nifty 50, time the entry, replay it 10,000 times and size it in rupees" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/market-NSE%20%C2%B7%20IST-ff9933?style=for-the-badge" alt="Market: NSE, IST">
  <img src="https://img.shields.io/badge/python-3.8%2B-5aa9ff?style=for-the-badge" alt="Python 3.8+">
  <img src="https://img.shields.io/badge/dependencies-none-2fbf71?style=for-the-badge" alt="No dependencies">
  <img src="https://img.shields.io/badge/tests-393%20offline-2fbf71?style=for-the-badge" alt="393 offline tests">
  <img src="https://img.shields.io/badge/paper%20trading-default-f5c04a?style=for-the-badge" alt="Paper trading by default">
  <img src="https://img.shields.io/badge/license-MIT-94a0b8?style=for-the-badge" alt="MIT license">
</p>

<p align="center">
  <a href="#quick-start-india"><b>Quick start</b></a> ·
  <a href="#a-trading-day-on-indian-time"><b>The day</b></a> ·
  <a href="#one-trade-eight-skills"><b>The skills</b></a> ·
  <a href="#the-time-machine"><b>Time Machine</b></a> ·
  <a href="#your-starter-config"><b>Config</b></a> ·
  <a href="#honest-limits"><b>Limits</b></a> ·
  <a href="#the-original-pack-us"><b>US original</b></a>
</p>

The India edition of [Jake Schincariol's Day Trader skill](https://github.com/Jakeschincariol/day-trader-skill):
the same 11 Claude skills, made to work on the **NSE**. Indian symbols (`RELIANCE.NS`), Indian
time (9:15 to 3:30 IST), the NSE holiday list, the **Nifty 50** as the scan list, rupee sizing and a
**daily trade sheet you place by hand in Groww**: no automated orders. Free, MIT, no signup, no API key: plain Python on free public data.

> [!IMPORTANT]
> Nothing in this pack places an order. With `"broker": "groww"` (the India default) it never talks
> to any broker: it plans the trade, sizes it to your capital and limits, and you place it yourself
> in the Groww app.

## Quick start (India)

**1. Install** in Claude Code:

```
/plugin marketplace add mukundpai/day-trader-skill-india
/plugin install day-trader-skill@day-trader-skill
```

or copy the folders: `git clone https://github.com/mukundpai/day-trader-skill-india.git`, then
`cp -r day-trader-skill-india/trader-* ~/.claude/skills/`. Python 3.8+, nothing to pip install.

**2. Point it at India.** Copy `trader-budget/config.india.example.json` to `trader/config.json`.
The one line that matters is `"market": "IN"` (or `export TRADER_MARKET=IN`).

**3. Pick the list, then trade the day:**

```bash
python3 trader-scanner/scan.py universe                    # the Nifty 50 -> trader/universe.txt
python3 trader-scanner/scan.py universe --index banknifty  # or the 14 Bank Nifty stocks
python3 trader-scanner/scan.py daily                       # before 9:15: daily setups
python3 trader-scanner/scan.py orb                         # after 9:35: opening-range breakouts
```

Then in Claude: `/trader-entry RELIANCE.NS`, `/trader-exit`, `/trader-timemachine`,
`/trader-budget`, `/trader-risk`, `/trader-broker`. Always write the `.NS`: a bare `RELIANCE` is a
US ticker that does not exist.

## The dashboard

Your whole trading day on one live screen: where the NSE clock is and what to do now, the eight
steps of a trade (done ones go green, the next one pulses), each trade to place by hand on a
live candle chart with its opening range, stop-loss, entry and target lines, the rupees at
risk and the reward, the Time Machine's odds, your capital and today's loss limit as meters, the
scanner's watchlist, your delivery holdings, your alerts and today's log.

<p align="center"><img src=".github/assets/dashboard.png" alt="The dashboard: the NSE day timeline with a now marker, the eight-step roadmap, a RELIANCE.NS candle chart with its opening range, stop-loss, entry and target lines and the live price, the Time Machine odds bar, and the capital meters" width="100%"></p>

Run it from your trading folder and leave it open beside the Groww app:

```bash
python3 trader-broker/dashboard.py serve --open    # http://127.0.0.1:8765, refreshes every 15 seconds
```

Or just ask Claude: "open my dashboard". It only reads your `trader/` files and listens on your own
computer (127.0.0.1); it never places or sends an order. Prices are Yahoo's, delayed.
`dashboard.py build` writes a one-off snapshot to `trader/dashboard.html` instead.

## Your day, by hand

You set your capital once, in `trader/config.json`. Each day, Claude does the homework and hands
you one sheet; you place the trades yourself in the Groww app.

| when (IST) | your input | what you get |
| --- | --- | --- |
| once | budget, max loss a trade, max loss a day (`config.json`) | every trade sized to them |
| before 9:15 | "scan the Nifty 50" | stocks with a setup, and their news |
| 9:30 to 14:45 | "check RELIANCE.NS" | the entry trigger, the stop-loss and the target |
| when it triggers | "size it and check it" | shares, capital used, rupees at risk, PASS or BLOCK |
| then | "show today's sheet" / "open my dashboard" | `ticket.py sheet`: the trade sheet below, or the live dashboard |
| after a fill | "bought 8 at 1259.40" | logged; today's risk and trades left update |
| 15:15 | | the alert to close everything (intraday) |

```text
DAILY TRADE SHEET for 2026-12-18. Place each trade yourself in the Groww app: nothing is sent.

Capital
  budget ₹15,000 | max loss a trade ₹500 | max loss today ₹1,000 | at most 3 trades
  taken today: 0 trades | ₹0 at risk | ₹1,000 of today's loss limit left
  entries 09:30 to 14:45, flat by 15:15 (IST in India mode)

1. BUY 8 RELIANCE.NS  [risk check: PASS]
   entry      market (about 1259.40)
   stop-loss  1252.00
   target     1266.80
   capital    ₹10,075.20 (67% of the budget)
   at risk    ₹59.20 if the stop fills at 1252.00 (limit ₹500)
   reward     ₹59.20 at the target, 1.0 : 1
```

(An example from the test chart, not a recommendation.) In Groww, place it as an intraday order,
then set the stop-loss and the target; if the app offers stop-loss and target on the intraday
order, use them. A trade the risk check blocks says **SKIP IT** and why.

## How to use this for a trade

One trade from start to finish, with ₹15,000 and a ₹500 limit a trade. You type the words in
quotes to Claude; everything in the Groww app you do yourself. Nothing here ever places an order.

**Once, before your first day**

1. Copy `trader-budget/config.india.example.json` to `trader/config.json` and set your own
   numbers: `budget`, `max_loss_per_trade_inr`, `max_daily_loss_inr`, `max_trades_per_day`.
2. Check two things in the Groww app: your intraday brokerage rate (the tools assume 0.1 % or
   ₹20 an order, whichever is lower) and the time Groww squares off open intraday trades. If it
   is before 3:15 PM, set `flat_by` earlier.
3. Keep `"paper": true` and paper-trade for a few weeks: write down every trade the sheet gives you
   and what happened, without real money.

**Before 9:15: the homework**

4. "Scan the Nifty 50": the stocks with a daily setup (20-day breakout, flag, oversold bounce).
5. "Any news on these?": results, deals and headlines. Skip a stock with results or big news
   today; it can gap through any stop.
6. "Open my dashboard" (`python3 trader-broker/dashboard.py serve --open`) and leave it open.

**9:15 to 9:30: hands off**

7. The first 15 minutes set the opening range. No trades. Watch.

**9:30 to 14:45: find one trade**

8. "Scan for opening-range breakouts": the stocks that closed above their opening range, each
   marked with, against or mixed against the daily trend. Prefer **with the daily trend**.
9. "Check HINDPETRO.NS": the entry trigger. Wait for **TRIGGERED**; do not buy ahead of it.
10. "Plan the exit": the stop-loss (opening-range midpoint by default) and the target (2R by
    default), on the NSE price grid.
11. "Run the Time Machine": how often the target came first, how often the stop did, and the
    average result **after charges**. If it says "close to a coin flip" or the charges eat the edge,
    skip it. Skipping is a good trade too.
12. "Size it and check it": the shares, the capital, the rupees at risk with Groww's charges
    included, and **PASS** or **BLOCK**. A BLOCK is final: do not change your limits to get a PASS.

**Place it in Groww (by hand)**

13. "Show today's sheet". In the Groww app: Buy, **Intraday**, the shares on the sheet, market
    (or the limit on the sheet).
14. As soon as it fills, set the **stop-loss** and the **target** from the sheet. Never hold a
    trade without the stop-loss in place.
15. Tell Claude the fill: "bought 9 at 392.25". The sheet, the dashboard and today's limits update.

**While it is open**

16. "Set alerts from the plan": stop, target and the 15:15 flat-by alert.
17. "Trail my stop" (`python3 trader-exit/exit.py trail`) every few bars. When it says **MOVE THE
    STOP**, modify the stop-loss in Groww to the new price (breakeven at 1R, trailing from 2R).
    Only ever move a stop up, never down, never further away.

**The exit**

18. The trade ends at the stop-loss, at the target, or at **15:15**, whichever comes first. At
    15:15 close whatever is still open, win or lose. No overnight holds.
19. Tell Claude the exit price, so today's loss limit and trade count stay right.

**When to stop for the day**

- Two losing trades at ₹500 each hit the ₹1,000 daily limit: the tools block the next trade.
  Close the app.
- After 14:45: no new trades.
- Any day you feel the urge to win it back: stop.

**Holding for days instead?** See [Delivery trades](#delivery-trades-hold-for-days): plan it with
`exit.py swing`, buy it as Delivery with a GTT stop-loss, and check it each evening with
`holdings.py check`.

**After the close**

20. Look at the sheet: what you planned, what you did, what it cost after charges. Keep a simple
    journal. Change your capital only after weeks of results, never after one good day.

## A trading day on Indian time

<p align="center"><img src=".github/assets/day.svg" alt="The NSE day in IST: pre-open, the 9:15 to 9:30 opening range, entries from 9:30 to 14:45, flat by 15:15, brokers' MIS square-off around 3:20, close at 3:30" width="100%"></p>

| time (IST) | what happens | skill |
| --- | --- | --- |
| before 9:15 | daily setups: 20-day breakout, bull flag, reclaimed the 20-day average, oversold, oversold bounce | `/trader-scanner` |
| 9:15 to 9:30 | the opening range forms (first three 5-minute bars) | `/trader-scanner`, `/trader-entry` |
| 9:30 to 14:45 | new entries allowed; the first close above the range is the trigger | `/trader-entry`, `/trader-risk` |
| 14:45 to 15:15 | no new entries, manage what is open | `/trader-alerts` |
| 15:15 | flat by: every day trade closes, before the brokers' MIS auto square-off | `/trader-alerts`, `/trader-broker` |
| after 15:30 | delivery holdings: stop, target, sell-by day, move the stop | `holdings.py check` |

## One trade, eight skills

<p align="center"><img src=".github/assets/flow.svg" alt="The flow: scanner, news, entry, exit, time machine, budget, risk, trade sheet. Nothing is sent to a broker: you place the trade yourself." width="100%"></p>

| | command | job | in India mode |
| --- | --- | --- | --- |
| 1 | `/trader-scanner` | Chart Scanner | scans the Nifty 50 (or any list), 9:15 opening range |
| 2 | `/trader-news` | News Monitor | Yahoo India, Google News India and Economic Times headlines |
| 3 | `/trader-entry` | Entry Timer | watches the 5-minute bars on IST, tells you the moment |
| 4 | `/trader-exit` | Exit Planner | stop and target before you enter, flat by 15:15 |
| 5 | `/trader-timemachine` | Time Machine | 10,000 replays from the stock's own NSE bars, ending at 15:15 |
| 6 | `/trader-budget` | Budget Manager | sizes in rupees, whole shares, your max loss per trade |
| 7 | `/trader-risk` | Risk Manager | accepts `.NS` / `.BO` tickers, IST entry window, rupee limits |
| 8 | `/trader-broker` | Trade Sheet | the day's sheet for Groww: you place each trade by hand, nothing is sent |
| | `/trader-alerts` | Price Alerts | NSE clock, stop, target, flat-by alert |
| | `/trader-analyst` | Earnings Analyst | quarterly results in Rs crore, India's April to March year, NSE / BSE links |
| | `/trader-pelosi` | Big Money Tracker | NSE bulk and block deals: who bought or sold big today |
| | `/trader-investor` | Long-term Investor | SIP backtests in rupees, a yearly mutual fund review, where the next SIPs go |

## Delivery trades (hold for days)

Not every trade has to close by 3:15. A **delivery** (CNC) trade is bought one day and sold on a
later one: a swing on the daily chart, with a wider stop, a bigger move to aim for and fewer, calmer
decisions. Same rules as intraday: planned before you buy, sized to your max loss, checked, and
placed by hand.

| step | say to Claude | what happens |
| --- | --- | --- |
| pick | "scan the Nifty 50" | daily setups, each marked with or against the daily trend: prefer **with** |
| plan | "plan a delivery trade on HINDPETRO.NS" | `exit.py swing`: stop one tick under the 10-day low, target 2R, sell by 10 trading days later |
| size and check | "size it and check it" | Groww's delivery charges in the risk, at most 3 holdings open, a gap warning |
| buy | "show today's sheet" | **DELIVERY, hold to DATE**: buy as a Delivery order, then set a **GTT** stop-loss and target |
| record | "I bought 28 at 391.50" | `holdings.py add`: it joins your holdings |
| every evening | "check my holdings" | **HOLD**, **MOVE THE STOP** (breakeven at 1R, then trailing), **STOP HIT** / **TARGET HIT**, or **SELL TODAY** on the sell-by day |
| sell | "I sold HINDPETRO at 410.80" | `holdings.py close`: days held, the result before and after charges |

```bash
python3 trader-exit/exit.py swing HINDPETRO.NS --write   # the plan on daily bars
python3 trader-broker/holdings.py check                  # once a day, after the close
```

What is different from intraday:

- **Charges.** Delivery pays STT of 0.1 % on the buy and on the sell (four times intraday's), stamp
  duty of 0.015 % on the buy and a depository (DP) charge on every sell: Groww's Rs 16.50 + CDSL's
  Rs 3.50 + GST, about Rs 23.60 (Groww waives its part on a sell under Rs 100). Intraday trades and
  buys never pay it, and it shows on the contract note, not the order screen. A Rs 11,000
  round trip costs about Rs 75: aim for moves big enough to carry that, which is why the target is 2R.
- **Overnight gaps.** The stock can open below your stop the next morning, and the loss can be
  bigger than planned. A GTT stop-loss sells at the next price it can, not at your price.
- **Capital stays tied up.** Money in a holding is not available for intraday trades until you
  sell. `max_open_deliveries` (3) keeps it from piling up.
- **Your limits.** Delivery trades do not use the intraday trade count or daily loss limit; set
  `delivery_max_loss_per_trade_inr` if you want a different limit per delivery trade.
- **Taxes.** Delivery profit is a short-term capital gain if held under a year, not speculative
  income like intraday. Not tax advice.

## Real money, real rules

Four things a paper plan gets wrong, and what the tools do about them in India mode:

| | what | where |
| --- | --- | --- |
| **Charges** | Every rupee of risk includes Groww's intraday charges: brokerage (0.1 % or Rs 20 an order, whichever is lower), STT 0.025 % on the sell, the NSE transaction charge, SEBI fee, stamp duty and GST. Sizing keeps the loss at the stop, charges included, inside your max loss; the sheet shows the reward after charges; the Time Machine shows the average R after them. | `/trader-budget`, `/trader-risk`, `/trader-timemachine`, the sheet |
| **Tick sizes** | Stops and targets land on the NSE price grid: 1 paisa under Rs 250, 5 paise to Rs 1,000, 10 paise to Rs 5,000, and up. | `/trader-exit` |
| **Trailing stop** | Once a trade works, it tells you when to move the stop-loss in the app: hold under 1R, breakeven at 1R, trail by 1.5 x ATR from 2R, tighter from 3R. Measured on 5-minute closes, and it only ever moves up. | `exit.py trail`, the dashboard |
| **Daily trend** | Each opening-range breakout is marked with, against or mixed against the daily trend (price vs its 20- and 50-day averages). A breakout against the daily trend is the weaker trade. | `scan.py orb` |

```bash
python3 trader-exit/exit.py trail           # where your stop-loss belongs now
```

The charges matter more than they look. On a Rs 11,000 order with a Rs 7.40 stop, one round trip
costs about Rs 31: almost half of what the stop risks. Small orders with tight stops pay the most,
so a wider stop on fewer shares (same rupee risk) or a bigger target keeps more of each win. The
rates are in `trader-budget/size.py`; Groww can change them, and the contract note is the final word.

## The Time Machine

<p align="center"><img src=".github/assets/timemachine.svg" alt="The Time Machine: replayed paths from the entry to the target or the stop, and the counts: target first, stop first, neither" width="100%"></p>

Before you risk a rupee, it replays the rest of the day 10,000 times, each 5-minute bar drawn from
the stock's own bars at that time of day over its last 60 NSE sessions. Then it re-runs the same
rule on those 60 real days. It tells you how often the target came first, how often the stop came
first, and when the answer is close to a coin flip, it says so. That is the point: a good tool also
tells you which trades are not worth your money. The numbers in the picture are an example run.

## Backtest the rules before you trust them

The Time Machine tests one trade. `backtest.py` tests **the whole system**: every signal over many
past sessions, with your Rs 15,000, your limits and Groww's charges, one trade after another, and
it is honest about the result.

```bash
python3 trader-timemachine/backtest.py orb --compare --days 0      # intraday, the last ~60 sessions
python3 trader-timemachine/backtest.py swing --compare --years 2   # delivery, two years of daily bars
```

What it found on real Nifty 50 bars (run on 27 Dec 2026, Rs 15,000, Rs 500 max loss):

| rules | trades | won | before charges | charges | after charges |
| --- | --- | --- | --- | --- | --- |
| intraday breakout, as built (Sep to Dec 2026) | 180 | 31 % | -Rs 187 | Rs 2,662 | **-Rs 2,848** |
| intraday + daily trend + Nifty above its open | 101 | 31 % | -Rs 233 | Rs 1,655 | **-Rs 1,888** |
| delivery breakout, as built (Dec 2024 to Dec 2026) | 154 | 33 % | -Rs 2,840 | Rs 6,564 | **-Rs 9,404** |
| delivery breakout + daily trend + Rs 3,000 minimum | 126 | 41 % | -Rs 493 | Rs 5,740 | **-Rs 6,232** |

**None of these made money.** The intraday entries are close to break-even before charges, so at
Rs 15,000 the charges are what loses; the delivery breakouts lose before charges too, and the
charges (about Rs 43 a trade) make it worse. That is exactly why to backtest before trading: it tells you which rules
not to put money behind. Use it to test changes (a later entry, a wider target, fewer trades)
before they cost you anything. History, not a forecast.

## What do I hold, and how risky is it?

```bash
python3 trader-broker/holdings.py risk --add GOLDBEES:20 --add ITC.NS:15:290 --add SILVERBEES:10
```

A risk X-ray of your holdings, including ones bought outside this system: how much each one swings,
its share of the portfolio's risk, which ones move together (a silver ETF and a gold ETF are close
to one bet), a typical and a worst day in rupees, the loss if every stop is hit, and which
holdings have no stop at all.

## Long-term investing: SIPs and your mutual funds

Trading is the fast side. Most wealth is built on the slow side: SIPs held for years.
`/trader-investor` covers that, with real data and honest caveats.

```bash
# what a SIP would have become: shares, ETFs, the index or mutual funds, side by side
python3 trader-investor/invest.py sip NIFTYBEES.NS JUNIORBEES.NS GOLDBEES.NS --monthly 5000 --months 60
python3 trader-investor/invest.py funds "midcap" --direct --growth        # a fund's scheme code
python3 trader-investor/invest.py sip fund:CODE fund:CODE --monthly 5000 --months 36 --step-up 10

# a yearly review of what you hold, and where the next SIPs should go
python3 trader-investor/invest.py review --monthly 6000 \
  --add "Index Fund|index|60000|64000" --add "Tech Fund|thematic|30000|35000" --add "Infra Fund|sectoral|30000|30500"
```

- **SIP backtest:** invested, value now, the **XIRR** (your yearly return, counting when each SIP
  went in) and the worst dip on the way, with dividends reinvested and Groww's buy charges on
  shares. A 10-year Nifty 50 SIP (NIFTYBEES, Rs 5,000 a month, stepped up 10 % a year) made
  about 11 % a year to Dec 2026.
- **Review:** the mix (core, mid and small cap, themes and sectors, gold and silver, debt, direct
  stocks; multi-asset funds split into their parts), what is too concentrated, the tax if you sold
  now, and how to split your **next** SIPs toward a sensible mix **without selling anything**.
- Or share a screenshot of your mutual funds with Claude and ask "review my funds".

It never names a fund to buy or changes a SIP: you do that in the app. History, not a forecast.

## Your starter config

`trader-budget/config.india.example.json` starts small, by hand:

```json
{
  "market": "IN",
  "budget": 15000,
  "max_loss_per_trade_inr": 500,
  "max_daily_loss_inr": 1000,
  "max_position_pct": 75,
  "flat_by": "15:15",
  "broker": "groww",
  "paper": true
}
```

The money limits are in rupees: `max_loss_per_trade_inr`, `max_daily_loss_inr`, `max_order_inr` and
`min_order_inr` (the US names ending in `_usd` still work too). With this config a breakout on a
Rs 1,259 stock with a Rs 7.40 stop gets **8 shares** (the 75 % position cap binds first), so the
loss at the stop is about Rs 59, well under the Rs 500 limit. Two losing trades (Rs 1,000) end the
day.

<details>
<summary><b>US vs India: everything that changes</b></summary>

| | US (default) | India (`"market": "IN"`) |
| --- | --- | --- |
| symbols | `TSLA`, `BRK.B` | `RELIANCE.NS`, `BAJAJ-AUTO.NS`, `M&M.NS` (BSE: `500325.BO`), sent to Yahoo as they are |
| clock | New York, 9:30 to 4:00, daylight saving | IST (UTC+5:30), 9:15 to 3:30, no daylight saving |
| holidays | NYSE 2026 and 2027, early closes | NSE 2026 (circulars NSE/CMTR/71775 and 72260), no early closes |
| opening range | 9:30 to 9:45 | 9:15 to 9:30 |
| entries | 9:45 to 3:30 | 9:30 to 2:45 |
| flat by | 3:55 PM | 3:15 PM, before the brokers' MIS auto square-off |
| scan list | every US stock (Nasdaq Trader) | the Nifty 50, Bank Nifty, or your own file |
| money | dollars | rupees in Indian grouping (Rs 1,00,000) |
| broker | Alpaca (paper by default) | Groww, by hand: a daily trade sheet, nothing is sent (`"kite"` for Zerodha's MCP) |
| news | Yahoo + SEC 8-Ks | Yahoo (India region), Google News India, Economic Times; SEC skipped |
| earnings | SEC XBRL filings, US$ millions | Yahoo's quarterly series in Rs crore, April to March year, NSE / BSE links |
| big money | US Congress trades (STOCK Act) | NSE bulk and block deals, every trading day |

US stays the default, and every US test still passes.

</details>

<details>
<summary><b>Optional: Zerodha Kite connector (not needed for Groww)</b></summary>

Only if you use Zerodha and want Claude to place orders: set `"broker": "kite"`. Add Zerodha's official Kite MCP server (`https://mcp.kite.trade/mcp`) as a connector in Claude and
set its order tool to "Needs approval".

- **Kite has no paper account.** With `"paper": true` (the default) nothing is ever sent: the
  ticket tells you what to place yourself in the Kite app.
- With `"paper": false` the ticket shows the exact arguments for Kite's `orders` tool: the entry
  (MIS, market or limit), then an SL-M stop-loss once the entry fills. Kite has no OCO for intraday
  orders, so the take-profit is watched by `/trader-alerts`.
- Your yes, Claude's "Allow once" card and Kite's own approval form all come first.

</details>

<details>
<summary><b>The prompt that made this edition</b></summary>

```
Make this work for the Indian market. Keep .NS symbols as they are. Use Indian time, with the
market open at 9:15 and closing at 3:30. Use the NSE holiday list. Close every day trade by
3:15. Don't change anything else, and run the project's tests when you're done.
```

Beyond that prompt, this edition also fixes the reverse symbol mapping (Yahoo's `BAJAJ-AUTO.NS`
came back as `BAJAJ.AUTO.NS`), the clock's whole-hour offsets (IST is +5:30), the risk manager's
five-letter ticker limit, and an unencoded `&` in `M&M.NS` that silently dropped 10 of the 50
Nifty stocks from a live scan.

</details>

## Honest limits

> [!WARNING]
> **Most intraday traders lose money.** SEBI's July 2024 study found about 7 in 10 individual
> intraday traders in the equity cash segment made a net loss in FY2022-23. This pack shows you the
> odds; it does not change them. Run it on paper for a few weeks before real money.

- **Free, delayed data.** Yahoo's NSE bars can lag in a fast market. Not for scalping.
- **Results and deals data.** Quarterly results come from Yahoo's free series, which can miss a
  quarter or EPS; the tool flags old data and links the NSE / BSE filing. Bulk and block deals
  come from NSE's own files, posted after the trade. SEBI insider (PIT) disclosures are not read.
- **Stocks only.** No Nifty or Bank Nifty index trading, no futures, no options.
- **2026 holidays only.** NSE publishes each year's list in December; add 2027 to `NSE_HOLIDAYS`
  when it is out. Muhurat sessions are not modelled.
- **Index lists change** every March and September: check niftyindices.com and edit
  `trader-scanner/lists/`.
- **Taxes.** Intraday profit is taxed as speculative business income. Nothing here is tax advice.

## The original pack (US)

11 Claude skills for day trading: scan thousands of charts, track breaking news, time every entry and exit, and replay every outcome before you risk a dollar.

Free, MIT, no signup, no API key. The tools are plain Python that read free
public data: Yahoo Finance charts, Nasdaq Trader's symbol lists, SEC EDGAR
and the House Clerk.

One scans thousands of charts for setups. Another tracks breaking news on
every stock you watch. One watches a setup bar by bar and tells you the moment
to get in, and another sets your stop and your target before you do. And the
craziest one is the Time Machine: before you risk a dollar, it replays the
rest of the session 10,000 times from the stock's own recent bars, plus every
past day the same setup fired, and tells you the honest odds.

And no trade goes through until you say yes. Nothing in this pack can place
an order on its own. Paper trading is the default.

<details>
<summary><b>Install, the eleven skills, the Tesla example and every tool (US)</b></summary>

### Install

Paste this into Claude:

```
https://github.com/Jakeschincariol/day-trader-skill

install skill
```

Or as a plugin, in Claude Code:

```
/plugin marketplace add Jakeschincariol/day-trader-skill
/plugin install day-trader-skill@day-trader-skill
```

Claude Code namespaces plugin skills, so installed as a plugin they show up as
`/day-trader-skill:trader-scanner` and so on. Copy the folders instead if you want
plain `/trader-scanner`:

```bash
git clone https://github.com/Jakeschincariol/day-trader-skill.git
cp -r day-trader-skill/trader-* ~/.claude/skills/
```

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. No Claude Code at all? Paste any single `SKILL.md` at the
top of a chat and it runs as a mode. You lose the Python tools, but the method
works.

The tools need Python 3.8 or newer. Nothing to pip install. The SEC tools
(news filings, the analyst) ask you to identify yourself: put your name and
email in `trader/config.json` (`"sec_user_agent": "Your Name you@example.com"`)
or in the `SEC_USER_AGENT` environment variable.

### The eleven

| command | job | what it does |
| --- | --- | --- |
| `/trader-scanner` | Chart Scanner | Scans thousands of charts for setups: opening-range breakouts, flags, oversold bounces. |
| `/trader-news` | News Monitor | Tracks breaking news on every stock you watch and flags what moves it. |
| `/trader-entry` | Entry Timer | Watches a setup bar by bar and tells you the moment to get in. |
| `/trader-exit` | Exit Planner | Sets your stop and your target before you enter, so you know when to get out. |
| `/trader-timemachine` | Time Machine | Replays every possible outcome of a trade before you risk a dollar: 10,000 simulated sessions plus every past time the setup fired. |
| `/trader-risk` | Risk Manager | Checks every trade against your limits and stops anything over them. |
| `/trader-budget` | Budget Manager | Sizes every position to your budget and your max loss per trade. |
| `/trader-broker` | Order Executor | Sends approved orders to your broker, paper trading by default, never without your yes. |
| `/trader-alerts` | Price Alerts | Rings when a price, a stop or the opening bell hits. |
| `/trader-analyst` | Earnings Analyst | Reads earnings reports and sums up what changed. |
| `/trader-pelosi` | Pelosi Tracker | Reads Congress's stock-trade disclosures the minute they are filed. |

### How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
scanner -> news -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts: stop, target, flat by the close                                       (while it is open)
news / analyst / pelosi                                                        (on a schedule)
```

An example, the trade in the reel: Tesla, Monday October 19 2026, real data.

1. **`/trader-scanner`** at 10:15 AM ET: of the 231 charts in the reel's
   scan, 42 had closed above their 15-minute opening range. TSLA is one: range 354.47 to 362.18,
   the 10:10 candle closed at 364.18, 0.55 % over the top.
2. **`/trader-news`**: the morning's TSLA headlines, in New York time
   ("Tesla-SpaceX Merger Mania Strikes Wall Street Ahead of Earnings", 8:04,
   tagged earnings and deal). Tesla reports this week: a day trade is out
   before the close, so it is not exposed to the report.
3. **`/trader-entry`** watched TSLA bar by bar. At 10:12 it said waiting (the
   10:10 bar was still forming). At 10:15 it said triggered: the first
   5-minute close above the range, 364.18.
4. **`/trader-exit`** set the plan before the entry: stop at the range's
   midpoint, 358.32, so 5.86 a share at risk; target one times that risk,
   370.04; flat by 3:55 PM either way.
5. **`/trader-timemachine`** replayed the rest of the day 10,000 times, each
   5-minute candle drawn from TSLA's own candles at that time of day over the
   previous 59 sessions (seed 19, so anyone can repeat it): target first
   29.4 %, stop first 25.5 %, still open at the close 45.1 %. It also re-ran
   the same rule on those 59 real sessions: it fired 33 times, 13 hit the
   target, 15 the stop, 5 neither. Its verdict: close to a coin flip. That is
   the point of looking before you risk a dollar.
6. **`/trader-budget`** with a $5,000 account and a $50 max loss per trade:
   50 / 5.86 = 8 shares ($2,913.44). If the stop fills at 358.32, the loss is
   $46.88. It writes one bracket order: buy 8 TSLA, stop-loss 358.32,
   take-profit 370.04.
7. **`/trader-risk`** checks it against your limits: the max loss, the daily
   loss limit, trades per day, reward to risk, the entry window, position
   size and cash. PASS or BLOCK, with the reason.
8. **`/trader-broker`** shows you the ticket in plain words. You type yes for
   that exact order. Claude calls your brokerage connector (Alpaca's MCP
   server, paper account by default), and Claude's own "Allow once / Deny"
   card asks you one more time.
9. **`/trader-alerts`** rings on the stop, the target and at 3:55 PM to
   flatten whatever is still open.

### The tools

All standard-library Python. The data tools read public endpoints and are
polite about it.

```bash
python3 trader-scanner/scan.py universe                                # ~5,900 US stocks, Nasdaq Trader
python3 trader-scanner/scan.py daily                                   # pre-market setups, whole universe
python3 trader-scanner/scan.py orb --at 10:15                          # opening-range breakouts so far
python3 trader-news/news.py --tickers TSLA --hours 12                  # headlines, 8-Ks, today's move
python3 trader-entry/entry.py check TSLA --setup orb                   # waiting / triggered / expired
python3 trader-entry/entry.py watch TSLA --every 30                    # bar by bar until it triggers
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write     # -> trader/plan.json
python3 trader-timemachine/timemachine.py run --write                  # 10,000 replays + the history
python3 trader-budget/size.py --write                                  # -> trader/orders.json
python3 trader-risk/check.py                                           # PASS / BLOCK per order
python3 trader-broker/ticket.py show                                   # the tickets, READY or not
python3 trader-alerts/alerts.py add --from-plan                        # stop, target, flat by close
python3 trader-alerts/alerts.py check                                  # rings what hit, once
python3 trader-analyst/facts.py TSLA                                   # quarters, growth, EPS
python3 trader-pelosi/ptr.py index --member pelosi                     # her PTRs this year
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline, on fixtures cut from real data: TSLA's 5-minute bars
for the 60 days to October 19 2026, the 10:15 AM opening-range scan, Yahoo's
TSLA headlines that morning, the House Clerk's 2026 index, real PTR text and
real XBRL facts. They reproduce every number in the example above.

</details>

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It does not know your situation and it cannot see the future.
Most people who day trade lose money. You can lose money. Decide for
yourself, and talk to a licensed professional if you need advice.

**No trade goes through until you say yes.** Only `/trader-broker` can lead to
an order, and only after `/trader-risk` passes that exact order and you type
yes for it in the chat. Set your brokerage tool to "Needs approval" in Claude
(Customize, Connectors, tool permissions), never "Always allow", so Claude's
own "Allow once / Deny" card is a second check. No options, margin, short
selling or leverage unless you turn them on.

**Paper first.** `"paper": true` is the default in `config.example.json`, and
Alpaca's MCP server defaults to its paper account. Keys live in environment
variables, never in the chat.

**The Time Machine is a simulation, not a prediction.** It is built from the
stock's own last 60 days of 5-minute bars. The future can do things those 60
days never did: an earnings report, a halt, a headline. Treat its odds as a
reality check, never as a promise.

**A stop is a plan, not a guarantee.** In a fast market or across a gap, a
stop order can fill well past its price. The max loss shown is the loss at
the stop price.

**The data is free and unofficial.** Yahoo Finance's chart endpoint is not an
official API: it can lag, change or rate-limit you. The scanner and the entry
timer read 1-minute or 5-minute bars, not every tick. Check anything that
matters against your broker before you act on it.

**Day-trading rules.** FINRA removed the $25,000 pattern-day-trader minimum
on June 4, 2026 (Regulatory Notice 26-10), and brokers may phase the change
in until October 20, 2027, so yours may still apply the old rule. If it does,
set `"pdt_guard": true` and `/trader-risk` counts your day trades.

**Congress's trades are public, not inside information.** Members must disclose
trades over $1,000 within 45 days (the STOCK Act). The Pelosi skill reads those
public filings the minute they post.

**Taxes.** Day-trading gains are short-term gains, and frequent trading makes
wash sales likely. Nothing here is tax advice.

## Files

```
trader-scanner/     SKILL.md, scan.py, lists/nifty50.txt, lists/banknifty.txt
trader-news/        SKILL.md, news.py
trader-entry/       SKILL.md, entry.py
trader-exit/        SKILL.md, exit.py
trader-timemachine/ SKILL.md, timemachine.py, backtest.py (the whole system over past sessions)
trader-risk/        SKILL.md, check.py
trader-budget/      SKILL.md, size.py, config.example.json, config.india.example.json,
                    targets.example.json
trader-broker/      SKILL.md, ticket.py, dashboard.py, holdings.py (delivery trades, risk X-ray),
                    claude_desktop_config.example.json
trader-alerts/      SKILL.md, alerts.py, alerts.example.json
trader-analyst/     SKILL.md, facts.py, metrics.example.json
trader-pelosi/      SKILL.md, ptr.py, deals.py (India: NSE bulk and block deals)
trader-investor/    SKILL.md, invest.py (SIP backtests, the long-term review), investments.example.json
tests/              unittest suite + offline fixtures (test_india.py: the NSE edition)
.github/assets/     the animated SVGs and the dashboard picture on this page
```

MIT. Made by [Jake Schincariol](https://opusjake.ai). India edition (NSE hours, holidays, symbols,
rupees, the Groww trade sheet) by [mukundpai](https://github.com/mukundpai), adapted from his
MIT-licensed original.

## Disclaimer

**This project is for education and research only. It is not investment, trading, tax or legal
advice, and nothing in it is a recommendation to buy or sell any security.**

- The author is not a SEBI-registered investment adviser or research analyst. Scan results, setups,
  stops, targets, odds and example trades (including any stock named on this page or in a video)
  are the output of rules applied to past prices, not advice or predictions.
- **Trading involves substantial risk of loss.** Intraday trading can lose money quickly, and you
  can lose more than you planned: a stop-loss is an order, not a guarantee, and a gap or a fast
  market can fill past it. SEBI's own study found that about 7 in 10 individual intraday traders in
  the equity cash segment lost money. Past results, simulated or real, do not promise future
  results.
- Prices come from free, unofficial, delayed sources (Yahoo Finance and public NSE files) and can
  be late, missing or wrong. Brokerage, statutory charges, tick sizes, holidays and broker rules
  change; check them with your broker and the exchange. Your contract note is the final word.
- The tools never place an order. Every trade you place, and every rupee you risk, is your own
  decision and your own responsibility. Taxes on trading profits are yours to work out with a
  qualified professional.
- The software is provided "as is", without warranty of any kind, under the MIT licence. The
  authors and contributors are not liable for any loss arising from its use.

If you are not sure whether trading is right for you, speak to a SEBI-registered adviser first.
