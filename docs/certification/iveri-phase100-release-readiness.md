# IthutePay phase 100: release-readiness assessment

## Decision
Offline development baseline: verified at Phase 99.
Phase 100 evidence persistence: implemented, fresh CI required.
Real provider transactions and production deployment: **NO-GO**.
LoanHub integration: deferred until IthutePay certification.

## Verified CI baseline
Commit 28aef921779c5099f725bab2474761db60273720 (PR #95).
All nine workflows reported successful:
- iVeri offline foundation (47307320247)
- Financial integrity (47307320174)
- Offline provider regression (47307320308)
- Real tenant browser integration (47307320150)
- Tenant portal browser checks (47307320141)
- VPS image (47307320209)
- M-Pesa operations API (47307320123)
- M-Pesa monitor persistence (47307320188)
- M-Pesa persistence (47307320244)

This does not establish independent security certification, real acquirer
authentication, authorization, settlement or a production deployment.

## Phase 100 change
One offline rehearsal record per prepared attempt, linked to the blocked
journal preparation and its fingerprint. No raw provider response, card
details, credential values or request IDs are retained in the record.
A committed replay returns the existing result, without a second mock
submission. A rolled-back fixture can be rehearsed again: this is NOT a
real-money exactly-once dispatch guarantee. There is no public execution route.

## Required external gates
- Acquirer-approved merchant agreement, test certificate and test ApplicationID.
- Confirmed authentication method and exact digest header contract if required.
- LSL and product/transaction-limit confirmation.
- Provider-issued test instruments and explicit authorization for test transactions.
- Verified successful, declined, timeout and duplicate transaction outcomes,
  including independent status correlation.
- Verified notification authenticity, real report schemas and settlement evidence.
- Acquirer-approved pricing, PCI scope assessment and applicable regulatory review.
- Approved live ledger semantics, duplicate dispatch handling, recovery and
  financial posting controls; fixtures cannot authorize any money movement.
- Independent security review and approved production release/rollback plan.
- Post-deployment M-PESA regression smoke verification before enabling any new rail.

## Commercial assumptions
Default iVeri fees: collections, recurring and batch 1%; POS 0.75%;
refund M5. Provider costs separate; merchant direct settlement with separate
commission billing initially. No invoices, recognized revenue or live posting
are authorized by the offline billing previews. PayFac requires separate approval.

## Next action
Follow docs/certification/iveri-operator-test-checklist.md. Obtain the external
prerequisites through the acquirer. Do not paste credentials into chat, logs,
tickets or source control. Do not merge or deploy merely because CI is green.
