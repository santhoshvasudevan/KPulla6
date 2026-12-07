# CSV formats

Transaction CSV import formats are documented on the **Transactions** page UI and in:

- **[api-design.md](../api-design.md)** — import endpoint and column rules
- Stock vs mutual fund header requirements

Import is **all-or-nothing** — fix row errors before retrying.

Tutorial: [Import stock transactions](../tutorials/import-stock-transactions.md)

## Native broker stock trades (#88)

`POST /api/v1/transactions/broker-stock-import/preview` accepts one owned cash-aware portfolio and a semicolon file with this header:

`date;status;reference;description;instrument type;action;isin;quantity;price;amount;fee;tax;currency`

Dates are `YYYY-MM-DD`. Numbers use German decimal commas and thousands dots. A leading BOM is ignored. Executed `BUY` and `SELL` rows for `stock` or `etf` can be applied after an explicit listing selection, or a single verified ISIN mapping. Cancelled buys and sells are excluded. The same file also accepts executed deposit, withdrawal, dividend, distribution, interest, fee, tax, tax refund, and transfer rows. For those rows the amount is the posted cash. A transfer is kept unmatched until the user links one posted out movement to one posted in movement. Equal amounts are not paired by themselves. Unknown actions still block the file. The generic comma-separated stock and mutual-fund importer is a separate endpoint and does not accept this header.

## Approved additional formats — not implemented

The [Scalable import specification](../specifications/scalable-import-reconciliation-dashboard.md) also defines the supplied savings type/date/amount CSV, plus corporate actions and bonds. Those formats are not accepted yet.
