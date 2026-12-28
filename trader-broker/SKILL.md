---
name: trader-broker
description: >-
  Order Executor. Sends approved orders to your broker, paper trading by
  default, never without your yes. Shows each order as a plain ticket (a
  bracket shows its stop-loss, take-profit and the max loss at the stop)
  plus the exact JSON for Alpaca's place_stock_order, records your yes word
  for word, then Claude's own Allow once / Deny card asks again. Builds the
  sell ticket that closes a day trade by your flat-by time, records fills,
  and logs each trade's max loss so trader-risk can hold the daily limit.
  Covers setting up Alpaca's official MCP server in Claude Desktop (paper by
  default, keys in env vars, never in chat), the Interactive Brokers
  connector, and setting order tools to "Needs approval". Use when the user
  says "place the order", "buy it", "execute", "send it to my broker",
  "close my position", "flatten", "get me out", "connect Alpaca", "set up
  paper trading", or after /trader-risk passes. In India mode it also keeps
  delivery holdings: "what am I holding", "check my holdings", "I sold
  HINDPETRO", "record my delivery buy", and X-rays their risk: "how risky
  is my portfolio", "X-ray my holdings" (holdings.py).
argument-hint: "[order number]"
---

# trader-broker

The Order Executor is the only skill in this pack that can lead to a real
order, so it is the strictest. An order reaches the market only after three
separate gates, every time, for every order:

1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat.
3. **The user clicked Allow once** on Claude's own permission card, which
   appears because the order tool is set to "Needs approval".

Two yeses from the user, one PASS from the rules. No yes, no order.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                     # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --status placed --broker-id ID --filled-qty 8 --filled-price 364.20
python3 "${CLAUDE_SKILL_DIR}/ticket.py" fill --symbol TSLA --side sell --qty 8 --price 370.04
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol TSLA --qty 8
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`ticket.py` never talks to a broker. It renders tickets, checks that a reply
is a real yes for that order, builds the flatten ticket, and keeps the log in
`trader/state/broker.json`. `--now "2026-10-19 10:15"` pins the clock (New York time).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget writes it; `flatten` replaces it) |
| `trader/state/risk.json` | trader-risk's verdicts; only a PASS from today is READY |
| `trader/state/broker.json` | every yes, no, placed, failed and filled, with each entry's max loss |
| `trader/portfolio.json` | cash and shares, updated by `fill` and by `result --filled-qty` |
| `trader/plan.json` | the flat-by time for `flatten` |

## Setup A: Alpaca (official MCP server, Claude Desktop)

Alpaca's own server is github.com/alpacahq/alpaca-mcp-server (MIT). It runs on
the user's computer inside Claude Desktop. It is not in Claude's connector
directory. It trades on a **paper** account unless told otherwise. Checked
against its source on 2026-10-20 (version 2.4.0).

1. The user makes an Alpaca account and creates **paper trading** API keys in
   the Alpaca dashboard. Paper keys are separate from live keys.
