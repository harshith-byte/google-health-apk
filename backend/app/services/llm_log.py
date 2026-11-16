"""Records every Claude API call in llm_call, so real spend can be tracked."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.clients.claude import Usage
from app.models import LlmCall

# USD per million tokens (input, output). List prices as reported in November
# 2026; check the provider's pricing page and update here when they change.
PRICES_PER_MILLION_TOKENS: dict[str, tuple[Decimal, Decimal]] = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
}
# Haiku 5.5 charges a higher rate for prompts above this many tokens.
HAIKU_LONG_PROMPT_TOKENS = 100_000
HAIKU_LONG_PROMPT_PRICES = (Decimal("0.50"), Decimal("2.50"))

MILLION = Decimal(1_000_000)


def cost_usd(model: str, usage: Usage) -> Decimal | None:
    """Cost of one call, or None when the model's price is not known here."""
    prices = PRICES_PER_MILLION_TOKENS.get(model)
    if prices is None:
        return None
    if model == "claude-haiku-5-5" and usage.input_tokens > HAIKU_LONG_PROMPT_TOKENS:
        prices = HAIKU_LONG_PROMPT_PRICES
    input_price, output_price = prices
    cost = (usage.input_tokens * input_price + usage.output_tokens * output_price) / MILLION
    return cost.quantize(Decimal("0.000001"))


def record_call(session: Session, *, purpose: str, model: str, usage: Usage) -> LlmCall:
    call = LlmCall(
        purpose=purpose,
        model=model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=cost_usd(model, usage),
    )
    session.add(call)
    session.flush()
    return call
