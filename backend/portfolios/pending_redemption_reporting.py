"""One dated receivable boundary shared by current value, allocation and history.

Only cached observations on/before execution are eligible. Receipt replaces the
receivable, including after final NAV verification. No read fetches a provider.
"""
from datetime import date, timedelta
from decimal import Decimal
from finance.pending_redemption import receivable_value
from fx.lookup import (
    convert_amount_with_fill_from_maps,
    load_fx_rate_maps,
    load_fx_rate_maps_direct_for_dates,
)
from market_data.models import AssetType, HistoricalPrice
from transactions.models import PendingMutualFundRedemption


class RedemptionValuations:
    def __init__(self, portfolio_ids):
        self.rows=list(PendingMutualFundRedemption.objects.filter(portfolio_id__in=portfolio_ids)
                       .select_related('folio__asset'))
        symbols={r.folio.asset.symbol for r in self.rows}
        self.prices={}
        if symbols:
            cutoff=max(r.execution_date for r in self.rows)
            for p in HistoricalPrice.objects.filter(asset_type=AssetType.MUTUAL_FUND,
                    asset_symbol__in=symbols,currency='INR',date__lte=cutoff,close_price__gt=0).order_by('date'):
                self.prices.setdefault(p.asset_symbol,[]).append((p.date,Decimal(p.close_price)))

    def value(self,row):
        eligible=[p for p in self.prices.get(row.folio.asset.symbol,[]) if p[0]<=row.execution_date]
        return receivable_value(units=Decimal(row.units),execution=row.execution_date,
                                statement=row.statement_net_receivable,nav_point=eligible[-1] if eligible else None)

    def reports(self, days, currency):
        """Dated reports with one cached FX read, including missing-rate results."""
        days = list(days)
        if not days:
            return {}
        pairs = {(row.currency, currency) for row in self.rows}
        # Pre-existing map consumer: legacy last-observation inverse assignment.
        fx_maps = load_fx_rate_maps(
            pairs, min(days) - timedelta(days=7), max(days)
        )
        return {day: self.report(day, currency, fx_maps=fx_maps) for day in days}

    def report(self, as_of: date, currency: str, *, fx_maps=None):
        total = Decimal("0")
        items = []
        missing = False
        estimated = False
        if fx_maps is None:
            pairs = {(row.currency, currency) for row in self.rows}
            # Point-lookup replacement path: direct-preference sparse batch.
            fx_maps = load_fx_rate_maps_direct_for_dates(
                pairs, {as_of}, max_fill_days=7
            )
        for row in self.rows:
            if row.execution_date > as_of or (
                row.receipt_date and row.receipt_date <= as_of
            ):
                continue
            value = self.value(row)
            converted = None
            if value.amount is not None:
                converted, _ = convert_amount_with_fill_from_maps(
                    value.amount, row.currency, currency, as_of, fx_maps
                )
            missing |= converted is None
            estimated |= value.estimated
            if converted is not None:
                total += converted
            items.append(
                dict(
                    id=row.id,
                    portfolio_id=row.portfolio_id,
                    currency=row.currency,
                    amount=None if value.amount is None else float(value.amount),
                    display_value=None if converted is None else float(converted),
                    basis=value.basis,
                    as_of=value.as_of.isoformat() if value.as_of else None,
                    estimated=value.estimated,
                    execution_date=row.execution_date.isoformat(),
                    receipt_date=(
                        row.receipt_date.isoformat() if row.receipt_date else None
                    ),
                )
            )
        return dict(
            value=None if missing else float(total),
            items=items,
            status="unavailable"
            if missing
            else "estimated"
            if estimated
            else "supported",
            estimated=estimated,
            unavailable=missing,
        )

    def points(self,end_date):
        out=[]
        for row in self.rows:
            if row.execution_date>end_date:continue
            v=self.value(row)
            if v.amount is None:continue
            out.append((row.execution_date,row.currency,v.amount))
            if row.receipt_date and row.receipt_date<=end_date:
                out.append((row.receipt_date,row.currency,-v.amount))
        return out

    def has_unverified(self,day):
        return any(r.execution_date<=day and r.completed_transaction_id is None for r in self.rows)
