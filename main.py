"""
Autonomous AI Paper Trading Bot — v2
=====================================
Runs TWICE daily via GitHub Actions (market open + before close).

Pipeline:
  1. Load memory   (memory.json: past trades, realized P/L, Claude's own strategy notes)
  2. Gather data   (Alpaca portfolio, Alpaca News API, Congressional + insider trades,
                    Google News RSS, market snapshot SPY/QQQ/IWM/VIX-proxy)
  3. Ask Claude    (Anthropic API) for trade decisions in strict JSON,
                    with the full strategy charter, memory and session context
  4. Validate      (long-only, no margin, per-trade cap, concentration cap)
  5. Execute       (Alpaca PAPER trading, market orders, whole shares)
  6. Update memory (trade log, realized P/L on sells, Claude's strategy note)
  7. Log           (Google Sheets via service account)

DISCLAIMER: Educational project. Paper trading only. Not financial advice.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests
from anthropic import Anthropic

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import StockLatestTradeRequest, NewsRequest

# ---------------------------------------------------------------------------
# Configuration (all secrets come from environment variables / GitHub Secrets)
# ---------------------------------------------------------------------------
ALPACA_API_KEY = os.environ["ALPACA_API_KEY"]
ALPACA_SECRET_KEY = os.environ["ALPACA_SECRET_KEY"]
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
QUIVER_API_KEY = os.environ.get("QUIVER_API_KEY", "")          # optional
GOOGLE_SERVICE_ACCOUNT_JSON = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
GOOGLE_SHEET_NAME = os.environ.get("GOOGLE_SHEET_NAME", "Trading Bot Log")

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-5")

# --- Strategy knobs (aggressive-but-diversified profile) -------------------
MAX_TRADES_PER_SESSION = 4
MAX_ALLOCATION_PCT = 20.0      # per single BUY, % of total portfolio value
MAX_POSITION_PCT = 30.0        # concentration cap: one ticker may never exceed
                               # this % of portfolio value AFTER the buy
TARGET_MIN_HOLDINGS = 5        # soft target, enforced via the prompt
MEMORY_FILE = Path("memory.json")
MEMORY_MAX_TRADES = 40         # rolling window of past trades shown to Claude
MEMORY_MAX_NOTES = 12          # rolling window of Claude's own strategy notes

NEWS_SEARCH_TERMS = [
    "stock market today", "Federal Reserve interest rates", "earnings report",
    "FDA approval", "SEC investigation", "merger acquisition",
    "semiconductor AI chips", "oil prices energy",
]
NEWS_HEADLINES_PER_TERM = 6
ALPACA_NEWS_LIMIT = 25

# paper=True is the safety switch: this client can ONLY talk to the paper account
trading_client = TradingClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, paper=True)
data_client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
news_client = NewsClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)


# ---------------------------------------------------------------------------
# 0. SESSION DETECTION — open run vs. close run
# ---------------------------------------------------------------------------
def detect_session() -> str:
    """
    'open'  = the morning run right after the bell (entry-focused)
    'close' = the afternoon run before the bell (manage/exit-focused)
    Inferred from time since today's market open, so DST never breaks it.
    """
    forced = os.environ.get("SESSION", "").lower()
    if forced in ("open", "close"):
        return forced
    # Simple robust rule: before 17:00 UTC -> open session, else close session.
    # (17:00 UTC = 12/1 PM ET, safely between the two scheduled runs.)
    return "open" if datetime.now(timezone.utc).hour < 17 else "close"


# ---------------------------------------------------------------------------
# 1. MEMORY — the bot's persistent brain between runs
# ---------------------------------------------------------------------------
def load_memory() -> dict:
    if MEMORY_FILE.exists():
        try:
            return json.loads(MEMORY_FILE.read_text())
        except Exception as e:
            print(f"[warn] Corrupt memory.json, starting fresh: {e}")
    return {"trade_log": [], "realized_pl": [], "strategy_notes": []}


def save_memory(memory: dict):
    memory["trade_log"] = memory["trade_log"][-MEMORY_MAX_TRADES:]
    memory["realized_pl"] = memory["realized_pl"][-MEMORY_MAX_TRADES:]
    memory["strategy_notes"] = memory["strategy_notes"][-MEMORY_MAX_NOTES:]
    memory["last_updated"] = datetime.now(timezone.utc).isoformat()
    MEMORY_FILE.write_text(json.dumps(memory, indent=2))
    print(f"[ok] Memory saved ({len(memory['trade_log'])} trades, "
          f"{len(memory['strategy_notes'])} notes).")


# ---------------------------------------------------------------------------
# 2. DATA PIPELINE
# ---------------------------------------------------------------------------
def get_portfolio_state() -> dict:
    """Cash balance + current holdings with live P/L from Alpaca."""
    account = trading_client.get_account()
    positions = trading_client.get_all_positions()
    holdings = [
        {
            "ticker": p.symbol,
            "quantity": float(p.qty),
            "current_value": round(float(p.market_value), 2),
            "avg_entry_price": round(float(p.avg_entry_price), 2),
            "unrealized_pl": round(float(p.unrealized_pl), 2),
            "unrealized_pl_pct": round(float(p.unrealized_plpc) * 100, 2),
        }
        for p in positions
    ]
    return {
        "cash": round(float(account.cash), 2),
        "portfolio_value": round(float(account.portfolio_value), 2),
        "holdings": holdings,
    }


def get_political_trades() -> list:
    """Latest Congressional stock trades via Quiver Quantitative (optional)."""
    if not QUIVER_API_KEY:
        return []
    try:
        resp = requests.get(
            "https://api.quiverquant.com/beta/live/congresstrading",
            headers={"Authorization": f"Bearer {QUIVER_API_KEY}"},
            timeout=30,
        )
        resp.raise_for_status()
        trades = resp.json()[:25]
        return [
            {
                "politician": t.get("Representative", "Unknown"),
                "ticker": t.get("Ticker", ""),
                "transaction": t.get("Transaction", ""),
                "amount_range": t.get("Range", ""),
                "date": t.get("TransactionDate", ""),
            }
            for t in trades
        ]
    except Exception as e:
        print(f"[warn] Could not fetch political trades: {e}")
        return []


def get_insider_trades() -> list:
    """Corporate insider buys/sells via Quiver Quantitative (optional)."""
    if not QUIVER_API_KEY:
        return []
    try:
        resp = requests.get(
            "https://api.quiverquant.com/beta/live/insiders",
            headers={"Authorization": f"Bearer {QUIVER_API_KEY}"},
            timeout=30,
        )
        resp.raise_for_status()
        rows = resp.json()[:20]
        return [
            {
                "ticker": r.get("Ticker", ""),
                "name": r.get("Name", ""),
                "transaction": r.get("TransactionCode", ""),
                "shares": r.get("Shares", ""),
                "date": r.get("Date", ""),
            }
            for r in rows
        ]
    except Exception as e:
        print(f"[warn] Could not fetch insider trades: {e}")
        return []


def get_alpaca_news(holdings: list) -> list:
    """
    Professional market-news wire (Benzinga via Alpaca News API).
    Pulls general market news PLUS news for every ticker we currently hold,
    so the close session can react to intraday developments in our positions.
    """
    headlines = []
    try:
        symbols = ",".join(h["ticker"] for h in holdings) or None
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        req = NewsRequest(start=since, limit=ALPACA_NEWS_LIMIT, symbols=symbols)
        news = news_client.get_news(req)
        for item in news.data.get("news", []):
            headlines.append({
                "headline": item.headline,
                "symbols": list(item.symbols)[:5],
                "time": item.created_at.strftime("%Y-%m-%d %H:%M UTC"),
            })
    except Exception as e:
        print(f"[warn] Alpaca news fetch failed: {e}")
    return headlines


def get_news_headlines() -> dict:
    """Broad-topic headlines (last 24h) from Google News RSS."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    all_news = {}
    for term in NEWS_SEARCH_TERMS:
        url = (
            "https://news.google.com/rss/search?"
            f"q={requests.utils.quote(term)}&hl=en-US&gl=US&ceid=US:en"
        )
        headlines = []
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries:
                published = None
                if getattr(entry, "published_parsed", None):
                    published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
                if published is None or published >= cutoff:
                    headlines.append(entry.title)
                if len(headlines) >= NEWS_HEADLINES_PER_TERM:
                    break
        except Exception as e:
            print(f"[warn] News fetch failed for '{term}': {e}")
        all_news[term] = headlines
    return all_news


