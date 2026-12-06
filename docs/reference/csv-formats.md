# CSV formats

Transaction CSV import formats are documented on the **Transactions** page UI and in:

- **[api-design.md](../api-design.md)** — import endpoint and column rules
- Stock vs mutual fund header requirements

Import is **all-or-nothing** — fix row errors before retrying.

Tutorial: [Import stock transactions](../tutorials/import-stock-transactions.md)

## Approved additional formats — not implemented

The [Scalable import specification](../specifications/scalable-import-reconciliation-dashboard.md) defines broker semicolon/German-decimal exports and the supplied savings type/date/amount CSV, including account binding, matching, preview/apply, transfer classification and audit rules. These formats are not accepted by the current generic importer merely because the specification is approved.
