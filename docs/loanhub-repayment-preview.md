# LoanHub repayment planning — test contract

POST /api/v1/payments/collections/loan-repayment-preview

Requires an active test application, a dedicated test API key with the exclusive scope
`payments:collections:test`, and the existing tenant and request authentication controls.
This does not replace the existing Batlokoa signed collection-intent preview client,
change its commercial terms, or use existing M-PESA execution credentials.

## Example synthetic request

All amounts are integer minor units (100 = M1). Use opaque fixture references, not names,
national IDs, account numbers, card numbers or actual customer data. Set due_on to the
current Lesotho calendar date for a due-date rehearsal.

```json
{
  "loan_reference": "fixture-loan-001",
  "installment_reference": "fixture-installment-001",
  "snapshot_version": 1,
  "currency": "LSL",
  "outstanding_minor": 75000,
  "installment_remaining_minor": 100000,
  "requested_minor": 100000,
  "mandate_remaining_minor": 150000,
  "mandate_maximum_minor": 100000,
  "partial_amount_allowed": true,
  "prior_attempt": "none",
  "mandate_state": "active",
  "due_on": "2026-12-04",
  "confirm_synthetic_only": true
}
```

For a due, otherwise eligible fixture the expected proposed amount is 75000 (M750).
The response includes schema_version, snapshot_version, as_of, outcome, planned_minor,
currency and a SHA-256 snapshot_fingerprint binding the request and authenticated application
and merchant scope. It does not return the loan or installment references.

The fingerprint is neither authentication nor an idempotency reservation. All balance,
mandate, certification, execution, posting, retry and reservation flags are false.
There is no provider call, persistent balance synchronization, or financial write.

## Before connecting real loan records

LoanHub must independently authorize loan/customer/company ownership, derive current balances
and permitted amounts from authoritative records, verify consent and schedules, and preserve
the distinct Batlokoa binding and agreed zero platform fee policy where applicable.
A future certified execution service must implement durable snapshot freshness checks,
atomic cross-attempt reservations, authenticated payment evidence, and idempotent reconciliation
before applying a repayment to a loan. Do not apply a preview response as payment evidence.

No production authorization or automatic card probing/retry is provided here. This endpoint
is a synthetic contract rehearsal only.


## Offline reconciliation rehearsal

The internal `providers.iveri.loan_reconciliation.OfflineLoanReconciliation` store
uses only an isolated rehearsal SQLite database. It binds a synthetic attempt to
an opaque loan and installment reference, application, merchant, exact principal,
merchant reference and trace before inspecting an iVeri notification fixture.

The parser does not authenticate the provider. Matching notifications are recorded
as unverified observations, identical notifications are deduplicated across
restarts, and conflicting identities are quarantined. A hypothetical principal
allocation is withheld when the evidence is unresolved or conflicted, or when
principal exceeds the lender snapshot's outstanding installment or loan balance.
No actual customer balance is updated. The preview is not a settlement event.

Provider callback authentication, a certified payment evidence contract,
persistent production idempotency, verified LoanHub ownership and settlement
integration remain separate release requirements. Do not expose this internal
fixture store as a public callback route or reuse its database for live records.