def get_market_snapshot() -> dict:
    """Latest prices for broad-market + volatility/sector barometers."""
    snapshot = {}
    try:
        symbols = ["SPY", "QQQ", "IWM", "VIXY", "XLE", "XLF", "XLK", "XLV"]
        req = StockLatestTradeRequest(symbol_or_symbols=symbols)
        trades = data_client.get_stock_latest_trade(req)
        for symbol, trade in trades.items():
            snapshot[symbol] = round(float(trade.price), 2)
    except Exception as e:
        print(f"[warn] Market data fetch failed: {e}")
    return snapshot


# ---------------------------------------------------------------------------
# 3. THE AI BRAIN — now with a strategy charter + memory
# ---------------------------------------------------------------------------
STRATEGY_CHARTER = f"""=== STRATEGY CHARTER (your standing mandate) ===
Profile: AGGRESSIVE GROWTH, PROFIT-FOCUSED, but DIVERSIFIED.
1. Objective: maximize total portfolio return. Cash earning nothing is a cost;
   stay substantially invested unless the data clearly argues for defense.
2. Diversification: aim for at least {TARGET_MIN_HOLDINGS} positions across at
   least 3 different sectors. Never let one theme dominate the whole book.
3. Conviction sizing: your best idea can take up to {MAX_ALLOCATION_PCT:.0f}%
   of the portfolio in a single buy; weaker ideas should get 5-10%.
4. Ride winners, cut losers: positions down more than ~8% with a broken thesis
   should be cut; positions up strongly with an intact thesis can be held or added to.
5. A trade is only made when data supports it: news + political/insider flow +
   your own past-trade track record. Never trade on a single headline alone.
6. Learn from memory: if your past reasoning on a ticker was wrong, say so in
   your strategy note and adapt. Do not repeat documented mistakes."""

