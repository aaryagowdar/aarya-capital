"""Refresh bot/reference/sp500.txt - the S&P 500 list behind Compliance rule 8's
"broad name" check while the drawdown brake is on (Phase 12, DECISIONS C13).

    python -m tools.fetch_sp500

A one-off maintenance tool, never run by a session: the list is committed so
the gate never depends on a website being up. Membership changes a few times a
quarter; a stale entry only matters while the brake is on.
"""

from __future__ import annotations

import logging
import re
import sys
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
OUT = Path(__file__).resolve().parent.parent / "bot" / "reference" / "sp500.txt"


def parse(html: str) -> list[str]:
    """Tickers from the constituents table (the first wikitable, id=constituents)."""
    start = html.find('id="constituents"')
    table = html[start: html.find("</table>", start)] if start >= 0 else ""
    tickers = re.findall(r"<tr[^>]*>\s*<td[^>]*>\s*<a[^>]*>([A-Z][A-Z.]{0,6})</a>", table)
    # Alpaca writes class shares with a dot (BRK.B); keep them as listed.
    return sorted(set(tickers))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    req = urllib.request.Request(URL, headers={"User-Agent": "aarya-capital-tools/1.0"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    tickers = parse(html)
    if not 490 <= len(tickers) <= 510:
        logger.error("parsed %d tickers - refusing to write an implausible list", len(tickers))
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(tickers) + "\n", encoding="utf-8")
    logger.info("wrote %d tickers to %s", len(tickers), OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
