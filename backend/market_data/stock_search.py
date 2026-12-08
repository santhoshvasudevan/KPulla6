"""Bounded, authenticated catalog search; no network/provider access."""
import re
from django.db.models import Q
from market_data.models import Asset, AssetType
from transactions.models import Transaction


def search_stocks(user, text):
    if not isinstance(text,str) or not text.strip() or len(text)>128:
        raise ValueError('Enter a ticker or at least three company-name characters (maximum 128).')
    query=' '.join(text.split()).casefold()
    qs=Asset.objects.filter(is_active=True,asset_type__in=[AssetType.STOCK,AssetType.ETF])
    if len(query)<3:
        qs=qs.filter(symbol__iexact=query)
    else:
        qs=qs.filter(Q(symbol__icontains=query)|Q(display_name__icontains=query)|Q(aliases__icontains=query))
    rows=list(qs.order_by('symbol','id')[:501])
    owned=set(Transaction.objects.filter(portfolio__user=user,asset_symbol__in=[a.symbol for a in rows]).values_list('asset_symbol',flat=True))
    matches=[]
    for a in rows[:500]:
        name=' '.join(a.display_name.split()).casefold()
        aliases=[str(v).casefold() for v in a.aliases if isinstance(v,str)] if isinstance(a.aliases,list) else []
        names=[name,*aliases];symbol=a.symbol.casefold()
        if query==symbol or query in names:rank=0
        elif any(n.startswith(query) for n in names):rank=1
        elif any(w.startswith(query) for n in names for w in re.split(r'\W+',n)):rank=2
        elif symbol.startswith(query):rank=3
        elif any(query in n for n in names) or query in symbol:rank=4
        else:continue
        key=(rank,0 if a.symbol in owned else 1,len(symbol),len(name),name,symbol,a.id)
        matches.append((key,dict(asset_id=a.id,symbol=a.symbol,company_name=a.display_name or a.symbol,
                                currency=a.currency,listing=a.listing,asset_type=a.asset_type)))
    matches.sort(key=lambda i:i[0])
    return dict(query=query,results=[r for _,r in matches[:20]],truncated=len(rows)>500 or len(matches)>20)