SESSION_BRIEFS = {
    "open": """=== SESSION: MARKET OPEN ===
This is the morning run. Focus: NEW OPPORTUNITIES.
- Digest overnight/pre-market news and political & insider flow.
- Open or add to positions where the risk/reward is attractive.
- You may also exit a position on decisive overnight news.""",
    "close": """=== SESSION: BEFORE MARKET CLOSE ===
This is the afternoon run. Focus: MANAGE THE BOOK.
- Review today's intraday news on your holdings.
- Take profits on extended winners, cut losers with broken theses.
- Only open a NEW position if intraday news created a clearly mispriced setup.""",
}


def ask_claude(context: dict, memory: dict, session: str) -> dict:
    """Send the session payload to Claude and parse its JSON decision."""
    client = Anthropic(api_key=ANTHROPIC_API_KEY)

    recent_trades = memory["trade_log"][-MEMORY_MAX_TRADES:]
    realized = memory["realized_pl"][-15:]
    notes = memory["strategy_notes"][-MEMORY_MAX_NOTES:]

    prompt = f"""You are an elite quantitative hedge fund manager running an aggressive but diversified long-only book. You rely on alternative data, political & insider trades, news flow, and — critically — your own documented track record.

Today's date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}

{STRATEGY_CHARTER}

{SESSION_BRIEFS[session]}

=== YOUR MEMORY: RECENT TRADES (your own past decisions) ===
{json.dumps(recent_trades, indent=2) if recent_trades else "No prior trades recorded."}

=== YOUR MEMORY: REALIZED P/L ON CLOSED TRADES ===
{json.dumps(realized, indent=2) if realized else "No closed trades yet."}

=== YOUR MEMORY: YOUR OWN STRATEGY NOTES FROM PAST SESSIONS ===
{json.dumps(notes, indent=2) if notes else "No notes yet — you are starting fresh."}

=== CURRENT PORTFOLIO ===
{json.dumps(context['portfolio'], indent=2)}

=== RECENT CONGRESSIONAL TRADES ===
{json.dumps(context['political_trades'], indent=2) if context['political_trades'] else "No data available today."}

=== RECENT CORPORATE INSIDER TRADES ===
{json.dumps(context['insider_trades'], indent=2) if context['insider_trades'] else "No data available today."}

=== MARKET NEWS WIRE (Alpaca/Benzinga, incl. your holdings) ===
{json.dumps(context['alpaca_news'], indent=2) if context['alpaca_news'] else "No wire news available."}

=== BROAD NEWS HEADLINES (LAST 24H) ===
{json.dumps(context['news'], indent=2)}

=== MARKET SNAPSHOT (indices, small caps, volatility proxy, sector ETFs) ===
{json.dumps(context['market'], indent=2)}

=== YOUR TASK ===
Decide on up to {MAX_TRADES_PER_SESSION} trades for this session. Holding (empty trades list) is allowed but must be justified in your strategy note — idle cash needs a reason.

HARD RULES (violations will be rejected by the execution engine):
- Long only. "SELL" may only close existing holdings, never open shorts.
- For BUY: "allocation_percentage" = % of total portfolio value to invest (max {MAX_ALLOCATION_PCT:.0f}).
- No single ticker may exceed {MAX_POSITION_PCT:.0f}% of portfolio value after a buy.
- For SELL: "allocation_percentage" = % of the existing position to sell (1-100).
- Only liquid US-listed stocks/ETFs.

Output your decision STRICTLY as JSON, with no other text, no markdown fences:
{{
  "trades": [
    {{
      "action": "BUY",
      "ticker": "TSLA",
      "allocation_percentage": 10,
      "reasoning": "One sentence citing the specific data that justifies this."
    }}
  ],
  "strategy_note": "2-3 sentences: what you learned this session, how your book is positioned, and what the next session should watch for."
}}"""

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text.strip()

    if raw.startswith("```"):
        raw = raw.split("```")[1]
        raw = raw[4:] if raw.startswith("json") else raw
    raw = raw.strip()

    decision = json.loads(raw)
    if "trades" not in decision or not isinstance(decision["trades"], list):
        raise ValueError("Claude's response is missing a valid 'trades' list.")
    return decision


