# Add mutual fund transactions

Goal: record MF BUY/SELL with scheme, folio, and NAV.

## Steps

1. Open **Transactions** → **Add transaction**
2. Choose asset type **Mutual fund**
3. Type at least three characters of the scheme name and select the scheme. The scheme code fills in and cannot be typed.
4. Choose an owned folio for that scheme, or type a new folio number. Numbers in the selected portfolio are listed first. A number from another portfolio fills the field only, and leading zeros stay as entered.
5. Set the investment date. It also fills the NAV date until you edit or clear the NAV date.
6. Enter units, paid value, and market value. The form shows the cached NAV times units for the NAV date. If the paid value differs, choose charges, tax, rounding, or unresolved. A statement NAV that differs from the cache is kept and is not written into the cache.
7. Save — backend verifies against **cached NAV** (no live AMFI call on save)

## CSV import

Use the mutual fund CSV format (Scheme Code + Folio Number headers). See [CSV formats](../reference/csv-formats.md).

## Next

- [Refresh market data](refresh-market-data.md) to sync NAV history
- [Mutual funds concept](../concepts/mutual-funds.md)

Deep spec: [mutual-funds.md](../mutual-funds.md)