2. The user installs `uv` (it provides `uvx`), from docs.astral.sh/uv.
3. In Claude Desktop: Settings > Developer > Edit Config. That opens
   `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
   Windows: `%APPDATA%\Claude\`). The user adds this block (also in
   `claude_desktop_config.example.json` here) and types their own keys into the file:

```json
{
  "mcpServers": {
    "alpaca": {
      "command": "uvx",
      "args": ["alpaca-mcp-server"],
      "env": {
        "ALPACA_API_KEY": "paste your paper key here, in this file only",
        "ALPACA_SECRET_KEY": "paste your paper secret here, in this file only",
        "ALPACA_PAPER_TRADE": "true",
        "ALPACA_TOOLSETS": "account,trading,stock-data"
      }
    }
  }
}
```

   The `env` block hands the keys to the server as environment variables.
   **Keys never go in the chat.** Never ask for them, never read this file
   back into the conversation, and if the user pastes a key anyway, tell them
   to delete that message and make new keys in the Alpaca dashboard.
   `ALPACA_PAPER_TRADE` is already true by default; writing it makes it
   visible. `ALPACA_TOOLSETS` is optional and hides the tools they do not need.
4. Restart Claude Desktop.
5. **Set the tool permissions.** Customize > Connectors (Settings > Connectors
   in older versions), open alpaca, and for each tool pick Always allow, Needs
   approval or Blocked:
   - `place_stock_order`: **Needs approval**. Never Always allow.
   - every other tool that places, changes, cancels or closes anything
     (`cancel_order_by_id`, `replace_order_by_id`, `close_position`,
     `update_account_config`): Needs approval.
   - `place_option_order`, `place_crypto_order`, `close_all_positions`,
     `cancel_all_orders`, `exercise_options_position`,
     `do_not_exercise_options_position`: **Blocked** unless the user has a
     reason and says so.
   - read-only tools (`get_account_info`, `get_all_positions`, `get_open_position`,
     `get_orders`, `get_clock`, `get_stock_snapshot`, `get_stock_latest_quote`):
     Always allow is fine.
6. Check it: ask Claude for the Alpaca account info (read only) and confirm
   in the Alpaca dashboard that it is the paper account.

In Claude Code instead of Claude Desktop, keep the order tool on ask in
`.claude/settings.json`: `"permissions": {"ask": ["mcp__alpaca__place_stock_order"]}`,
and never put an order tool in `allow`.

**Bracket orders on Alpaca.** `place_stock_order` takes
`take_profit_limit_price` and `stop_loss_stop_price` (and an optional
`stop_loss_limit_price`). When either is there, the server sets
`order_class` to "bracket" by itself; trader-budget writes it anyway so the
ticket shows it. A bracket is whole shares only, with `time_in_force` day or
gtc. After the entry fills, the stop-loss and the take-profit wait at the
broker as two orders that cancel each other. They are day orders too, so they
end at the close: one more reason to be flat by then.

## Setup B: Interactive Brokers (connector in Claude's directory)

Interactive Brokers publishes a verified connector: claude.ai/directory/interactive-brokers
(connector URL `https://api.ibkr.com/v1/api/mcp`). Add it from Customize >
Connectors > Browse connectors and sign in to IBKR there, not in the chat.
Its listing says Claude can draft trade instructions that are sent to the
user's IBKR account for their review and approval, and that Claude never
submits orders directly to the market. So with IBKR the final yes happens in
IBKR as well. Set `"broker": "ibkr"` in `trader/config.json`. Set its tools
that draft orders to Needs approval too.

## Steps: the entry

1. `ticket.py show`. Only READY tickets go to the user. A ticket that is NOT
   READY or BLOCKED goes back to `/trader-risk`.
2. Show ONE ticket and ask: "Place this order? Reply yes or no." One order
   per question. Never offer "yes to all".
3. Run `ticket.py approve --index N --reply "<the user's reply, word for word>"`.
   If it prints "Not recorded", the reply was not an explicit yes for this
   order (for example "sure", "yes to all", or a yes that names a different
   stock or amount). Ask again. Never turn a reply into a yes yourself.
4. Only after "Recorded your yes", call `place_stock_order` with exactly the
   JSON the ticket printed. Claude's card appears: Allow once or Deny.
5. Record what happened: `ticket.py result --index N --status placed
   --broker-id <id> --filled-qty Q --filled-price P` (the fill from the
   response or `get_open_position`), or `--status denied`, or `--status failed`
   with `--note`. A failed order is not retried without a new check and a new yes.
   The log keeps the entry's max loss for trader-risk's daily limit.

## Steps: while it is open, and out by the close

- trader-alerts watches the stop, the target and the flat-by time
  (`alerts.py add --from-plan`). The bracket's own orders do the stopping.
- When the stop-loss or the take-profit fills, record it:
  `ticket.py fill --symbol TSLA --side sell --qty 8 --price 358.32`.
