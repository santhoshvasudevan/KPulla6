import {
  AppCard,
  AppTable,
  AppTableCell,
  AppTableHeaderCell,
  CurrencyValue,
} from './ui';

function kindLabel(kind) {
  if (kind === 'BROKER') return 'Broker';
  if (kind === 'BANK') return 'Bank';
  return kind || '—';
}

function yesNo(value) {
  return value ? 'Yes' : 'No';
}

function rowKey(account) {
  return [
    account.account_kind,
    account.bank_account_id ?? account.portfolio_id ?? 'none',
    account.native_currency,
  ].join('-');
}

/** Render backend cash-account rows. Does not compute balances or totals. */
export default function PortfolioCashAccounts({
  accounts,
  title = 'Cash accounts',
  subtitle = 'Broker and bank accounts stay separate. Native balances come from the API. Included is the portfolio link. In combined value is yes only when that balance is actually in the total.',
}) {
  if (!Array.isArray(accounts) || accounts.length === 0) return null;

  return (
    <AppCard title={title} subtitle={subtitle} compact className="portfolio-cash-accounts">
      <AppTable compact aria-label="Portfolio cash accounts">
        <thead>
          <tr>
            <AppTableHeaderCell>Account</AppTableHeaderCell>
            <AppTableHeaderCell>Kind</AppTableHeaderCell>
            <AppTableHeaderCell>Portfolio</AppTableHeaderCell>
            <AppTableHeaderCell>Included</AppTableHeaderCell>
            <AppTableHeaderCell numeric>Native balance</AppTableHeaderCell>
            <AppTableHeaderCell>In combined value</AppTableHeaderCell>
          </tr>
        </thead>
        <tbody>
          {accounts.map((account) => (
            <tr key={rowKey(account)}>
              <AppTableCell>{account.account_name || '—'}</AppTableCell>
              <AppTableCell>{kindLabel(account.account_kind)}</AppTableCell>
              <AppTableCell>{account.portfolio_name || '—'}</AppTableCell>
              <AppTableCell>{yesNo(account.included_in_portfolio)}</AppTableCell>
              <AppTableCell numeric>
                <CurrencyValue
                  value={account.native_balance}
                  currency={account.native_currency}
                />
              </AppTableCell>
              <AppTableCell>{yesNo(account.counts_in_combined_value)}</AppTableCell>
            </tr>
          ))}
        </tbody>
      </AppTable>
    </AppCard>
  );
}
