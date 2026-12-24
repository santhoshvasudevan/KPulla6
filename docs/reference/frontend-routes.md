# Frontend routes

Main React routes (see `frontend/src/App.jsx`):

| Path | Page |
|------|------|
| `/` | Public landing (signed out) or redirect to `/dashboard` (signed in) |
| `/dashboard` | Dashboard. Fresh visits use the signed-in user's saved Dashboard default Portfolio and display currency; a Settings save updates that default for the next Dashboard visit. Header browsing does not persist that default. An optional saved Summary and 1Y Value History pair is used only when both flags are on and the selection still matches that default. Verified optional groups may also supply the default 1Y Metric Sheet, ALL Allocation History, Known Net Contributions, contribution coverage reconciliation, and transaction review when group freshness matches the pair enums; a group miss falls back independently without cancelling an unrelated independent panel, and a non-default Allocation History range stays independent. A supported Value, no-benchmark range may use a prepared linked Value History and Metric Sheet; a miss falls back independently, and switching back to 1Y restores the held pair. Matching synthetic fingerprints may show “Saved result. Current.” Older saved results stay labeled not established current. After a covered transaction create, Dashboard may keep the prior pair visible while a finite visible check window waits for refresh, then replace both results or fall back independently. The window is anchored to the current selection, runs only while visible, and does not restart for result versions or visibility changes. A stable older saved result can remain labeled saved after the window; pending or unknown outcomes fall back. |
| `/login` | Login |
| `/register` | Register |
| `/forgot-password` | Forgot password |
| `/transactions` | Transactions. `#transaction-review` lists transactions that still require review (#106). `#contribution-coverage-review` is the separate coverage workspace. The mutual fund form suggests owned folio numbers for the selected scheme and portfolio (#104). **Import broker trades** previews a native broker stock, corporate-action, bond, or nontrade cash file for the selected portfolio, pairs a migration or a bond principal payment only after an explicit choice, and links two posted transfer movements the user selects (#88, #89, #91, #92). The transaction form and generic CSV do not post a security delivery or receipt. |
| `/cash` | Cash, including Move to savings and Import savings statement |
| `/assets` | Assets (Holdings waits for established portfolio selection and display currency before the first request; #150). Fresh visits still start on All Portfolios; the Dashboard default is not applied here. |
| `/fixed-deposits` | Fixed Deposits |
| `/compare` | Compare |
| `/settings` | Settings, including the Dashboard default Portfolio preference |

Auth-gated app routes — unauthenticated users redirect to `/login`. Landing does not call portfolio APIs.

Layout reference: [page-layouts.md](../page-layouts.md) · [frontend-design.md](../frontend-design.md)

## Transactions review sections

Contribution Coverage Review is the Transactions section `#contribution-coverage-review` (#95). Portfolio Health links there with **Contribution coverage — Needs review** when that status is required, and the current portfolio scope, including All Portfolios, stays in the session. `/dashboard#dashboard-reconciliation` opens the same section. Transaction review is the separate section `#transaction-review` (#106). Portfolio Health links its count there. A paid-only pending purchase is one row in that list (#108). That row collects a NAV date, statement units, and an optional statement NAV, previews the completion, and confirms it without opening the completed editor (#109). Redemptions and stock-price checks are not part of that list.

Imported savings funding (#116) appears within Transactions Contribution Coverage Review. It lists unresolved imported deposits and withdrawals, source lines and retained audit history. Review requires a reason and evidence reference, previews unchanged cash and native dated flow impact, and confirms the signed revision. Errors retain evidence for retry; changing the form or source revision drops the preview. Internally linked and reversed rows expose no classification actions. Portfolio Health keeps the current scope when linking here.
