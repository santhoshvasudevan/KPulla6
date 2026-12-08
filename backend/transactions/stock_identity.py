"""Validate explicit identities without silently creating or replacing listings."""
import re
from market_data.models import Asset, AssetType
from transactions.models import StockTransactionIdentity


def identity_data(symbol, asset_id=None, manual=None):
    from transactions.services import TransactionValidationError
    if asset_id is not None and manual is not None:
        raise TransactionValidationError('Choose a catalog listing or a manual identity, not both.')
    if asset_id is not None:
        a=Asset.objects.filter(pk=asset_id,is_active=True,asset_type__in=[AssetType.STOCK,AssetType.ETF]).first()
        if a is None or a.symbol.upper()!=symbol.upper():
            raise TransactionValidationError('Selected stock identity does not match the recorded symbol.')
        return dict(asset=a,company_name=a.display_name or a.symbol,symbol=a.symbol,
                    quote_currency=a.currency,listing=a.listing,provider_symbol=a.provider_symbol or a.symbol,source='catalog')
    if manual is not None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.^=/\-]{0,31}", symbol):
            raise TransactionValidationError("Enter the statement ticker, not a company-name query.")
        if not isinstance(manual,dict):raise TransactionValidationError('Manual identity must include company, currency, listing and a review reason.')
        name=str(manual.get('company_name') or '').strip()
        ccy=str(manual.get('currency') or '').strip().upper()
        listing=str(manual.get('listing') or '').strip()
        reason=str(manual.get('reason') or '').strip()
        if not name or len(name)>255 or len(ccy)!=3 or not ccy.isalpha() or not listing or len(listing)>128 or not reason or len(reason)>512:
            raise TransactionValidationError('Manual identity requires company name, three-letter quote currency, listing and review reason.')
        return dict(asset=None,company_name=name,symbol=symbol,quote_currency=ccy,listing=listing,
                    source='statement',review_required=True,review_reason=reason)
    return None


def save_identity(txn, data):
    if data is not None:
        StockTransactionIdentity.objects.update_or_create(transaction=txn,defaults=data)
