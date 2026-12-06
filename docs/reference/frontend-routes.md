# Frontend routes

Main React routes (see `frontend/src/App.jsx`):

| Path | Page |
|------|------|
| `/` | Public landing (signed out) or redirect to `/dashboard` (signed in) |
| `/dashboard` | Dashboard |
| `/login` | Login |
| `/register` | Register |
| `/forgot-password` | Forgot password |
| `/transactions` | Transactions |
| `/cash` | Cash |
| `/assets` | Assets |
| `/fixed-deposits` | Fixed Deposits |
| `/compare` | Compare |
| `/settings` | Settings |

Auth-gated app routes — unauthenticated users redirect to `/login`. Landing does not call portfolio APIs.

Layout reference: [page-layouts.md](../page-layouts.md) · [frontend-design.md](../frontend-design.md)

## Approved navigation changes — not implemented

The [Scalable/dashboard specification](../specifications/scalable-import-reconciliation-dashboard.md) moves Contribution Coverage Review to a directly addressable Transactions section and links to it from Portfolio Health with the portfolio scope retained. The [transaction-entry specification](../specifications/transaction-entry-pending-investments.md) adds a separate transaction-review list linked from Portfolio Health. Existing routes remain unchanged until implementation; these plans do not introduce a new top-level route.
