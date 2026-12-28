"""Before a heavy job: what it is expected to cost. Shown to the person before the job is
queued and saved on the job (context.estimate); after it, the receipt (GET /usage/receipts/job:<id>) shows
the real cost from the ledger.

The estimate is the model's price times a typical size of that kind of work (a saved analysis report reads
up to twelve rounds of sources and writes one long report), with the range it may take. It is a guide for
the person, not a reservation: every call of the job is still reserved against the cap on its own.
"""
from __future__ import annotations

from services.usage import prices

# kind -> (model, rounds, input tokens per round, output tokens per round), from the job's own limits
TYPICAL = {
    'analysis': ('claude-opus-5-5', 6, 9000, 1800),
    'sales_redraft': ('claude-sonnet-5-5', 2, 6000, 900),
    'memory_search_rebuild': ('gemini-embedding-2', 1, 200000, 0),
    'agent_cycle': ('claude-sonnet-5-5', 4, 8000, 1200),
}


def tokens_of(text: str) -> int:
    """Estimate a text budget using one token per three UTF-8 bytes, rounded up."""
    return (len(text.encode('utf-8')) + 2) // 3


def estimate_job(kind: str, request: str = '') -> dict:
    model, rounds, tokens_in, tokens_out = TYPICAL.get(kind, TYPICAL['analysis'])
    extra = len(request or '') // 4
    low = prices.token_cost(model, input_tokens=(tokens_in + extra) * max(1, rounds // 2),
                            output_tokens=tokens_out * max(1, rounds // 2))
    typical = prices.token_cost(model, input_tokens=(tokens_in + extra) * rounds, output_tokens=tokens_out * rounds)
    high = prices.token_cost(model, input_tokens=(tokens_in + extra) * rounds * 2, output_tokens=tokens_out * rounds * 2)
    if typical is None:
        typical = prices.fallback_token_cost((tokens_in + extra) * rounds, tokens_out * rounds)
        low, high = typical / 2, typical * 2
    return {'kind': kind, 'model': model, 'estimate_usd': round(typical, 4), 'low_usd': round(low or 0, 4),
            'high_usd': round(high or 0, 4), 'basis': 'estimated', 'price_table': prices.table().get('checked_on')}
