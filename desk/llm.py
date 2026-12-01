"""Raw provider SDK wrapper with exponential backoff and usage/cost tracking."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable

import tiktoken
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError

from desk.config import DeskConfig

DEFAULT_SYSTEM_PROMPT = (
    "You are Desk, the customer-operations assistant for Meridian Supply Co., "
    "an industrial B2B supplier of valves, fittings, pipes, pumps, gaskets, fasteners, "
    "gauges, safety gear, electrical hardware, and lubricants. "
    "Be concise, accurate, and operationally helpful. "
    "If you don't know something or lack verified data, say so clearly instead of guessing."
)

# Approximate default pricing per 1M tokens (USD)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
}


class LLMError(RuntimeError):
    """Raised when the provider call fails after all retry attempts."""


@dataclass
class UsageStats:
    input_tokens: int
    output_tokens: int
    latency_ms: float
    estimated_cost_usd: float
    model: str
    attempts: int = 1

    def format_footer(self) -> str:
        return (
            f"[model={self.model} | tokens: in={self.input_tokens} out={self.output_tokens} "
            f"| latency={self.latency_ms:.1f}ms | est_cost=${self.estimated_cost_usd:.6f} "
            f"| attempts={self.attempts}]"
        )


@dataclass
class CompletionResult:
    text: str
    usage: UsageStats
    raw: Any = None


_TIKTOKEN_OFFLINE = False


def count_tokens(text: str, model: str = "gpt-4o-mini") -> int:
    global _TIKTOKEN_OFFLINE  # noqa: PLW0603
    if not text:
        return 0
    if not _TIKTOKEN_OFFLINE:
        try:
            enc = tiktoken.encoding_for_model(model)
            return len(enc.encode(text))
        except Exception:  # noqa: BLE001
            try:
                enc = tiktoken.get_encoding("cl100k_base")
                return len(enc.encode(text))
            except Exception:  # noqa: BLE001
                _TIKTOKEN_OFFLINE = True
    return max(1, (len(text) + 3) // 4)


def count_messages_tokens(messages: list[dict[str, Any]], model: str = "gpt-4o-mini") -> int:
    total = 0
    for msg in messages:
        total += 4 + count_tokens(str(msg.get("content") or ""), model)
    return total + 2


def estimate_cost(
    input_tokens: int,
    output_tokens: int,
    model: str,
    fallback_in: float = 0.15,
    fallback_out: float = 0.60,
) -> float:
    in_rate, out_rate = MODEL_PRICING.get(model, (fallback_in, fallback_out))
    return round((input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate, 8)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (RateLimitError, APITimeoutError, APIConnectionError, TimeoutError)):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code in {429, 500, 502, 503, 504}
    status = getattr(exc, "status_code", None)
    return status in {429, 500, 502, 503, 504}


class _OfflineSimulator:
    """Deterministic offline response generator when DESK_MOCK_LLM=1."""

    def respond(self, messages: list[dict[str, Any]]) -> str:
        last_user = ""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                last_user = str(msg.get("content", ""))
                break
        low = last_user.lower()
        # Stateless test: single-turn calls have only [system, user]
        if "what is my name" in low:
            for msg in messages[:-1]:
                if msg.get("role") == "user" and "my name is" in str(msg.get("content", "")).lower():
                    name = str(msg["content"]).split("is")[-1].strip().rstrip(".")
                    return f"Your name is {name}."
            return "I do not have access to previous conversations, so I don't know your name."
        if "my name is" in low:
            name = last_user.split("is")[-1].strip().rstrip(".")
            return f"Nice to meet you, {name}. How can I help with Meridian Supply Co. operations today?"
        if "opened-item" in low or "return window" in low:
            # Simulates ungrounded Ch01 hallucination before RAG exists
            return (
                "Meridian Supply Co. generally allows opened-item returns within 14 days of delivery "
                "subject to inspection and a 15% restocking fee."
            )
        if "long" in low or "checklist" in low or "explain" in low:
            return (
                "Meridian Desk supports order tracking, catalog SKU lookup, stock checks, bulk discount "
                "calculations, policy guidance, and customer escalation workflows across industrial supplies."
            )
        if "second one" in low:
            # Resolve pronoun from prior user turn when history is intact
            history_text = "\n".join(str(m.get("content", "")) for m in messages[:-1] if m.get("role") == "user")
            if "10422" in history_text or "10105" in history_text or "second" in history_text or "valve" in history_text.lower():
                return "Regarding the second item in your prior list: it is scheduled on our standard industrial fulfillment queue."
            return "I don't see an earlier item in our current context window—could you repeat it?"
        if "turn 2" in low or "earlier secret" in low or "codeword" in low:
            history_text = "\n".join(str(m.get("content", "")) for m in messages[:-1])
            for line in history_text.splitlines():
                if "codeword" in line.lower() or "turn 2" in line.lower():
                    return f"From turn 2: {line}"
            return "I don't know—that early message is no longer in my context window."
        if "order lines" in low and ("email" in low or "from:" in low):
            # Intentionally simulate unstructured format drift across calls
            variant = len(messages) % 3
            if variant == 0:
                return 'Here are the extracted order lines:\n```json\n[{"customer": "Apex", "item": "2-inch brass valve", "qty": 25}]\n```'
            if variant == 1:
                return '{"orders": [{"customer": "Apex", "item": "2-inch brass valve", "qty": 25}]} // approximate'
            return "- Apex: 25x 2-inch brass valve\n- Evergreen: 340x 2-inch brass valve"
        return f"Meridian Desk received your query: {last_user}"


class LLMClient:
    """Thin wrapper over the raw OpenAI SDK with exponential backoff retries."""

    def __init__(
        self,
        config: DeskConfig | None = None,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_attempts: int = 3,
        base_delay: float = 0.5,
    ) -> None:
        self.config = config or DeskConfig.from_env()
        self.sleep_fn = sleep_fn
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self._simulator = _OfflineSimulator()

        if client is not None:
            self._client = client
        elif self.config.mock_llm:
            self._client = None
        else:
            if not self.config.api_key:
                raise LLMError(
                    "OPENAI_API_KEY is not set. Configure .env or set DESK_MOCK_LLM=1 for offline mode."
                )
            kwargs: dict[str, Any] = {"api_key": self.config.api_key}
            if self.config.base_url:
                kwargs["base_url"] = self.config.base_url
            self._client = OpenAI(**kwargs)

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        response_format: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        timeout: float = 30.0,
    ) -> CompletionResult:
        target_model = model or self.config.model
        start = time.perf_counter()

        if self._client is None:
            text = self._simulator.respond(messages)
            in_tok = count_messages_tokens(messages, target_model)
            out_tok = count_tokens(text, target_model)
            latency_ms = (time.perf_counter() - start) * 1000.0
            cost = estimate_cost(
                in_tok,
                out_tok,
                target_model,
                self.config.price_input_per_1m,
                self.config.price_output_per_1m,
            )
            return CompletionResult(
                text=text,
                usage=UsageStats(in_tok, out_tok, latency_ms, cost, target_model, attempts=1),
            )

        last_exc: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": target_model,
                    "messages": messages,
                    "temperature": temperature,
                    "timeout": timeout,
                }
                if response_format is not None:
                    kwargs["response_format"] = response_format
                if tools:
                    kwargs["tools"] = tools

                resp = self._client.chat.completions.create(**kwargs)
                latency_ms = (time.perf_counter() - start) * 1000.0
                msg = resp.choices[0].message
                text = msg.content or ""
                usage = getattr(resp, "usage", None)
                in_tok = getattr(usage, "prompt_tokens", None) or count_messages_tokens(messages, target_model)
                out_tok = getattr(usage, "completion_tokens", None) or count_tokens(text, target_model)
                cost = estimate_cost(
                    in_tok,
                    out_tok,
                    target_model,
                    self.config.price_input_per_1m,
                    self.config.price_output_per_1m,
                )
                return CompletionResult(
                    text=text,
                    usage=UsageStats(in_tok, out_tok, latency_ms, cost, target_model, attempts=attempt),
                    raw=resp,
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_attempts and _is_retryable(exc):
                    delay = self.base_delay * (2 ** (attempt - 1))
                    self.sleep_fn(delay)
                    continue
                break

        raise LLMError(
            f"Provider call failed after {attempt} attempt(s): {type(last_exc).__name__}: {last_exc}"
        ) from last_exc

    def stream_complete(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        on_token: Callable[[str], None] | None = None,
        timeout: float = 30.0,
    ) -> CompletionResult:
        """Stream response tokens incrementally and return final CompletionResult."""
        target_model = model or self.config.model
        start = time.perf_counter()

        if self._client is None:
            full_text = self._simulator.respond(messages)
            chunks = [tok + (" " if idx < len(full_text.split(" ")) - 1 else "") for idx, tok in enumerate(full_text.split(" "))]
            for ch in chunks:
                if on_token is not None:
                    on_token(ch)
            in_tok = count_messages_tokens(messages, target_model)
            out_tok = count_tokens(full_text, target_model)
            latency_ms = (time.perf_counter() - start) * 1000.0
            cost = estimate_cost(
                in_tok,
                out_tok,
                target_model,
                self.config.price_input_per_1m,
                self.config.price_output_per_1m,
            )
            return CompletionResult(
                text=full_text,
                usage=UsageStats(in_tok, out_tok, latency_ms, cost, target_model, attempts=1),
            )

        last_exc: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                stream = self._client.chat.completions.create(
                    model=target_model,
                    messages=messages,
                    temperature=temperature,
                    stream=True,
                    stream_options={"include_usage": True},
                    timeout=timeout,
                )
                parts: list[str] = []
                in_tok = 0
                out_tok = 0
                for event in stream:
                    usage = getattr(event, "usage", None)
                    if usage is not None:
                        in_tok = getattr(usage, "prompt_tokens", 0) or in_tok
                        out_tok = getattr(usage, "completion_tokens", 0) or out_tok
                    choices = getattr(event, "choices", None) or []
                    if choices:
                        delta = getattr(choices[0], "delta", None)
                        content = getattr(delta, "content", None) if delta is not None else None
                        if content:
                            parts.append(content)
                            if on_token is not None:
                                on_token(content)
                full_text = "".join(parts)
                latency_ms = (time.perf_counter() - start) * 1000.0
                in_tok = in_tok or count_messages_tokens(messages, target_model)
                out_tok = out_tok or count_tokens(full_text, target_model)
                cost = estimate_cost(
                    in_tok,
                    out_tok,
                    target_model,
                    self.config.price_input_per_1m,
                    self.config.price_output_per_1m,
                )
                return CompletionResult(
                    text=full_text,
                    usage=UsageStats(in_tok, out_tok, latency_ms, cost, target_model, attempts=attempt),
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_attempts and _is_retryable(exc):
                    self.sleep_fn(self.base_delay * (2 ** (attempt - 1)))
                    continue
                break

        raise LLMError(
            f"Streaming call failed after {attempt} attempt(s): {type(last_exc).__name__}: {last_exc}"
        ) from last_exc