- By `flat_by` (15:55 New York), anything still open gets closed:
  1. Ask Alpaca how many shares are held: `get_open_position` (read only).
  2. `ticket.py flatten --symbol TSLA --qty 8` writes a market sell for those
     shares to `trader/orders.json`.
  3. `/trader-risk`. A sell that only closes what the user holds is never
     blocked by the daily limits or the entry window.
  4. `ticket.py show`, then the user's yes for that one order, as above.
  5. The bracket's stop-loss and take-profit still hold those shares, so
     Alpaca rejects a new sell until they are canceled: `get_orders` (status
     open, nested true) shows them; `cancel_order_by_id` each one (Needs
     approval). Then `place_stock_order` with the ticket, then `result`.

## Example: the reel

```
ORDER 1 of 1, PAPER account, Alpaca
  BUY 8 TSLA, market, good for today
  stop-loss 358.32
  take-profit 370.04
  max loss about $46.88 if the stop fills at 358.32 (it can fill worse in a fast market)
  why: opening-range breakout on TSLA: 8 shares, bound by your $50 max loss per trade (8 x 5.86 = $46.88 at the stop)
  READY: trader-risk PASS, waiting for your yes
  Claude will call place_stock_order with exactly:
    {"symbol": "TSLA", "side": "buy", "qty": "8", "type": "market", "time_in_force": "day",
     "order_class": "bracket", "take_profit_limit_price": "370.04", "stop_loss_stop_price": "358.32"}
```

The user replies "yes". Claude records it, calls `place_stock_order`, and the
card reads "Claude wants to use Place stock order" with that JSON and two
buttons: Allow once, Deny. Allow once sends it to the paper account. The
`why` and the plan stay in the file; they are never sent.

## What it never does

- Never places an order without all three gates, and never two orders on one yes.
- Never places orders from a scheduled or background task: nobody is there to say yes.
- Never asks for, reads, stores or repeats API keys or passwords.
- Never switches `ALPACA_PAPER_TRADE` or `"paper"` to live. The user does that themselves.
- Never calls `close_all_positions`, `cancel_all_orders`, option or crypto order tools on its own.
- Never promises a fill price: a market order and a stop fill at whatever the market gives.

## India (NSE): Groww, by hand

