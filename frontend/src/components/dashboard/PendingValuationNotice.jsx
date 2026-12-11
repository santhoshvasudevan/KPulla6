import { formatCurrency } from '../../utils/formatters';

export default function PendingValuationNotice({ report, currency }) {
  if (!report) return null;
  return <section aria-label="Pending valuation details">
    <p>{report.profit_status === 'partial' && !(report.items || []).length
      ? 'Redemption cash has been received; final transaction details remain under review.'
      : report.status === 'unavailable'
      ? 'A receivable is missing valuation evidence or a required FX rate. Current Value is unavailable.'
      : report.estimated ? 'Current Value includes an estimated receivable.'
      : 'Statement-supported receivables are included separately from cash.'}</p>
    {report.profit_status === 'partial' ? <p>Profit and return totals are incomplete until redemption details are verified.</p> : null}
    <details><summary>Pending valuation details</summary>
    <ul>{(report.items || []).map(item => <li key={item.id}>
      Redemption {item.id}: {item.display_value == null ? 'Unavailable' : formatCurrency(item.display_value, currency)}
      {' · '}{item.basis === 'statement_net' ? 'Statement net proceeds' : item.basis === 'cached_nav_estimate' ? 'Estimated from cached NAV' : 'Missing valuation support'}
      {item.as_of ? ` · as of ${item.as_of}` : ''}. Awaiting receipt; not spendable cash.
    </li>)}</ul></details>
  </section>;
}
