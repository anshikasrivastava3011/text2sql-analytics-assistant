"""Thin LLM wrapper so the agent is testable without network access."""
from __future__ import annotations

from typing import Protocol


class LLM(Protocol):
    def complete(self, system: list[str], messages: list[dict], max_tokens: int = 1200) -> str: ...


class AnthropicLLM:
    """Claude via the Anthropic API. The first system block (schema + rules) is
    marked cacheable, so repeated questions reuse it at a fraction of the cost."""

    def __init__(self, api_key: str, model: str):
        import anthropic

        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not set (put it in .env).")
        self._client = anthropic.Anthropic(api_key=api_key)
        self.model = model

    def complete(self, system: list[str], messages: list[dict], max_tokens: int = 1200) -> str:
        blocks = [{"type": "text", "text": s} for s in system]
        if blocks:
            blocks[0]["cache_control"] = {"type": "ephemeral"}
        resp = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            temperature=0,
            system=blocks,
            messages=messages,
        )
        return "".join(b.text for b in resp.content if b.type == "text")


class ScriptedLLM:
    """Test double: returns canned replies in order and records every call."""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def complete(self, system: list[str], messages: list[dict], max_tokens: int = 1200) -> str:
        self.calls.append({"system": system, "messages": messages})
        if not self.replies:
            raise AssertionError("ScriptedLLM ran out of replies")
        return self.replies.pop(0)


class DemoLLM:
    """Offline demo (no API key): answers known sample questions from stored reference SQL.

    It exists so the UI/guard/DB/chart pipeline can be shown without an LLM. It is NOT
    a language model - unknown questions get a clarification message.
    """

    def __init__(self, cases: list[dict]):
        from .semantic import tokens

        self._tokens = tokens
        self.cases = cases

    def complete(self, system: list[str], messages: list[dict], max_tokens: int = 1200) -> str:
        if system and system[0].startswith("You explain query results"):
            return "Demo mode: this is a canned insight. Add an API key for real, data-aware summaries."
        q = next(m["content"] for m in reversed(messages)
                 if m["role"] == "user" and not m["content"].startswith("That query failed"))
        qt = self._tokens(q) - {"the", "by", "what", "is", "our", "how", "many", "do", "we", "have", "are", "in", "each"}
        best = max(self.cases, key=lambda c: len(qt & self._tokens(c["question"])), default=None)
        if best and len(qt & self._tokens(best["question"])) >= 2:
            return f"<assumptions>Demo mode: matched the sample question '{best['question']}'.</assumptions>\n<sql>\n{best['sql']}\n</sql>"
        return "<clarify>Demo mode (no API key) only knows the sample questions in the sidebar. Add ANTHROPIC_API_KEY to .env for free-form questions.</clarify>"
