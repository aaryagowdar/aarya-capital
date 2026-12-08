"""The one place in this codebase that reads os.environ. See CLAUDE.md invariant 2."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    alpaca_api_key: str
    alpaca_secret_key: str
    anthropic_api_key: str
    quiver_api_key: str
    google_service_account_json: str
    google_sheet_name: str
    telegram_bot_token: str
    telegram_chat_id: str
    dry_run: bool
    # Local runtime (docs/DECISIONS.md D6). Defaults so every existing
    # Config(...) construction - tests included - keeps working unchanged.
    ollama_host: str = "http://localhost:11434"
    claude_bin: str = "claude"
    # "routed" = bot/models.toml chains (Ollama + Claude subscription, no key).
    # "anthropic" = the old direct-API client; only ever chosen explicitly.
    llm_backend: str = "routed"
    # Phase 11 wire sources. Both optional: empty means that source is skipped.
    finnhub_api_key: str = ""
    # SEC requires a contact in the User-Agent. Set by the owner in the env
    # file; only ever sent to sec.gov.
    sec_contact_email: str = ""


def load_config() -> Config:
    """Reads every env var this bot uses. Never raises on a missing key -
    tests and --fixtures runs must be able to load a Config with no real
    secrets present at all, since every client construction is deferred to
    bot/clients.py and swapped for a fake before it would ever be used.
    """
    return Config(
        alpaca_api_key=os.environ.get("ALPACA_API_KEY", ""),
        alpaca_secret_key=os.environ.get("ALPACA_SECRET_KEY", ""),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        quiver_api_key=os.environ.get("QUIVER_API_KEY", ""),
        google_service_account_json=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""),
        google_sheet_name=os.environ.get("GOOGLE_SHEET_NAME", "Trading Bot Log"),
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        dry_run=os.environ.get("DRY_RUN", "0") == "1",
        ollama_host=os.environ.get("OLLAMA_HOST_URL", "http://localhost:11434"),
        claude_bin=os.environ.get("CLAUDE_BIN", "claude"),
        llm_backend=os.environ.get("LLM_BACKEND", "routed"),
        finnhub_api_key=os.environ.get("FINNHUB_API_KEY", ""),
        sec_contact_email=os.environ.get("SEC_CONTACT_EMAIL", ""),
    )