In India mode the default broker is `"groww"`: **by hand, nothing is ever sent**. The user
places every trade themselves in the Groww app; this skill gives them the plan, sized to their
capital and limits, and logs what they did. Never connect to Groww, never call an order tool for
it, and never suggest automating it: the user has chosen to trade by hand. (`"broker": "manual"`
works the same for any other app.)

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" sheet          # the day's trade sheet
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show           # one ticket per trade, in plain words
```

- **The daily trade sheet** (`sheet`): the capital block (budget, max loss a trade, max loss
  today, trades allowed, what is already at risk today and what is left), then each trade:
  entry, stop-loss, target, capital used and its share of the budget, rupees at risk at the
  stop against the per-trade limit, rupees at the target and the reward:risk, the risk check's
  PASS or BLOCK, and **SKIP IT** with the reason for a blocked one. Show it as it is.
- **The dashboard** (`dashboard.py`): when the user asks to see their day, "open my
  dashboard", "show the dashboard", or wants it visual, start it from their trading folder and
  give them the link:

  ```bash
  python3 "${CLAUDE_SKILL_DIR}/dashboard.py" serve --open    # http://127.0.0.1:8765, live
  python3 "${CLAUDE_SKILL_DIR}/dashboard.py" build           # a snapshot: trader/dashboard.html
  ```

  It shows the NSE clock and the current phase, the eight steps (from the files in `trader/`
  dated today), each trade on a stop / entry / target ladder with the live price, rupees at risk
  and reward, the risk check, the Time Machine's odds, the capital and daily-limit meters, the
  watchlist, alerts and today's log. It only reads, listens on 127.0.0.1 only, and refreshes
  every 15 seconds. Run `serve` in the background so the chat stays free.
- **How to place it** (from `show`): an intraday order in the Groww app (market or the limit
  price), then the stop-loss and target once it fills. If the app offers a stop-loss and target
  on the intraday order, use them; otherwise the user places the stop-loss sell and
  `/trader-alerts` watches the target.
- **A yes only logs it.** When the user says they took a trade, record it (`approve`, then
  `result --status placed`, then `fill` with their price), so the sheet's "taken today" and the
  risk manager's daily limits stay true.
- Intraday positions are squared off by the broker near the close; the plan is flat by 15:15.

### Delivery trades (held for days)

A plan from `exit.py swing` carries `"product": "delivery"`. For those, `show` and `sheet` say
**Delivery** (not intraday) and **DELIVERY, hold to DATE**, and the steps are: buy in the app as a
Delivery order, then a **GTT** stop-loss (and a GTT target) that lasts for days, because a plain
stop-loss order ends at the close. Groww may ask the user to authorise the sell with CDSL TPIN.
Delivery trades do not count toward the day's intraday trades or loss limit; the sheet lists them
in their own **Delivery holdings** block.

```bash
python3 "${CLAUDE_SKILL_DIR}/holdings.py" add HINDPETRO.NS --price 391.50   # after the buy fills
python3 "${CLAUDE_SKILL_DIR}/holdings.py" check                             # once a day, after 3:30 PM
python3 "${CLAUDE_SKILL_DIR}/holdings.py" move HINDPETRO.NS --stop 395.20   # they moved the GTT stop
python3 "${CLAUDE_SKILL_DIR}/holdings.py" close HINDPETRO.NS --price 410.80 # they sold
python3 "${CLAUDE_SKILL_DIR}/holdings.py" list
```

- `add` takes the stop, the target, the sell-by day and the shares from `trader/plan.json` and
  `trader/orders.json`; `--price` is the user's fill.
- `check` reads each holding's daily bars and says one of: **STOP HIT** or **TARGET HIT** (on
  which day; record the sale), **SELL TODAY** (the sell-by day came and neither hit), **MOVE THE
  STOP** (breakeven at 1R, then trailing, on daily closes: modify the GTT, then `move`), or
  **HOLD**, with the profit or loss so far after Groww's delivery charges. Read the action out
  as it is; the user changes the GTT or sells in the app themselves.
- `close` records the sale: days held, the result before and after charges, and R.
- The dashboard shows a **Delivery holdings** panel with the same actions.

### Risk X-ray of what they hold

```bash
python3 "${CLAUDE_SKILL_DIR}/holdings.py" risk
python3 "${CLAUDE_SKILL_DIR}/holdings.py" risk --add GOLDBEES:20 --add ITC.NS:15:290 --add SILVERBEES:10
```

For the open holdings (plus any bought outside this system, `--add SYMBOL:QTY[:STOP]`), on the
last 6 months of daily closes: each holding's value, weight, how much it swings in a year, and
its **share of the portfolio's risk** (weight x covariance with the portfolio / the portfolio's
variance; the shares add up to 100 %), the pairs that **move together** (correlation 0.6 or
more: closer to one bigger bet than two), a typical day and the worst day in rupees at today's
sizes, the loss if every stop is hit, and which holdings **have no stop**. Use it when the user
asks "how risky is my portfolio", "what am I exposed to", "X-ray my holdings", or shares a
screenshot of their holdings. Read it out plainly; a holding with no stop has no limit on its
loss.

Zerodha users who do want Claude to place orders can set `"broker": "kite"` (Zerodha's official
Kite MCP server, https://mcp.kite.trade/mcp): with `"paper": true` nothing is sent; with
`"paper": false` the ticket shows the exact arguments for Kite's `orders` tool (an MIS entry, then
an SL-M stop once it fills; Kite has no OCO for intraday orders). Your yes, Claude's Allow once
card and Kite's own approval form all come first.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
