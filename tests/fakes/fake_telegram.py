"""Offline stand-in for the Telegram notifier (bot/notify.py, Phase 4c).

Telegram is a plain requests.post to api.telegram.org, so there is no SDK to
mirror - just the one call the Scribe makes. Records messages; the assertion
that matters is `assert_not_called()` under DRY_RUN (invariant 5).
"""


class FakeTelegram:
    def __init__(self, fail: bool = False) -> None:
        self.messages: list[str] = []
        # Telegram never blocks a session (invariant 3), so tests need a way
        # to make it fail and assert the session completed anyway.
        self.fail = fail

    def send_message(self, text: str) -> bool:
        if self.fail:
            raise RuntimeError("Simulated Telegram delivery failure")
        self.messages.append(text)
        return True

    # -- test helpers ------------------------------------------------------

    @property
    def call_count(self) -> int:
        return len(self.messages)

    def assert_not_called(self) -> None:
        if self.messages:
            raise AssertionError(
                f"Expected no Telegram messages, got {len(self.messages)}: "
                f"{[m[:60] for m in self.messages]}"
            )
