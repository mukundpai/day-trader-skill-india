---
name: trader-investor
description: >-
  Long-term Investor (India). The slow side of the pack: money held for
  years, not days. Backtests a monthly SIP into any NSE stock, ETF, index or
  mutual fund (Yahoo daily bars with dividends reinvested, fund NAVs from
  api.mfapi.in or a NAV file), side by side, with the XIRR, the worst dip
  and Groww's buy charges on shares, including step-up SIPs. Reviews a
  long-term portfolio once a year: the mix (core, mid and small cap, themes
  and sectors, gold and silver, debt, direct stocks, with multi-asset funds
  split into their parts), what is too concentrated, the tax if sold now,
  and how to split the NEXT SIPs toward a sensible mix without selling.
  Use when the user says "what if I had done a SIP in", "compare these
  funds", "SIP calculator", "step-up SIP", "review my mutual funds", "is my
  portfolio balanced", "where should my next SIP go", "long-term investing",
  or shares a screenshot of their mutual funds.
argument-hint: "[sip ASSETS | review]"
---

# trader-investor

The other skills in this pack trade: minutes, hours, at most a couple of weeks. This one is for
the money that stays invested for years, usually as monthly SIPs into mutual funds. It does two
things, both with real data and both honest about what history can and cannot tell you:

1. **SIP backtest** (`sip`): what a monthly SIP into one or more things would have become.
2. **Portfolio review** (`review`): what the user holds, how it is mixed, what stands out, and
   where the next SIPs could go so the mix improves without selling.

It never buys, sells, starts or stops a SIP: the user does that in their app.

## What it reads and writes

| | |
| --- | --- |
| reads | Yahoo daily charts (stocks, ETFs, `^NSEI`), api.mfapi.in fund NAVs, or files: a NAV CSV (date, nav) or an mfapi JSON; `trader/investments.json` for the review |
| writes | nothing (prints, or `--json`) |
| example | `investments.example.json`: copy to `trader/investments.json` and put in the user's own numbers |

## The SIP backtest

```bash
python3 "${CLAUDE_SKILL_DIR}/invest.py" sip NIFTYBEES.NS JUNIORBEES.NS GOLDBEES.NS --monthly 5000 --months 60
python3 "${CLAUDE_SKILL_DIR}/invest.py" sip ^NSEI BSE.NS --total 150000 --months 24
python3 "${CLAUDE_SKILL_DIR}/invest.py" sip fund:120505 fund:118989 --monthly 5000 --months 36 --step-up 10
python3 "${CLAUDE_SKILL_DIR}/invest.py" funds "kotak midcap" --direct --growth     # find a fund's code
python3 "${CLAUDE_SKILL_DIR}/invest.py" sip nav:downloaded_navs.csv=My\ Fund --monthly 3000
```

- What to SIP into: `SYMBOL.NS` (shares or an ETF), `^NSEI` (the index, no dividends, no
  charges: a reference line), `fund:CODE` (an AMFI scheme code; `funds` finds it), or
  `nav:FILE[=NAME]` (a NAV file the user downloaded, when api.mfapi.in is out of reach).
- Each month buys on the first trading day on or after `--day` (1). Shares and ETFs buy whole
  units and pay Groww's delivery buy charges; the month's leftover cash waits. Funds buy
  fractional units with no charges (a Direct plan's cost is already in its NAV). Dividends Yahoo
  lists are reinvested.
- It prints, for each: invested, value now, gain, **XIRR** (the yearly return, counting when each
  SIP went in) and the **worst dip** (the lowest the SIP fell below the money put in).
- Under 3 years of SIP it says the period is too short to judge. Say so too, and never present
  the best past result as a pick: it is hindsight. No tax is counted.

## The portfolio review

```bash
python3 "${CLAUDE_SKILL_DIR}/invest.py" review                         # trader/investments.json
python3 "${CLAUDE_SKILL_DIR}/invest.py" review --monthly 6500 \
  --add "Example Mid Cap Fund|mid cap|40000|42000" --add "Example Tech Fund|thematic|25000|29000||2026-03-01"
```

- When the user shares a screenshot of their funds, read each fund's name, invested and current
  value from it, pick the category from the fund's name (Index, Flexi Cap, Mid Cap, Thematic,
  Sectoral such as Power & Infra, Multi Asset, Gold), and run `review --add` for each. Ask for the
  monthly SIP only if it matters to the answer; otherwise estimate from invested / months and say so.
