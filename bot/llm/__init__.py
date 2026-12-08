"""Local-runtime LLM backends (docs/DECISIONS.md D6).

Every backend exposes the one surface `bot/agents/base.py` uses -
`client.messages.create(**kwargs)` returning a message-shaped object - so the
Agent base class, its retry policy and its failure policy are unchanged.
"""

from bot.llm.message import LLMMessage, LLMUsage, TextBlock

__all__ = ["LLMMessage", "LLMUsage", "TextBlock"]
