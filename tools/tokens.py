"""Token counting for the offline gates.

`tools/check_cache_discipline.py` has to answer "is the shared block above the
4096-token Haiku floor?" and `tools/estimate_cost.py` has to answer "what will
a session cost?", and both must run in `pytest -q`-land: no network, no key,
no charge. The real `client.messages.count_tokens` is free but needs both.

So the offline estimate is **deliberately biased low**. Both callers use it to
check that something clears a floor, and an estimate that overshoots would
report a cleared floor that the real tokenizer misses - silently, because a
cache miss produces no error at all (DECISIONS C1). Undershooting can only
produce a false alarm, which is the direction that gets looked at.

`claude-sonnet-5` uses a newer tokenizer producing ~30% more tokens for the
same text than v2's model did (DECISIONS C6), so English prose runs around
3.6-4.0 characters per token and JSON, with its punctuation, runs denser
still. Dividing by 4.5 is therefore below the real count for every kind of
text in the shared block.
"""

from __future__ import annotations

from typing import Any

CHARS_PER_TOKEN_CONSERVATIVE = 4.5
CHARS_PER_TOKEN_DENSE = 3.6


def estimate_tokens(text: str) -> int:
    """A low-biased offline token count. See the module docstring for why."""
    return int(len(text) / CHARS_PER_TOKEN_CONSERVATIVE)


def estimate_tokens_upper(text: str) -> int:
    """A high-biased count, for the other direction of the same problem.

    A *cost* estimate that undershoots is exactly as useless as a *floor*
    check that overshoots, so `tools/estimate_cost.py` reports a range built
    from both ends rather than one number with a hidden bias.
    """
    return int(len(text) / CHARS_PER_TOKEN_DENSE)


def count_tokens_live(client: Any, model: str, system: str, message: str) -> int:
    """The real count, via the free `messages.count_tokens` endpoint.

    Only used with `--live`; it needs a key and a socket, so it is never on
    the path of a gate that has to run offline.
    """
    response = client.messages.count_tokens(
        model=model,
        system=[{"type": "text", "text": system}],
        messages=[{"role": "user", "content": message or "."}],
    )
    return int(getattr(response, "input_tokens", 0))
