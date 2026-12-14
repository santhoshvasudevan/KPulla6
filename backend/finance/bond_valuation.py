"""Purchase-price estimates for remaining bond lots, independent of market data."""
from datetime import date
from decimal import Decimal
from typing import Iterable

from finance.fifo import calculate_fifo_cost_basis_metrics
from finance.types import Transaction


def bond_purchase_price(transactions: Iterable[Transaction], as_of: date) -> Decimal | None:
    """Keep each remaining FIFO lot at its purchase price, excluding fees.

    Future trades cannot affect an earlier estimate. Fully disposed or zero-cost
    holdings provide no purchase-price fallback.
    """
    metrics = calculate_fifo_cost_basis_metrics(t for t in transactions if t.date <= as_of)
    if metrics.cumulative_qty <= 0 or metrics.avg_cost_per_share <= 0:
        return None
    return metrics.avg_cost_per_share
