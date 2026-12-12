# Correct statement history

Replace estimated funding with source-backed broker and savings records, and align a buy or sell with broker evidence. This does not change a live portfolio by itself. A live correction still needs its own preview, backup, and approval.

## Before you start

- Select one portfolio. All Portfolios cannot receive the correction.
- The estimated broker deposit is a manual deposit, not an imported row and not a settlement.
- The replacement broker deposit is already posted from a broker component.
- The replacement savings deposit is a posted statement deposit linked to a broker row in the same portfolio.
- A retained addition is a broker deposit component that has source identity and no ledger row yet.
- An investment change names the trade and the broker security component. The date, quantity, and price come from that component.

## Steps

1. Open **Transactions** and select the portfolio.
2. Choose **Correct statement history**.
3. Enter the reason. Add one row per change. Choose the estimated deposit, the posted source, or the trade from the lists. Each list shows the date, account, amount or units, reference, and id. Do not type amounts or dates. A source already used by another correction is marked and cannot be chosen again.
4. Choose **Preview correction**. Read each addition, edit, and supersession. The report shows the source identity, the reason, the before and after dates, and the cash or quantity effect.
5. If a row has a reason and **Apply correction** is unavailable, fix that row and preview again. A protected settlement, a missing source, a source from another account, or a source already used for another estimate is rejected.
6. Choose **Apply correction** only when the preview can be applied. Applying the same preview again does not post a second correction.

## Verify

- The estimated deposit remains in the ledger and has a reversal on the same date. It is no longer effective beside the source.
- The source deposit is unchanged.
- The trade date and its settlement match the source. The original source line is still on the broker component.
- Open the correction report again. It shows the actor, the reason, and the recorded time.
- A change to the account history or the savings link after preview is rejected. Preview again.

## Review savings funding without posting cash (#116)

1. Open **Transactions → Contribution Coverage Review** with the required portfolio scope. Review **Imported savings funding**, its source lines and classification history.
2. Choose **Review funding #…** for the cash record you want to inspect. The number identifies an existing savings movement; it is not another deposit or a count of unresolved problems. The page scrolls to and focuses its editor. **Close funding review** leaves the record unchanged. An already external record stays selected as external; revocation must be chosen explicitly. Use **Proven external funding or withdrawal** only when evidence identifies money crossing the portfolio boundary. Enter the reason and an evidence reference. A Deposit statement label is insufficient.
3. Choose **Preview funding classification**. Check the original date, native amount, unchanged balance, zero cash change and contribution impact. Confirm that preview to retain the decision, actor and timestamp.
4. If evidence changes, review the row again and choose **Revoke classification / leave unresolved**. Previous decisions remain visible. Refresh and preview again after a stale error; do not add another deposit.
5. Resolve internal-transfer matching separately. A proven external posting must be revoked before it can be linked internally. Finally review contribution coverage separately; classifying funding alone cannot mark coverage reconciled.

## Related

- [Cash ledger](../cash-ledger.md)
- [API design](../api-design.md)
- [Data safety](../data-safety.md)