- The mix puts each holding in one bucket: core (index, large, flexi, multi cap), mid and small,
  themes and sectors, gold and silver, debt, direct stocks. A multi-asset or hybrid fund is split
  by `equity_pct`, `debt_pct`, `gold_pct`, `silver_pct` from its factsheet, or a typical
  50 / 30 / 15 / 5 split that the report flags.
- It flags themes and sectors over 25 %, core under 40 %, one holding over 40 %, gold and silver
  over 20 %, direct stocks over 30 %.
- **The next SIPs**: given the monthly SIP total, it splits new money toward the targets
  (`targets` in the file; default core 50, mid and small 20, themes 10, gold and silver 10, debt
  10) over `--months` (12) without selling anything, and names a kind of fund for each, never a
  specific fund.
- **Before selling**: equity held under a year is taxed at 20 % on the gain, over a year at 12.5 %
  above Rs 1.25 lakh of gains in a financial year; most equity funds charge an exit load of about
  1 % within a year. It lists the holdings under a year with a gain and the tax if sold now.

## Rules

1. **Long term means years.** Judge a fund on 3 to 5 years against its category and benchmark,
   not on a few months. Say it when a user wants to move money to last year's winner: that is
   chasing returns, and the hot theme of one year is often the laggard of the next.
2. **Prefer moving future SIPs to selling.** A switch is a sale: tax and exit load.
3. **Never name a specific fund or stock to buy.** Name a kind (a Nifty 50 index fund, a flexi
   cap fund) and how to compare them (cost, 5-year record against the benchmark).
4. **Keep the user's real holdings out of any file in the repo.** Their numbers go in
   `trader/investments.json` or on the command line, never in an example or a commit.
5. **This is not trading.** Do not run the day-trading tools on mutual funds, and do not suggest
   moving SIP money into trades while no trading rule has a positive backtest after charges.

## Steps

1. A "what if" question: run `sip` with the assets and the user's amount and period. Include
   `^NSEI` or `NIFTYBEES.NS` as the line to beat. Report the table and the hindsight caveat.
2. A portfolio question or a screenshot: run `review`. Lead with the total and the gain, then
   what stands out, then the next-SIP split, then the tax note.
3. A fund-vs-fund question: find the codes with `funds`, run `sip` over 3 and 5 years, and say
   which beat the index and by how much, and that past results are no promise.
4. Point to a fee-only SEBI-registered investment adviser for a plan of their own.

## Example

A user with four funds (multi-asset, mid cap, a thematic and a sectoral fund) asks if they should
move money into the thematic fund, the one that is up the most. `review` shows themes and sectors
at about 40 % and core under 20 %; the next-SIP split puts
most new money into a core index or flexi cap fund and none into themes; the tax note shows the
thematic fund is under a year old, so selling anything to buy more is short-term. The answer:
keep the SIPs, add a core fund with new money, do not chase the recent winner.

## What it never does

- Buy, sell, switch, start or stop anything.
- Name a fund or a stock to buy, or promise a return.
- Count tax on the SIP backtest, or present hindsight as a forecast.

## Safety

- Education and tooling, not financial advice. Not a SEBI-registered investment adviser; for a
  plan of their own, point the user to a fee-only SEBI-registered investment adviser (RIA).
- Nothing in this skill places an order or changes a SIP: every action is the user's own, in
  their own app, and only after they say yes to it themselves.
- History is not a forecast: past returns do not promise future ones.
