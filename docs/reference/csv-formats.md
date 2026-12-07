# CSV formats

Transaction CSV import formats are documented on the **Transactions** page UI and in:

- **[api-design.md](../api-design.md)** — import endpoint and column rules
- Stock vs mutual fund header requirements

Import is **all-or-nothing** — fix row errors before retrying.

Tutorial: [Import stock transactions](../tutorials/import-stock-transactions.md)

## Native broker stock trades (#88)

`POST /api/v1/transactions/broker-stock-import/preview` accepts one owned cash-aware portfolio and a semicolon file with this header:

`date;status;reference;description;instrument type;action;isin;quantity;price;amount;fee;tax;currency`

Dates are `YYYY-MM-DD`. Numbers use German decimal commas and thousands dots. A leading BOM is ignored. Executed `BUY` and `SELL` rows for `stock` or `etf` can be applied after an explicit listing selection, or a single verified ISIN mapping. Cancelled buys and sells are excluded. The same file also accepts executed deposit, withdrawal, dividend, distribution, interest, fee, tax, tax refund, and transfer rows. For those rows the amount is the posted cash. A transfer is kept unmatched until the user links one posted out movement to one posted in movement. Equal amounts are not paired by themselves.

The same file also accepts `split`, `receipt`, `cancellation`, `replacement`, `migration_delivery`, and `migration_receipt`. A split uses quantity as `split_from` and price as `split_to`, and posts no cash. A receipt posts units only when price, fee, and tax are zero; the amount is a notional and is not cash. A cancellation in the same unposted file keeps the original evidence and posts neither. A later file that repeats that retained source or cancellation posts nothing. A cancellation of an already posted row is refused and does not create an offsetting sell. A replacement uses its own reference. A migration delivery quantity is negative and the receipt quantity is the same absolute number. The user pairs those two source rows. Reported prices and amounts on a migration are not cash. Naming the action `SECURITY_DELIVERY` or `SECURITY_RECEIPT` is unsupported and blocks the file. Unknown actions still block the file. Instrument type `bond` accepts `buy`, `sell`, `coupon`, `retirement`, `redemption`, `principal`, and `principal_payment` when the ISIN is a verified Debt bond listing. A coupon amount is the net cash. Tax is signed withholding and is not posted again. A retirement posts units and principal cash only after the user pairs one principal row; the reported amount on the retirement is not cash by itself. The generic comma-separated stock and mutual-fund importer is a separate endpoint and does not accept this header. An Action of `SECURITY_DELIVERY` or `SECURITY_RECEIPT` on that generic importer returns **400** `security_migration_import_only` and posts nothing. Ordinary generic actions are unchanged.

## Savings statement (#90)

`POST /api/v1/savings-statement-import/preview` accepts one owned active savings account, that account's currency, and a comma-separated file:

`type,date,amount`

Dates are day-month-year (`15-01-2026`, `15/01/2026`, or `15.01.2026`). Amounts use a decimal point and may be signed. There is no account, currency, or reference column. A leading BOM is ignored. Accepted types are `Deposit`, `Withdrawal`, `Interest`, and `Movement`. The file name does not choose the account. The generic transaction CSV importer does not accept this header.

## Approved additional formats — not implemented

The [Scalable import specification](../specifications/scalable-import-reconciliation-dashboard.md) also defines reconciliation and later dashboard work. Bond purchase, coupon, and paired principal redemption are accepted on the native broker file above.
