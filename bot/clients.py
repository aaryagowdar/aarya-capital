"""The only file allowed to construct TradingClient(...) or Anthropic(...).

Every consumer receives a client as a constructor/function argument instead
of building one at import time - this is what makes offline verification
possible (CLAUDE.md invariant, `rg "TradingClient\\(|Anthropic\\(" bot/` gate).
"""

import json
import logging
from typing import Any

import gspread
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.news import NewsClient
from alpaca.data.historical.screener import ScreenerClient
from alpaca.trading.client import TradingClient
from anthropic import Anthropic

from bot.config import Config
from bot.llm.claude_code import ClaudeCodeBackend
from bot.llm.ollama import OllamaBackend
from bot.llm.router import RoutedClient, Routing, load_routing

logger = logging.getLogger(__name__)


def get_trading_client(config: Config) -> TradingClient:
    # paper=True is the safety switch. It is a literal, never a Config field,
    # never read from env - see CLAUDE.md safety envelope.
    return TradingClient(config.alpaca_api_key, config.alpaca_secret_key, paper=True)


def get_data_client(config: Config) -> StockHistoricalDataClient:
    return StockHistoricalDataClient(config.alpaca_api_key, config.alpaca_secret_key)


def get_news_client(config: Config) -> NewsClient:
    return NewsClient(config.alpaca_api_key, config.alpaca_secret_key)


def get_screener_client(config: Config) -> ScreenerClient:
    """Most-actives and top movers (Phase 11 wire). Market data only."""
    return ScreenerClient(config.alpaca_api_key, config.alpaca_secret_key)


def get_llm_client(config: Config, routing: Routing | None = None) -> Any:
    """The session's LLM client.

    Default ("routed"): bot/models.toml's per-agent chains over the local
    Ollama model and the Claude subscription (`claude -p`). No API key is read
    or needed, and ClaudeCodeBackend strips any that happen to be set from the
    CLI's environment so the subscription - never the API - is billed.

    "anthropic" keeps the old direct-API client, and is reachable only by
    setting LLM_BACKEND=anthropic explicitly.
    """
    if config.llm_backend == "anthropic":
        return Anthropic(api_key=config.anthropic_api_key)

    def build(name: str, spec: dict[str, Any]) -> Any:
        kind = spec.get("type")
        if kind == "ollama":
            return OllamaBackend(
                config.ollama_host, spec["model"], think=bool(spec.get("think", False)),
                keep_alive=str(spec.get("keep_alive", "30m")),
            )
        if kind == "claude-code":
            return ClaudeCodeBackend(spec["model"], binary=config.claude_bin)
        raise ValueError(f"backend {name!r} has unknown type {kind!r}")

    return RoutedClient(routing or load_routing(), build)


def get_sheets_client(config: Config) -> Any:
    """The archive client, or `None` when Sheets is not configured.

    Returns `None` rather than raising because the permanent archive is a
    logging destination, not a dependency: a session with no service account
    still trades, still writes `data/`, and still posts to Telegram (invariants
    3 and 4). The same reasoning is why the credential parse is caught here -
    a malformed secret is a broken archive, never a failed session.
    """
    if not config.google_service_account_json.strip():
        return None
    try:
        return gspread.service_account_from_dict(json.loads(config.google_service_account_json))
    except Exception as exc:
        # Deliberately does not log the exception's payload at any level that
        # could carry the private key out of the process.
        logger.warning("[warn] the Google service account could not be loaded: %s", type(exc).__name__)
        return None


def is_paper_trading_client(client: object) -> bool:
    """True only if every paper-mode signal this client exposes says paper.

    alpaca-py's `TradingClient` does **not** keep a public `paper` attribute -
    it turns the constructor flag into `_sandbox` plus a base URL. A literal
    `getattr(client, "paper", False)` check would therefore refuse the real
    production client and the bot would never trade at all, so this reads
    every signal that exists and requires all of them to agree:

      - `paper`   - what the fakes set, and what a future SDK may expose.
      - `_sandbox`- alpaca-py's own record of the constructor flag.
      - `_base_url` - the ground truth: an order can only reach a live
        account if it is addressed to the live host.

    A client exposing none of them is refused. This backs the Trader's fuse,
    so "unknown" must never read as "safe".
    """
    signals: list[bool] = []

    explicit = getattr(client, "paper", None)
    if explicit is not None:
        signals.append(explicit is True)

    sandbox = getattr(client, "_sandbox", None)
    if sandbox is not None:
        signals.append(sandbox is True)

    base_url = getattr(client, "_base_url", None)
    if base_url is not None:
        # alpaca-py stores a `BaseURL` Enum, not a StrEnum, so str() on it
        # yields "BaseURL.TRADING_PAPER" and the host never appears. Reading
        # `.value` first is what makes this check see the actual URL.
        signals.append("paper-api.alpaca.markets" in str(getattr(base_url, "value", base_url)))

    return bool(signals) and all(signals)