# ---------------------------------------------------------------------------
# 4 + 5. VALIDATION & EXECUTION
# ---------------------------------------------------------------------------
def get_latest_price(ticker: str) -> float | None:
    try:
        req = StockLatestTradeRequest(symbol_or_symbols=ticker)
        trade = data_client.get_stock_latest_trade(req)[ticker]
        return float(trade.price)
    except Exception:
        return None


def execute_trades(decision: dict, portfolio: dict, session: str) -> list:
    """Validate every trade against the hard risk rules, then place orders."""
    executed = []
    portfolio_value = portfolio["portfolio_value"]
    available_cash = portfolio["cash"]
    held = {h["ticker"]: h for h in portfolio["holdings"]}

    for trade in decision["trades"][:MAX_TRADES_PER_SESSION]:
        action = str(trade.get("action", "")).upper()
        ticker = str(trade.get("ticker", "")).upper().strip()
        reasoning = str(trade.get("reasoning", ""))[:500]
        try:
            alloc = float(trade.get("allocation_percentage", 0))
        except (TypeError, ValueError):
            alloc = 0

        if action not in ("BUY", "SELL") or not ticker or alloc <= 0:
            print(f"[skip] Invalid trade object: {trade}")
            continue

        price = get_latest_price(ticker)
        if price is None or price <= 0:
            print(f"[skip] {ticker}: could not validate ticker / fetch price.")
            continue

        realized_pl_pct = None

        if action == "BUY":
            alloc = min(alloc, MAX_ALLOCATION_PCT)             # per-trade cap
            budget = min(portfolio_value * alloc / 100.0,
                         available_cash)                        # never exceed cash
            # Concentration cap: existing position + new buy <= MAX_POSITION_PCT
            existing_value = held.get(ticker, {}).get("current_value", 0.0)
            room = portfolio_value * MAX_POSITION_PCT / 100.0 - existing_value
            if room <= 0:
                print(f"[skip] BUY {ticker}: already at concentration cap.")
                continue
            budget = min(budget, room)
            qty = int(budget // price)
            if qty < 1:
                print(f"[skip] BUY {ticker}: budget ${budget:.2f} buys 0 shares at ${price:.2f}.")
                continue
            available_cash -= qty * price

        else:  # SELL — long only: can only sell what we hold
            position = held.get(ticker)
            if not position:
                print(f"[skip] SELL {ticker}: not in portfolio (shorting forbidden).")
                continue
            alloc = min(alloc, 100.0)
            qty = int(position["quantity"] * alloc / 100.0)
            if alloc >= 99.5:
                qty = int(position["quantity"])
            qty = min(qty, int(position["quantity"]))
            if qty < 1:
                print(f"[skip] SELL {ticker}: computed quantity is 0.")
                continue
            entry = position.get("avg_entry_price") or 0
            if entry > 0:
                realized_pl_pct = round((price - entry) / entry * 100, 2)

        try:
            order = MarketOrderRequest(
                symbol=ticker,
                qty=qty,
                side=OrderSide.BUY if action == "BUY" else OrderSide.SELL,
                time_in_force=TimeInForce.DAY,
            )
            trading_client.submit_order(order)
            print(f"[ok] {action} {qty} x {ticker} @ ~${price:.2f}")
            executed.append({
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "session": session,
                "ticker": ticker,
                "action": action,
                "quantity": qty,
                "est_price": round(price, 2),
                "total_value": round(qty * price, 2),
                "reasoning": reasoning,
                "realized_pl_pct": realized_pl_pct,
            })
        except Exception as e:
            print(f"[error] Order failed for {action} {ticker}: {e}")

    return executed


# ---------------------------------------------------------------------------
# 6. MEMORY UPDATE
# ---------------------------------------------------------------------------
def update_memory(memory: dict, executed: list, decision: dict, session: str):
    for t in executed:
        memory["trade_log"].append({
            "date": t["date"], "session": t["session"], "ticker": t["ticker"],
            "action": t["action"], "quantity": t["quantity"],
            "est_price": t["est_price"], "reasoning": t["reasoning"],
        })
        if t["action"] == "SELL" and t.get("realized_pl_pct") is not None:
            memory["realized_pl"].append({
                "date": t["date"], "ticker": t["ticker"],
                "realized_pl_pct": t["realized_pl_pct"],
                "reasoning_at_exit": t["reasoning"],
            })
    note = str(decision.get("strategy_note", "")).strip()
    if note:
        memory["strategy_notes"].append({
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "session": session,
            "note": note[:600],
        })
    save_memory(memory)


# ---------------------------------------------------------------------------
# 7. GOOGLE SHEETS LOGGING (fail-soft: a logging error never kills the bot)
# ---------------------------------------------------------------------------
def log_to_sheets(rows: list):
    if not GOOGLE_SERVICE_ACCOUNT_JSON:
        print("[info] No Google service account configured; skipping Sheets logging.")
        return
    try:
        import gspread
        creds = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
        gc = gspread.service_account_from_dict(creds)
        sheet = gc.open(GOOGLE_SHEET_NAME).sheet1
        if not sheet.get_all_values():
            sheet.append_row(["Date", "Session", "Ticker", "Action", "Quantity",
                              "Estimated Price", "Total Trade Value",
                              "Realized P/L %", "Claude's Reasoning"])
        for r in rows:
            sheet.append_row([r["date"], r["session"], r["ticker"], r["action"],
                              r["quantity"], r["est_price"], r["total_value"],
                              r.get("realized_pl_pct", ""), r["reasoning"]])
        print(f"[ok] Logged {len(rows)} row(s) to Google Sheets.")
    except Exception as e:
        print(f"[warn] Google Sheets logging failed: {e}")


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------
def main():
    print("=== AI Paper Trading Bot v2 ===")

    clock = trading_client.get_clock()
    if not clock.is_open:
        print("[info] Market is closed right now. Exiting.")
        sys.exit(0)

    session = detect_session()
    print(f"Session: {session.upper()}")

    print("Step 1/5: Loading memory...")
    memory = load_memory()
    print(f"  {len(memory['trade_log'])} past trades, "
          f"{len(memory['strategy_notes'])} strategy notes in memory.")

    print("Step 2/5: Gathering data...")
    portfolio = get_portfolio_state()
    context = {
        "portfolio": portfolio,
        "political_trades": get_political_trades(),
        "insider_trades": get_insider_trades(),
        "alpaca_news": get_alpaca_news(portfolio["holdings"]),
        "news": get_news_headlines(),
        "market": get_market_snapshot(),
    }
    print(f"  Portfolio value: ${portfolio['portfolio_value']}, "
          f"cash: ${portfolio['cash']}")

    print("Step 3/5: Asking Claude for decisions...")
    try:
        decision = ask_claude(context, memory, session)
    except Exception as e:
        print(f"[fatal] Could not get a valid decision from Claude: {e}")
        sys.exit(1)
    print(f"  Claude proposed {len(decision['trades'])} trade(s).")

    print("Step 4/5: Validating & executing on Alpaca (paper)...")
    executed = execute_trades(decision, portfolio, session)

    print("Step 5/5: Updating memory & logging...")
    update_memory(memory, executed, decision, session)
    if executed:
        log_to_sheets(executed)
    else:
        print("[info] No trades executed this session.")

    print("Done.")


if __name__ == "__main__":
    main()
