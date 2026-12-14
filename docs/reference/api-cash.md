# API — cash

Broker cash ledger, unified overview, and bank cash movements. Deep spec: [api-design.md](../api-design.md) · [cash-ledger.md](../cash-ledger.md).

**Base URL:** `http://127.0.0.1:8000/api/v1` · **Auth:** Session + CSRF for writes — [API authentication](api-auth.md)

---

## `GET /cash/overview`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | Broker + bank cash rows with `ledger_type` (preferred for Cash page) |

### Query parameters

| Param | Default | Notes |
|-------|---------|-------|
| `portfolio_scope` / `portfolio_id` | scope rules | Same as other portfolio APIs |
| `display_currency` | settings | Optional FX display |
| `include_unassigned` | `false` | Show ambiguous bank accounts |

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/cash/overview?portfolio_scope=all"
```

### Example response shape (200)

```json
{
  "rows": [
    {
      "ledger_type": "BROKER_CASH",
      "portfolio_id": 1,
      "currency": "EUR",
      "native_balance": "1200.00"
    }
  ],
  "accounts": [
    {
      "account_kind": "BROKER",
      "account_name": "Broker Cash",
      "portfolio_id": 1,
      "portfolio_name": "Example",
      "included_in_portfolio": true,
      "native_currency": "EUR",
      "native_balance": 1200.0,
      "counts_in_combined_value": true
    }
  ],
  "totals": {
    "broker_cash_display_value": 1200.0,
    "bank_cash_display_value": 0.0
  }
}
```

---

## `GET /cash/balances`

Native-currency broker balances (no display FX in read path). Used for broker-specific views.

---

## `GET /cash/ledger`

Paginated broker cash ledger entries.

| Param | Notes |
|-------|-------|
| `page`, `page_size` | Pagination |
| `portfolio_id` | Filter |

---

## `POST /cash/deposits` · `POST /cash/withdrawals`

Manual broker cash entries. **Expected:** `201` · `400` on withdrawal shortfall.

---

## Bank movements (`/cash-movements`)

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/cash-movements` | List bank ledger movements |
| `POST` | `/cash-movements` | Create manual movement |
| `POST` | `/cash-movements/{id}/reverse` | Reverse movement |

Bank seed: `POST /bank-accounts/{id}/seed-balance` — see [api-design.md](../api-design.md).

---

## Common errors

| Status | When |
|--------|------|
| `400` | Insufficient cash, validation failure |
| `401` | Not logged in |
| `409` | Edit/delete would break linked or future balances |

## Next

- [Analytics API](api-analytics.md)

## Related

- [Cash ledger](../concepts/cash-ledger.md) · [Cash unification](../cash-unification.md)

## Imported savings funding (#116)

`GET /api/v1/savings-funding-review` lists owned imported deposit/withdrawal provenance in the canonical value scope. `POST /api/v1/savings-funding-review/preview` previews an evidence-backed external classification or revocation; `/confirm` records the revision-bound decision with an idempotency key. These calls never post cash. See [the full funding contract](../api-design.md#imported-savings-funding-review-116) for fields, errors, history, reversal and FX semantics.

## Link existing savings-to-broker activity

`POST /api/v1/savings-statement-import/broker-links` can pair an already posted savings withdrawal or negative Movement observation with its explicitly selected, imported broker `TRANSFER_IN`. It validates the owner, included account, portfolio, currency, amount, source posting and exclusive claim. Linking posts no cash; cite the returned `savings_broker_link:<id>` in contribution coverage evidence. The existing broker-to-savings deposit workflow is unchanged. See [the full link contract](../api-design.md#post-apiv1savings-statement-importbroker-links-200).
