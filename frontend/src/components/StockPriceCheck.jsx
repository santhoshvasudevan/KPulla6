const LABEL={within_range:'Within range',price_mismatch:'Price mismatch',unavailable:'Verification unavailable',reviewed_exception:'Reviewed exception'};
const REASON={missing_reference:'No compatible daily OHLC reference is cached.',manual_identity:'A private statement identity has no verified catalog reference.',incompatible_currency:'Execution and reference quote currencies differ.',incompatible_listing:'The reference is for a different listing.',incompatible_date:'The trading dates differ.',incompatible_session:'The trading session is not compatible.',incompatible_adjustment_basis:'The price adjustment basis is not compatible with statement execution prices.',incompatible_provider_symbol:'The provider instrument differs.',invalid_reference:'The cached OHLC observation is invalid.',outside_low_high:'The per-share price is outside the compatible daily Low–High range.',inclusive_low_high:'The per-share price is within the inclusive Low–High range.'};
export default function StockPriceCheck({check}) {
  if(!check)return null;
  const r=check.reference;
  return <section aria-label="Stock price verification">
    <p role="status"><strong>{LABEL[check.status] || 'Verification unavailable'}</strong> · {REASON[check.reason] || check.reason}</p>
    {check.review ? <p>Reviewed exception: {check.review.reason} · {check.review.reviewed_at}</p> : null}
    <p>Recorded price {check.recorded_price}. A plausibility warning does not prevent an otherwise valid transaction from saving.</p>
    {r ? <details><summary>OHLC reference details</summary>
      <p>{r.date} · {r.listing} · {r.currency} · {r.session} · {r.adjustment_basis}</p>
      <p>Open {r.open} · High {r.high} · Low {r.low} · Close {r.close}</p>
      <p>Source {r.source} · fetched {r.fetched_at}</p>
    </details> : null}
  </section>;
}
